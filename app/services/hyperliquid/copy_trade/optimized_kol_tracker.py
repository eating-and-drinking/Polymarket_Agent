"""Follow 系统 - KOL 追踪器"""
import asyncio
import time
from typing import Dict, Optional, Set
from dataclasses import dataclass, field

from app.utils.logger import setup_logger
from app.core.redis_client import redis_client
from app.services.hyperliquid.copy_trade.models import KolTrade, TradeSource
from app.services.hyperliquid.trading.kol_state_cache import get_kol_state_cache

logger = setup_logger(__name__)

# 查询队列配置
MAX_QUEUE_SIZE = 1000
QUERY_TIMEOUT = 30.0

# KOL 数据缓存配置
KOL_DATA_MAX_SIZE = 500  # 最大追踪 KOL 数
KOL_DATA_TTL = 86400  # 缓存过期时间（秒）- 24小时
KOL_CLEANUP_INTERVAL = 3600  # 清理间隔（秒）


@dataclass
class KolTrackingData:
    """KOL 追踪数据"""
    wallet: str
    positions: Dict[str, float] = field(default_factory=dict)  # coin -> size
    leverages: Dict[str, int] = field(default_factory=dict)  # coin -> leverage
    margin_types: Dict[str, str] = field(default_factory=dict)  # coin -> margin_type
    balance: float = 0.0
    balance_initialized: bool = False
    tracked_coins: Set[str] = field(default_factory=set)
    querying_coins: Set[str] = field(default_factory=set)


