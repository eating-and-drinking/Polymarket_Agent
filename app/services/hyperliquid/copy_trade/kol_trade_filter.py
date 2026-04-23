"""Follow 系统 - KOL 成交过滤器"""
import asyncio
import time
from typing import Dict, List, Set, Optional, Callable, Any
from dataclasses import dataclass, field
from collections import defaultdict

from app.utils.logger import setup_logger
from app.services.hyperliquid.copy_trade.models import KolTrade, AggregatedKolTrade
from app.core.redis_client import redis_client

logger = setup_logger(__name__)

LAST_ACTION_TTL = 86400  # 1天有效期
LAST_ACTION_KEY_PREFIX = "hl_wallet:last_action"

DEDUP_CACHE_SIZE = 10000
DEDUP_CACHE_TTL = 300
AGGREGATION_WINDOW_MS = 500
MAX_PENDING_KEYS = 1000

# 全局锁用于保护 pending_aggregations 字典的完整性
_pending_aggregations_lock = asyncio.Lock()
MAX_PENDING_KEYS = 1000


@dataclass
class PendingAggregation:
    trades: List[KolTrade] = field(default_factory=list)
    first_time: float = 0
    last_time: float = 0
    
    def add(self, trade: KolTrade):
        if not self.trades:
            self.first_time = time.time()
        self.trades.append(trade)
        self.last_time = time.time()
    
    def is_window_expired(self) -> bool:
        if not self.trades:
            return False
        return (time.time() - self.last_time) * 1000 > AGGREGATION_WINDOW_MS


