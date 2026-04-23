"""KOL 账户状态缓存服务"""
import asyncio
import time
import json
from typing import Dict, Optional, Any
from dataclasses import dataclass, field, asdict
from datetime import datetime

from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# 缓存有效期（秒）
CACHE_TTL = 60

# 缓存更新最小间隔（秒）- 避免短时间内重复查询
MIN_UPDATE_INTERVAL = 5

# Redis key 前缀
REDIS_KEY_PREFIX = "kol_state:"

# 并发限制
MAX_CONCURRENT_REQUESTS = 20


@dataclass
class KolPosition:
    """KOL 持仓信息"""
    coin: str
    size: float
    entry_price: float
    leverage: float
    leverage_type: str
    unrealized_pnl: float
    margin_used: float
    liquidation_price: float
    
    def to_dict(self) -> dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> 'KolPosition':
        return cls(**data)


@dataclass
class KolState:
    """KOL 账户状态"""
    address: str
    account_value: float  # 账户总价值
    total_margin_used: float  # 已用保证金
    withdrawable: float  # 可提取余额
    positions: Dict[str, KolPosition] = field(default_factory=dict)  # coin -> position
    updated_at: float = field(default_factory=time.time)
    
    def is_valid(self) -> bool:
        """检查缓存是否有效"""
        return (time.time() - self.updated_at) < CACHE_TTL
    
    def get_leverage(self, coin: str) -> Optional[float]:
        """获取指定币种的杠杆"""
        pos = self.positions.get(coin.upper())
        if pos and pos.leverage >= 1:
            return pos.leverage
        return None
    
    def get_position_size(self, coin: str) -> float:
        """获取指定币种的持仓数量"""
        pos = self.positions.get(coin.upper())
        return pos.size if pos else 0.0
    
    def to_dict(self) -> dict:
        """转换为可序列化的字典"""
        return {
            'address': self.address,
            'account_value': self.account_value,
            'total_margin_used': self.total_margin_used,
            'withdrawable': self.withdrawable,
            'positions': {k: v.to_dict() for k, v in self.positions.items()},
            'updated_at': self.updated_at
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'KolState':
        """从字典创建实例"""
        positions = {k: KolPosition.from_dict(v) for k, v in data.get('positions', {}).items()}
        return cls(
            address=data['address'],
            account_value=data['account_value'],
            total_margin_used=data['total_margin_used'],
            withdrawable=data['withdrawable'],
            positions=positions,
            updated_at=data.get('updated_at', time.time())
        )


class KolStateCache:
    """KOL 账户状态缓存"""

    def __init__(self):
        # 使用 per-address 锁，避免全局锁串行化
        self._address_locks: Dict[str, asyncio.Lock] = {}
        self._locks_lock = asyncio.Lock()

        # Semaphore 限制总并发数
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

        self._update_times: Dict[str, float] = {}  # 内存中记录更新时间，避免频繁查询
        self._last_realtime_update: Dict[str, float] = {}  # 🔥 记录实时更新时间（用于保护）
        self._api_client = None  # 延迟初始化
        self._rate_limiter = None  # 延迟初始化

    def _get_address_lock(self, address: str) -> asyncio.Lock:
        """获取 per-address 锁"""
        address_lower = address.lower()
        if address_lower not in self._address_locks:
            self._address_locks[address_lower] = asyncio.Lock()
        return self._address_locks[address_lower]
    
    def _get_api_client(self):
        """延迟获取 API 客户端"""
        if self._api_client is None:
            from app.services.hyperliquid.api.hyperliquid_api_client import get_hyperliquid_client
            self._api_client = get_hyperliquid_client()
        return self._api_client
    
    def _get_rate_limiter(self):
        """延迟获取频率限制器"""
        if self._rate_limiter is None:
            from app.services.hyperliquid.api.hl_rate_limiter import get_hl_rate_limiter
            self._rate_limiter = get_hl_rate_limiter()
        return self._rate_limiter
    
    def _get_redis_key(self, address: str) -> str:
        """获取 Redis key"""
        return f"{REDIS_KEY_PREFIX}{address.lower()}"
    
    async def _get_from_redis(self, address: str) -> Optional[KolState]:
        """从 Redis 获取缓存"""
        try:
            from app.core.redis_client import redis_client
            key = self._get_redis_key(address)
            data = await redis_client.get(key)
            if data:
                state = KolState.from_dict(data)
                if state.is_valid():
                    return state
        except Exception as e:
            logger.warning(f"Redis 获取 KOL 状态失败: {address[:8]}... - {e}")
        return None
    
    async def _save_to_redis(self, state: KolState):
        """保存到 Redis"""
        try:
            from app.core.redis_client import redis_client
            key = self._get_redis_key(state.address)
            data = json.dumps(state.to_dict())
            await redis_client.set(key, data, expire=CACHE_TTL)
        except Exception as e:
            logger.warning(f"Redis 保存 KOL 状态失败: {state.address[:8]}... - {e}")
    
    async def get_state(self, address: str, force_refresh: bool = False) -> Optional[KolState]:
        """获取 KOL 账户状态"""
        address_lower = address.lower()
        
        # 检查 Redis 缓存
        if not force_refresh:
            cached = await self._get_from_redis(address)
            if cached:
                logger.debug(f"[Redis命中] KOL 状态: {address[:8]}...")
                return cached
        
        # 检查更新间隔（内存中记录，避免频繁 RPC）
        last_update = self._update_times.get(address_lower, 0)
        if (time.time() - last_update) < MIN_UPDATE_INTERVAL:
            # 更新太频繁，尝试返回 Redis 中的旧数据
            cached = await self._get_from_redis(address)
            if cached:
                logger.debug(f"⏳ [更新间隔] 返回 Redis 缓存: {address[:8]}...")
                return cached
        
        # 查询并更新缓存
        return await self._fetch_and_cache(address, is_calibration=False)
    
    async def _fetch_and_cache(self, address: str, is_calibration: bool = False) -> Optional[KolState]:
        """通过 RPC 查询并缓存 - 使用细粒度锁和并发限制"""
        address_lower = address.lower()

        # 使用 Semaphore 限制总并发数，避免过多 HTTP 请求
        async with self._semaphore:
            # 使用 per-address 锁，只锁同一个 address 的请求
            address_lock = self._get_address_lock(address)

            # 第一次检查：锁外快速检查 Redis 缓存
            cached = await self._get_from_redis(address)
            if cached and cached.is_valid():
                return cached

            # 第二次检查：间隔保护
            last_update = self._update_times.get(address_lower, 0)
            if (time.time() - last_update) < MIN_UPDATE_INTERVAL:
                cached = await self._get_from_redis(address)
                if cached:
                    logger.debug(f"⏳ [更新间隔] 返回 Redis 缓存: {address[:8]}...")
                    return cached

            # 获取锁，进行实际查询
            async with address_lock:
                # 双重检查：获取锁后再次检查缓存
                cached = await self._get_from_redis(address)
                if cached and cached.is_valid():
                    return cached

                # 时间窗口保护：如果是校准请求，检查最近是否有实时更新
                if is_calibration:
                    last_realtime = self._last_realtime_update.get(address_lower, 0)
                    time_since_realtime = time.time() - last_realtime

                    if time_since_realtime < 300:  # 5分钟内有实时更新
                        logger.debug(
                            f"跳过校准（{time_since_realtime:.0f}秒前有实时更新）: {address_lower[:8]}..."
                        )
                        cached = await self._get_from_redis(address)
                        return cached

                try:
                    # 获取频率限制器许可
                    rate_limiter = self._get_rate_limiter()
                    from app.services.hyperliquid.api.hl_rate_limiter import Priority

                    # 根据请求类型设置优先级和超时
                    priority = Priority.LOW if is_calibration else Priority.NORMAL
                    timeout = 30.0

                    acquired = await rate_limiter.acquire(
                        "clearinghouseState",
                        priority=priority,
                        timeout=timeout
                    )

                    if not acquired:
                        source_tag = "[校准]" if is_calibration else "[实时]"
                        logger.warning(f"⏳ {source_tag} 频率限制超时: {address[:8]}... 返回缓存")
                        return cached

                    api_client = self._get_api_client()
                    if not api_client:
                        logger.warning(f"API 客户端未初始化")
                        return cached

                    # HTTP API 查询
                    source_tag = "[校准]" if is_calibration else "[实时]"
                    logger.debug(f"🔍 {source_tag} 开始 HTTP 查询 KOL 状态: {address[:8]}...")
                    raw_data = await api_client.get_clearinghouse_state(address)

                    if not raw_data:
                        logger.warning(f"RPC 查询返回空数据: {address[:8]}... (可能是地址格式问题或无持仓)")
                        return cached

                    # 检查数据有效性
                    positions = raw_data.get('assetPositions', [])
                    margin = raw_data.get('marginSummary', {})
                    logger.debug(f"RPC 原始数据: 持仓={len(positions)}, 余额={margin.get('accountValue', 'N/A')}")

                    # 解析数据
                    state = self._parse_state(address, raw_data)

                    # 保存到 Redis
                    await self._save_to_redis(state)
                    self._update_times[address_lower] = time.time()

                    # 如果不是校准请求，记录实时更新时间（用于保护）
                    if not is_calibration:
                        self._last_realtime_update[address_lower] = time.time()
                        logger.debug(f"[实时更新] KOL 状态: {address[:8]}... "
                                   f"余额={state.account_value:.2f}, 持仓={len(state.positions)}个")
                    else:
                        logger.debug(f"[校准更新] KOL 状态: {address[:8]}... "
                                   f"余额={state.account_value:.2f}, 持仓={len(state.positions)}个")

                    return state

                except Exception as e:
                    logger.exception(f"查询 KOL 状态失败: {address[:8]}... - {e}")
                    return cached
    
    def _parse_state(self, address: str, raw_data: Dict[str, Any]) -> KolState:
        """解析 clearinghouseState 响应"""
        # 解析 marginSummary
        margin_summary = raw_data.get('marginSummary', {})
        account_value = float(margin_summary.get('accountValue', 0) or 0)
        total_margin_used = float(margin_summary.get('totalMarginUsed', 0) or 0)
        withdrawable = float(raw_data.get('withdrawable', 0) or 0)
        
        # 解析持仓
        positions: Dict[str, KolPosition] = {}
        asset_positions = raw_data.get('assetPositions', [])
        
        for pos_data in asset_positions:
            if not isinstance(pos_data, dict):
                continue
            
            position = pos_data.get('position', {})
            if not isinstance(position, dict):
                continue
            
            coin = position.get('coin', '')
            if not coin:
                continue
            
            # 解析杠杆
            leverage_info = position.get('leverage', {})
            if isinstance(leverage_info, dict):
                leverage_value = float(leverage_info.get('value', 1) or 1)
                leverage_type = leverage_info.get('type', 'cross')
            else:
                leverage_value = float(leverage_info or 1)
                leverage_type = 'cross'
            
            # 解析持仓数量（szi 是带符号的数量）
            size = float(position.get('szi', 0) or 0)
            entry_price = float(position.get('entryPx', 0) or 0)
            unrealized_pnl = float(position.get('unrealizedPnl', 0) or 0)
            margin_used = float(position.get('marginUsed', 0) or 0)
            liquidation_price = float(position.get('liquidationPx', 0) or 0)
            
            positions[coin.upper()] = KolPosition(
                coin=coin,
                size=size,
                entry_price=entry_price,
                leverage=leverage_value,
                leverage_type=leverage_type,
                unrealized_pnl=unrealized_pnl,
                margin_used=margin_used,
                liquidation_price=liquidation_price
            )
        
        return KolState(
            address=address,
            account_value=account_value,
            total_margin_used=total_margin_used,
            withdrawable=withdrawable,
            positions=positions
        )
    
    async def get_leverage(self, address: str, coin: str) -> Optional[float]:
        """获取 KOL 指定币种的杠杆"""
        state = await self.get_state(address)
        if state:
            return state.get_leverage(coin)
        return None
    
    async def get_balance(self, address: str) -> float:
        """获取 KOL 账户余额"""
        state = await self.get_state(address)
        if state:
            return state.account_value
        return 0.0
    
    async def get_position_size(self, address: str, coin: str) -> float:
        """获取 KOL 指定币种的持仓数量"""
        state = await self.get_state(address)
        if state:
            return state.get_position_size(coin)
        return 0.0
    
    async def invalidate(self, address: str):
        """使缓存失效"""
        try:
            from app.core.redis_client import redis_client
            key = self._get_redis_key(address)
            await redis_client.delete(key)
            self._update_times.pop(address.lower(), None)
            logger.debug(f"🔄 [缓存失效] KOL: {address[:8]}...")
        except Exception as e:
            logger.debug(f"缓存失效失败: {e}")

    def _cleanup_expired_entries(self, max_age: int = 86400):
        """清理过期的更新时间记录（默认 24 小时）"""
        current_time = time.time()
        expired_addresses = [
            addr for addr, timestamp in self._update_times.items()
            if current_time - timestamp > max_age
        ]

        for addr in expired_addresses:
            self._update_times.pop(addr, None)
            self._last_realtime_update.pop(addr, None)

        if expired_addresses:
            logger.debug(f"清理了 {len(expired_addresses)} 个过期更新时间记录")

    def cleanup_inactive_entries(self, max_entries: int = 1000):
        """清理不活跃的地址记录（当记录过多时）"""
        if len(self._update_times) <= max_entries:
            return

        # 按时间排序，删除最旧的
        sorted_addresses = sorted(
            self._update_times.items(),
            key=lambda x: x[1]
        )

        addresses_to_remove = len(self._update_times) - max_entries
        for addr, _ in sorted_addresses[:addresses_to_remove]:
            self._update_times.pop(addr, None)
            self._last_realtime_update.pop(addr, None)

        logger.info(f"清理了 {addresses_to_remove} 个不活跃地址记录")

    def get_cache_stats(self) -> Dict[str, int]:
        """获取缓存统计信息"""
        return {
            "update_times_count": len(self._update_times),
            "realtime_update_count": len(self._last_realtime_update),
        }

    async def clear(self):
        """清空所有缓存"""
        try:
            from app.core.redis_client import redis_client
            cursor = 0
            while True:
                cursor, keys = await redis_client.scan(cursor, match=f"{REDIS_KEY_PREFIX}*", count=100)
                if keys:
                    await redis_client.delete(*keys)
                if cursor == 0:
                    break
            self._update_times.clear()
            logger.info("KOL 状态缓存已清空")
        except Exception as e:
            logger.warning(f"清空缓存失败: {e}")


# 全局单例
_kol_state_cache: Optional[KolStateCache] = None


def get_kol_state_cache() -> KolStateCache:
    """获取 KOL 状态缓存单例"""
    global _kol_state_cache
    if _kol_state_cache is None:
        _kol_state_cache = KolStateCache()
    return _kol_state_cache