class OptimizedKolTracker:
    def __init__(self):
        # KOL 追踪数据 (使用带时间戳的字典用于清理)
        self._kol_data: Dict[str, KolTrackingData] = {}
        self._kol_timestamps: Dict[str, float] = {}  # wallet -> last_access_time
        self._kol_cache = get_kol_state_cache()
        self._query_queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
        self._query_results: Dict[str, asyncio.Future] = {}  # (wallet, coin) -> Future

        # 统计
        self._total_queries = 0
        self._queries_saved = 0
        self._queued_count = 0
        self._queue_timeouts = 0

        # 缓存清理
        self._last_cleanup_time = time.time()
        self._pending_tasks: set = set()
    
    async def process_trade(self, kol_trade: KolTrade) -> Dict:
        """处理 KOL 交易，返回所需信息"""
        wallet = kol_trade.wallet
        coin = kol_trade.coin

        # 获取或创建追踪数据
        if wallet not in self._kol_data:
            self._kol_data[wallet] = KolTrackingData(wallet=wallet)

        kol_data = self._kol_data[wallet]

        # 更新访问时间戳（用于清理过期 KOL）
        self._kol_timestamps[wallet] = time.time()

        # 定期清理过期 KOL
        self._cleanup_if_needed()

        # 检查是否是新币种
        is_new_coin = coin not in kol_data.tracked_coins

        if is_new_coin:
            # 使用 source 字段区分平台（支持扩展到 Bybit、OKX 等）
            await self._initialize_new_coin(kol_data, coin, kol_trade.source)

        # 关键修复：使用 source 字段区分平台
        is_hyperliquid = kol_trade.source == TradeSource.HYPERLIQUID.value

        if is_hyperliquid:
            # Hyperliquid KOL：从缓存获取
            leverage = await self._get_leverage(kol_data, coin)
            margin_type = await self._get_margin_type(kol_data, coin)
            position_before_trade = kol_data.positions.get(coin, 0.0)  # 交易前的持仓
            position = position_before_trade + kol_trade.size if kol_trade.is_buyer else position_before_trade - kol_trade.size
            balance = await self._get_balance(kol_data, refresh_from_state=True)
        else:
            # 其他平台（币安、Bybit、OKX 等）：直接从实时追踪获取
            leverage = await self._get_leverage(kol_data, coin)
            margin_type = await self._get_margin_type(kol_data, coin)
            position_before_trade = kol_data.positions.get(coin, 0.0)
            position = position_before_trade + kol_trade.size if kol_trade.is_buyer else position_before_trade - kol_trade.size
            balance = await self._get_balance(kol_data, refresh_from_state=False)

        # 更新持仓追踪（必须在获取 position_before 之后）
        self._update_position(kol_data, kol_trade)

        return {
            'leverage': leverage,
            'margin_type': margin_type,
            'position': position,  # 交易后的持仓
            'position_before': position_before_trade,  # 交易前的持仓
            'balance': balance,
            'is_new_coin': is_new_coin
        }
    
    async def _initialize_new_coin(self, kol_data: KolTrackingData, coin: str, source: str = "hyperliquid"):
        """初始化新币种"""
        wallet = kol_data.wallet

        if coin in kol_data.querying_coins:
            await self._wait_for_query(wallet, coin)
            return

        kol_data.querying_coins.add(coin)

        try:
            # 🔴 关键修复：使用 source 字段区分平台（支持扩展）
            is_hyperliquid = source == TradeSource.HYPERLIQUID.value

            if is_hyperliquid:
                # Hyperliquid KOL：尝试从缓存获取
                # 查询 KOL 状态
                state = await self._kol_cache.get_state(wallet, force_refresh=True)

                if state:
                    # 获取初始持仓
                    initial_position = state.get_position_size(coin)
                    kol_data.positions[coin] = initial_position

                    # 获取杠杆
                    leverage = state.get_leverage(coin)
                    if leverage and leverage >= 1:
                        kol_data.leverages[coin] = int(leverage)
                        await self._cache_leverage(wallet, coin, int(leverage))
                    else:
                        leverage = await self._infer_leverage(kol_data, coin)
                        kol_data.leverages[coin] = leverage

                    # 获取保证金类型
                    pos = state.positions.get(coin.upper())
                    if pos:
                        margin_type = pos.leverage_type
                        kol_data.margin_types[coin] = margin_type
                        await self._cache_margin_type(wallet, coin, margin_type)
                    else:
                        margin_type = await self._infer_margin_type(kol_data, coin)
                        kol_data.margin_types[coin] = margin_type

                    # 更新余额（首次）
                    if not kol_data.balance_initialized:
                        kol_data.balance = state.account_value
                        kol_data.balance_initialized = True

                    logger.debug(
                        f"初始化 {wallet[:8]}.../{coin}: "
                        f"持仓={initial_position:.4f} 杠杆={leverage}x"
                    )
                else:
                    await self._initialize_with_inference(kol_data, coin)

                self._total_queries += 1
            else:
                # 🔴 其他平台（币安、Bybit、OKX 等）：从 Redis 加载持仓
                # 如果 Redis 中有记录，使用记录的持仓；否则使用推断值 0
                redis_position = await self._get_position_from_redis(wallet, coin)
                if redis_position is not None and abs(redis_position) > 0.0001:
                    # Redis 有持仓记录，使用它
                    kol_data.positions[coin] = redis_position
                    logger.debug(
                        f"初始化 {source} KOL {wallet[:8]}.../{coin}: "
                        f"从 Redis 恢复持仓={redis_position:.4f}"
                    )
                else:
                    # Redis 没有记录，初始化为 0
                    await self._initialize_with_inference(kol_data, coin)
                    logger.debug(
                        f"初始化 {source} KOL {wallet[:8]}.../{coin}: "
                        f"使用推断值（Redis 无记录）"
                    )

        except Exception as e:
            logger.exception(f"初始化失败: {wallet[:8]}... {coin} - {e}")
            await self._initialize_with_inference(kol_data, coin)
        finally:
            kol_data.tracked_coins.add(coin)
            kol_data.querying_coins.discard(coin)
    
    async def _initialize_with_inference(self, kol_data: KolTrackingData, coin: str):
        """使用推断值初始化"""
        wallet = kol_data.wallet
        
        kol_data.positions[coin] = 0.0
        leverage = await self._infer_leverage(kol_data, coin)
        kol_data.leverages[coin] = leverage
        margin_type = await self._infer_margin_type(kol_data, coin)
        kol_data.margin_types[coin] = margin_type
        
        logger.debug(f"推断初始化 {wallet[:8]}.../{coin}: 持仓=0 杠杆={leverage}x")
    
    async def _infer_leverage(self, kol_data: KolTrackingData, coin: str) -> int:
        """推断杠杆"""
        # 从其他币种推断
        if kol_data.leverages:
            common_leverage = next(iter(kol_data.leverages.values()))
            logger.debug(f"推断杠杆: {coin} = {common_leverage}x (从其他币种)")
            return common_leverage
        
        # 使用默认值
        logger.debug(f"默认杠杆: {coin} = 10x")
        return 10
    
    async def _infer_margin_type(self, kol_data: KolTrackingData, coin: str) -> str:
        """推断保证金类型"""
        # 从其他币种推断
        if kol_data.margin_types:
            common_margin = next(iter(kol_data.margin_types.values()))
            logger.debug(f"推断保证金: {coin} = {common_margin} (从其他币种)")
            return common_margin
        
        # 使用默认值
        logger.debug(f"默认保证金: {coin} = cross")
        return "cross"
    
    async def _wait_for_query(self, wallet: str, coin: str):
        """等待正在进行的查询完成"""
        max_wait = 10
        start_time = time.time()
        
        kol_data = self._kol_data.get(wallet)
        if not kol_data:
            return
        
        while coin in kol_data.querying_coins:
            if time.time() - start_time > max_wait:
                logger.warning(f"等待查询超时: {wallet[:10]}... {coin}")
                break
            await asyncio.sleep(0.1)
        
        logger.debug(f"查询完成: {wallet[:10]}... {coin}")
    
    async def _async_verify_and_correct(self, wallet: str, coin: str):
        """异步验证并修正（后台任务）"""
        try:
            # 延迟执行，避免立即查询
            await asyncio.sleep(10)
            
            # 检查是否还需要验证
            if wallet not in self._kol_data:
                return
            
            kol_data = self._kol_data[wallet]
            
            # 查询真实状态
            state = await self._kol_cache.get_state(wallet, force_refresh=True)
            
            if state:
                # 检查持仓
                real_position = state.get_position_size(coin)
                assumed_position = kol_data.positions.get(coin, 0.0)
                
                if abs(real_position - assumed_position) > 0.0001:
                    logger.warning(
                        f"持仓修正: {wallet[:10]}... {coin} "
                        f"假设={assumed_position:.4f}, "
                        f"实际={real_position:.4f}"
                    )
                    kol_data.positions[coin] = real_position
                
                # 检查杠杆
                real_leverage = state.get_leverage(coin)
                if real_leverage and real_leverage >= 1:
                    assumed_leverage = kol_data.leverages.get(coin, 10)
                    if real_leverage != assumed_leverage:
                        logger.info(
                            f"杠杆修正: {wallet[:10]}... {coin} "
                            f"{assumed_leverage}x -> {real_leverage}x"
                        )
                        kol_data.leverages[coin] = int(real_leverage)
                        await self._cache_leverage(wallet, coin, int(real_leverage))
                
        except Exception as e:
            logger.exception(f"异步验证失败: {e}")
    
    async def _get_leverage(self, kol_data: KolTrackingData, coin: str) -> int:
        """获取杠杆"""
        
        # 从内存获取
        if coin in kol_data.leverages:
            return kol_data.leverages[coin]
        
        # 从 Redis 获取
        cache_key = f"kol_leverage:{kol_data.wallet}:{coin}"
        cached = await redis_client.get(cache_key)
        if cached:
            leverage = int(cached)
            kol_data.leverages[coin] = leverage
            return leverage
        
        # 从其他币种推断
        if kol_data.leverages:
            common_leverage = next(iter(kol_data.leverages.values()))
            kol_data.leverages[coin] = common_leverage
            await self._cache_leverage(kol_data.wallet, coin, common_leverage)
            return common_leverage
        
        # 默认值
        default_leverage = 10
        kol_data.leverages[coin] = default_leverage
        return default_leverage
    
    async def _get_margin_type(self, kol_data: KolTrackingData, coin: str) -> str:
        """获取保证金类型"""
        
        # 从内存获取
        if coin in kol_data.margin_types:
            return kol_data.margin_types[coin]
        
        # 从 Redis 获取
        cache_key = f"kol_margin:{kol_data.wallet}:{coin}"
        cached = await redis_client.get(cache_key)
        if cached:
            kol_data.margin_types[coin] = cached
            return cached
        
        # 从其他币种推断
        if kol_data.margin_types:
            common_margin = next(iter(kol_data.margin_types.values()))
            kol_data.margin_types[coin] = common_margin
            await self._cache_margin_type(kol_data.wallet, coin, common_margin)
            return common_margin
        
        # 默认值
        default_margin = "cross"
        kol_data.margin_types[coin] = default_margin
        return default_margin

    def _get_position(self, kol_data: KolTrackingData, coin: str) -> float:
        """获取持仓（实时追踪 + Redis 持久化）"""
        # 优先从内存获取（更快）
        if coin in kol_data.positions:
            return kol_data.positions[coin]

        # 内存没有，尝试从 Redis 获取
        # Redis 持久化：支持重启后恢复
        # 注意：这是一个同步方法，返回 0 表示需要异步获取
        return 0.0

    async def _get_position_from_redis(self, wallet: str, coin: str) -> float:
        """从 Redis 获取单个持仓"""
        try:
            cache_key = f"kol_positions:{wallet}"
            cached = await redis_client.hget(cache_key, coin)
            if cached is not None:
                return float(cached)
        except Exception as e:
            logger.debug(f"从 Redis 获取持仓失败: {wallet[:8]}... {coin} - {e}")
        return 0.0

    async def _get_positions_from_redis(self, wallet: str) -> Dict[str, float]:
        """从 Redis 获取所有持仓"""
        positions = {}
        try:
            cache_key = f"kol_positions:{wallet}"
            cached = await redis_client.hgetall(cache_key)
            if cached:
                for coin, size in cached.items():
                    try:
                        positions[coin] = float(size)
                    except (ValueError, TypeError):
                        pass
        except Exception as e:
            logger.debug(f"从 Redis 获取所有持仓失败: {wallet[:8]}... - {e}")
        return positions

    async def _get_balance(self, kol_data: KolTrackingData, refresh_from_state: bool = False) -> float:
        """获取余额，可选地从状态缓存刷新。"""
        if refresh_from_state:
            try:
                state = await self._kol_cache.get_state(kol_data.wallet)
                if state and state.account_value > 0:
                    kol_data.balance = state.account_value
                    kol_data.balance_initialized = True
            except Exception as e:
                logger.debug(f"刷新 KOL 余额失败: {kol_data.wallet[:8]}... - {e}")
        return kol_data.balance

    async def _save_position_to_redis(self, wallet: str, coin: str, size: float):
        """保存持仓到 Redis"""
        try:
            cache_key = f"kol_positions:{wallet}"
            # 显式转换为字符串存储
            await redis_client.hset(cache_key, {coin: str(size)})
            # 设置过期时间 30 天
            await redis_client.expire(cache_key, 2592000)
        except Exception as e:
            logger.debug(f"保存持仓到 Redis 失败: {wallet[:8]}... {coin} - {e}")

    def _update_position(self, kol_data: KolTrackingData, kol_trade: KolTrade):
        """更新持仓追踪（实时 + Redis 持久化）"""

        coin = kol_trade.coin
        current_position = kol_data.positions.get(coin, 0.0)

        # 根据交易更新持仓
        if kol_trade.is_buyer:
            # KOL 买入
            new_position = current_position + kol_trade.size
        else:
            # KOL 卖出
            new_position = current_position - kol_trade.size

        kol_data.positions[coin] = new_position

        # 保存到 Redis（异步，但使用 BackgroundTasks 确保执行）
        wallet = kol_data.wallet
        try:
            from app.services.hyperliquid.copy_trade.redis_background_tasks import (
                save_position_background
            )
            # 使用 BackgroundTasks 确保任务被执行
            if hasattr(self, '_background_tasks'):
                self._background_tasks.add_task(save_position_background, wallet, coin, new_position)
            else:
                # 如果没有 BackgroundTasks，使用 ensure_future 并跟踪任务
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # 异步环境：调度任务
                    task = asyncio.ensure_future(save_position_background(wallet, coin, new_position))
                    # 保存任务引用以避免被垃圾回收
                    self._pending_tasks.add(task)
                    task.add_done_callback(self._pending_tasks.discard)
                else:
                    # 同步环境：直接运行
                    loop.run_until_complete(save_position_background(wallet, coin, new_position))
        except Exception as e:
            logger.warning(f"保存持仓到 Redis 失败: {wallet[:8]}... {coin} - {e}")

        # 检查是否平仓
        if abs(new_position) < 0.0001 and abs(current_position) > 0.0001:
            logger.debug(f"检测到平仓: {kol_data.wallet[:8]}... {coin}")
    
    async def _cache_leverage(self, wallet: str, coin: str, leverage: int):
        """缓存杠杆"""
        cache_key = f"kol_leverage:{wallet}:{coin}"
        await redis_client.set(cache_key, leverage, expire=2592000)  # 30天

    async def _cache_margin_type(self, wallet: str, coin: str, margin_type: str):
        """缓存保证金类型"""
        cache_key = f"kol_margin:{wallet}:{coin}"
        await redis_client.set(cache_key, margin_type, expire=2592000)  # 30天
    
    async def initialize_kol(self, wallet: str, force_refresh: bool = False, source: str = "hyperliquid") -> bool:
        """初始化 KOL"""
        # 关键修复：非 Hyperliquid KOL 不需要初始化（无法查询余额）
        is_hyperliquid = source == TradeSource.HYPERLIQUID.value
        if not is_hyperliquid:
            logger.debug(f"{source} KOL {wallet} 跳过初始化（无法查询余额）")
            return False

        # 如果已经初始化且不强制刷新，检查余额是否有效
        if not force_refresh and wallet in self._kol_data:
            kol_data = self._kol_data[wallet]
            if kol_data.balance_initialized and kol_data.balance > 0:
                logger.debug(f"KOL 已初始化: {wallet[:8]}... 余额=${kol_data.balance:.2f}")
                # 更新访问时间戳
                self._kol_timestamps[wallet] = time.time()
                return True
            # 如果余额为 0 或未初始化，继续刷新
            logger.debug(f"KOL 余额无效，重新初始化: {wallet[:8]}...")

        try:
            # 查询 KOL 状态（kol_cache 内部已处理频率限制）
            state = await self._kol_cache.get_state(wallet, force_refresh=True)

            # 创建或更新追踪数据
            if wallet in self._kol_data:
                kol_data = self._kol_data[wallet]
            else:
                kol_data = KolTrackingData(wallet=wallet)
                self._kol_data[wallet] = kol_data

            # 更新访问时间戳
            self._kol_timestamps[wallet] = time.time()

            if state:
                kol_data.balance = state.account_value
                kol_data.balance_initialized = True

                if force_refresh:
                    logger.info(f"KOL 强制刷新: {wallet[:8]}... 余额=${kol_data.balance:.2f}")
                else:
                    logger.info(f"KOL 初始化: {wallet[:8]}... 余额=${kol_data.balance:.2f}")

                # 如果余额仍然为 0，发出警告
                if kol_data.balance <= 0:
                    logger.warning(
                        f"KOL {wallet[:8]}... 余额为 0，"
                        f"定比跟单模式可能无法工作"
                    )
            else:
                logger.warning(f"KOL 初始化: {wallet[:8]}... 状态查询失败，余额未获取")

            self._total_queries += 1

            return kol_data.balance_initialized

        except Exception as e:
            logger.exception(f"初始化 KOL 失败: {wallet[:8]}... - {e}")
            if wallet not in self._kol_data:
                self._kol_data[wallet] = KolTrackingData(wallet=wallet)
            return False

    def _cleanup_if_needed(self):
        """定期清理过期 KOL 数据"""
        current_time = time.time()
        if current_time - self._last_cleanup_time < KOL_CLEANUP_INTERVAL:
            return

        self._cleanup_expired_kols()
        self._last_cleanup_time = current_time

    def _cleanup_expired_kols(self):
        """清理过期 KOL 数据"""
        current_time = time.time()
        expired_wallets = [
            wallet for wallet, timestamp in self._kol_timestamps.items()
            if current_time - timestamp > KOL_DATA_TTL
        ]

        for wallet in expired_wallets:
            if wallet in self._kol_data:
                del self._kol_data[wallet]
            if wallet in self._kol_timestamps:
                del self._kol_timestamps[wallet]

        if expired_wallets:
            logger.debug(f"清理了 {len(expired_wallets)} 个过期 KOL 数据")

    def cleanup_inactive_kols(self, max_kols: int = None):
        """清理不活跃的 KOL（当缓存满时）"""
        if max_kols is None:
            max_kols = KOL_DATA_MAX_SIZE

        if len(self._kol_data) <= max_kols:
            return

        # 按最后访问时间排序，删除最旧的
        sorted_wallets = sorted(
            self._kol_timestamps.items(),
            key=lambda x: x[1]
        )

        wallets_to_remove = len(self._kol_data) - max_kols
        for wallet, _ in sorted_wallets[:wallets_to_remove]:
            if wallet in self._kol_data:
                del self._kol_data[wallet]
            if wallet in self._kol_timestamps:
                del self._kol_timestamps[wallet]

        logger.info(f"清理了 {wallets_to_remove} 个不活跃 KOL 数据")

    def get_stats(self) -> Dict:
        """获取统计信息"""
        return {
            "tracked_kols": len(self._kol_data),
            "max_kols": KOL_DATA_MAX_SIZE,
            "ttl_seconds": KOL_DATA_TTL,
            "total_queries": self._total_queries,
            "queries_saved": self._queries_saved,
            "queued_count": self._queued_count,
            "queue_timeouts": self._queue_timeouts,
        }

    def clear(self):
        """清空所有 KOL 数据"""
        self._kol_data.clear()
        self._kol_timestamps.clear()
        self._query_results.clear()


# 全局单例
_optimized_kol_tracker: Optional[OptimizedKolTracker] = None


def get_optimized_kol_tracker() -> OptimizedKolTracker:
    """获取优化的 KOL 追踪器单例"""
    global _optimized_kol_tracker
    if _optimized_kol_tracker is None:
        _optimized_kol_tracker = OptimizedKolTracker()
    return _optimized_kol_tracker