class KolTradeFilter:
    
    def __init__(self):
        self._kol_wallets: Set[str] = set()
        
        self._kol_to_configs: Dict[str, Set[int]] = defaultdict(set)
        
        self._processed_tids: Dict[int, float] = {}
        
        self._pending_aggregations: Dict[str, PendingAggregation] = {}
        
        self._callbacks: List[Callable[[KolTrade, Set[int]], Any]] = []
        
        self._total_trades_checked = 0
        self._kol_trades_found = 0
        self._duplicates_skipped = 0
        
        self._lock = asyncio.Lock()
    
    def add_kol(self, wallet: str, config_id: int):
        wallet_lower = wallet.lower()
        self._kol_wallets.add(wallet_lower)
        self._kol_to_configs[wallet_lower].add(config_id)
        logger.debug(f"添加 KOL: {wallet[:10]}... config_id={config_id}")
    
    def remove_kol(self, wallet: str, config_id: int):
        wallet_lower = wallet.lower()
        
        if wallet_lower in self._kol_to_configs:
            self._kol_to_configs[wallet_lower].discard(config_id)
            
            if not self._kol_to_configs[wallet_lower]:
                self._kol_wallets.discard(wallet_lower)
                del self._kol_to_configs[wallet_lower]
                logger.debug(f"➖ 移除 KOL: {wallet[:10]}...")
    
    def get_kol_count(self) -> int:
        return len(self._kol_wallets)
    
    def get_config_ids_for_kol(self, wallet: str) -> Set[int]:
        return self._kol_to_configs.get(wallet.lower(), set())
    
    def add_callback(self, callback: Callable[[KolTrade, Set[int]], Any]):
        if callback not in self._callbacks:
            self._callbacks.append(callback)
    
    def remove_callback(self, callback: Callable[[KolTrade, Set[int]], Any]):
        if callback in self._callbacks:
            self._callbacks.remove(callback)
    
    async def process_trade(self, trade: Dict[str, Any]) -> Optional[KolTrade]:
        self._total_trades_checked += 1
        
        users = trade.get("users", [])
        if not users:
            return None
        
        users_lower = frozenset(u.lower() for u in users)
        matched_kols = users_lower & self._kol_wallets
        
        if not matched_kols:
            return None
        
        kol_wallet = next(iter(matched_kols))
        
        tid = trade.get("tid", 0)
        if self._is_duplicate(tid):
            self._duplicates_skipped += 1
            return None
        
        self._mark_processed(tid)
        
        kol_trade = KolTrade.from_trade_data(trade, kol_wallet)
        if not kol_trade:
            return None
        
        self._kol_trades_found += 1

        # 更新 Redis 中的 last_action_coin 和 last_action_time
        await self._update_last_action_redis(kol_wallet, kol_trade.coin, kol_trade.time)

        config_ids = self._kol_to_configs.get(kol_wallet, set())
        
        for callback in self._callbacks:
            try:
                result = callback(kol_trade, config_ids.copy())
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.exception(f"KOL 过滤器回调失败: {e}")
        
        return kol_trade
    
    def _is_duplicate(self, tid: int) -> bool:
        if tid in self._processed_tids:
            return True
        return False
    
    def _mark_processed(self, tid: int):
        self._processed_tids[tid] = time.time()
        
        if len(self._processed_tids) > DEDUP_CACHE_SIZE:
            self._cleanup_dedup_cache()
    
    async def _update_last_action_redis(self, wallet: str, coin: str, trade_time: int):
        """更新 Redis 中的最后操作信息（coin 和 time）"""
        try:
            key = f"{LAST_ACTION_KEY_PREFIX}:{wallet.lower()}"
            # 优先获取现有值
            existing = await redis_client.get(key)
            data = existing if existing else {}
            if not isinstance(data, dict):
                data = {}

            # 更新或新增字段
            data["last_action_coin"] = coin
            data["last_action_time"] = trade_time

            # 写入 Redis，重置 TTL
            await redis_client.set(key, data, ex=LAST_ACTION_TTL)
            logger.debug(f"更新 Redis: {wallet[:8]}... coin={coin} time={trade_time}")
        except Exception as e:
            logger.exception(f"更新 Redis last_action 失败: {e}")

    def _cleanup_dedup_cache(self):
        current_time = time.time()
        cutoff = current_time - DEDUP_CACHE_TTL
        
        expired_tids = [
            tid for tid, ts in self._processed_tids.items()
            if ts < cutoff
        ]
        
        for tid in expired_tids:
            del self._processed_tids[tid]
        
        if expired_tids:
            logger.debug(f"🧹 清理 {len(expired_tids)} 个过期 tid")
    
    async def add_to_aggregation(self, kol_trade: KolTrade) -> Optional[AggregatedKolTrade]:
        """添加到聚合缓存 - 按 wallet + coin + direction 聚合"""
        direction = "buy" if kol_trade.is_buyer else "sell"
        agg_key = f"{kol_trade.wallet}:{kol_trade.coin}:{direction}"

        # 锁内只做必要的操作
        async with self._lock:
            pending = self._pending_aggregations.get(agg_key)
            if pending is None:
                pending = PendingAggregation()
                self._pending_aggregations[agg_key] = pending

            pending.add(kol_trade)

            # 只在超过阈值时刷新，不频繁检查
            if len(self._pending_aggregations) > MAX_PENDING_KEYS:
                await self._flush_oldest_aggregations()

        return None
    
    async def check_and_flush_aggregations(self) -> List[AggregatedKolTrade]:
        results = []

        # 先在锁外准备要刷新的数据
        expired_hashes = []
        expired_trades = []

        async with self._lock:
            for hash_key, pending in self._pending_aggregations.items():
                if pending.is_window_expired():
                    expired_hashes.append(hash_key)
                    expired_trades.append(pending.trades)

            for hash_key in expired_hashes:
                self._pending_aggregations.pop(hash_key, None)

        # 锁外处理，避免长时间持有锁
        for trades in expired_trades:
            if trades:
                aggregated = AggregatedKolTrade.from_trades(trades)
                if aggregated:
                    results.append(aggregated)

        return results
    
    async def _flush_oldest_aggregations(self):
        """刷新最旧的聚合 - 按 first_time 排序"""
        sorted_items = sorted(
            self._pending_aggregations.items(),
            key=lambda x: x[1].first_time
        )
        
        flush_count = len(sorted_items) // 2
        for hash_key, pending in sorted_items[:flush_count]:
            del self._pending_aggregations[hash_key]
            logger.warning(f"强制刷新聚合: {hash_key}")
    
    def get_stats(self) -> Dict[str, Any]:
        return {
            "kol_count": len(self._kol_wallets),
            "config_count": sum(len(configs) for configs in self._kol_to_configs.values()),
            "total_trades_checked": self._total_trades_checked,
            "kol_trades_found": self._kol_trades_found,
            "duplicates_skipped": self._duplicates_skipped,
            "dedup_cache_size": len(self._processed_tids),
            "pending_aggregations": len(self._pending_aggregations),
            "hit_rate": self._kol_trades_found / self._total_trades_checked if self._total_trades_checked > 0 else 0,
        }
    
    def clear(self):
        self._kol_wallets.clear()
        self._kol_to_configs.clear()
        self._processed_tids.clear()
        self._pending_aggregations.clear()
        self._callbacks.clear()
        self._total_trades_checked = 0
        self._kol_trades_found = 0
        self._duplicates_skipped = 0


# 全局单例
_kol_trade_filter: Optional[KolTradeFilter] = None


def get_kol_trade_filter() -> KolTradeFilter:
    """获取 KolTradeFilter 单例"""
    global _kol_trade_filter
    if _kol_trade_filter is None:
        _kol_trade_filter = KolTradeFilter()
    return _kol_trade_filter
