"""Follow 系统 - 信号处理器"""
import time
from typing import Dict, List, Set, Optional, Any, Tuple
from functools import lru_cache

from app.utils.logger import setup_logger
from app.core.database import AsyncSessionLocal
from sqlalchemy import select
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import HLCopyPosition, HLUser
from app.services.hyperliquid.copy_trade.models import (
    KolTrade, FollowConfig, TradeParams, TradeType,
    CopyMode, MarginMode, TradeSource
)
from app.services.hyperliquid.copy_trade.optimized_kol_tracker import get_optimized_kol_tracker
from app.services.hyperliquid.copy_trade.circuit_breaker import get_circuit_breaker

logger = setup_logger(__name__)


class TTLCache:
    """带 TTL 的 LRU 缓存"""

    def __init__(self, max_size: int = 1000, ttl_seconds: int = 3600):
        """
        初始化 TTL 缓存

        Args:
            max_size: 最大缓存条目数
            ttl_seconds: 缓存过期时间（秒）
        """
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._data: Dict[int, Tuple[float, float]] = {}  # {user_id: (balance, timestamp)}

    def get(self, user_id: int) -> Optional[float]:
        """获取缓存的用户余额"""
        if user_id not in self._data:
            return None

        balance, timestamp = self._data[user_id]
        # 检查是否过期
        if time.time() - timestamp > self.ttl_seconds:
            del self._data[user_id]
            return None

        return balance

    def set(self, user_id: int, balance: float):
        """设置用户余额缓存"""
        # 如果缓存已满，删除最旧的条目
        if self.max_size > 0 and len(self._data) >= self.max_size:
            # 找到最旧的条目并删除
            if len(self._data) > 0:
                oldest_key = min(self._data.keys(), key=lambda k: self._data[k][1])
                del self._data[oldest_key]

        self._data[user_id] = (balance, time.time())

    def cleanup(self):
        """清理过期条目"""
        current_time = time.time()
        expired_keys = [
            user_id for user_id, (_, timestamp) in self._data.items()
            if current_time - timestamp > self.ttl_seconds
        ]
        for key in expired_keys:
            del self._data[key]

    def clear(self):
        """清空缓存"""
        self._data.clear()

    def size(self) -> int:
        """返回缓存条目数"""
        return len(self._data)

# 特殊币种映射（Hyperliquid -> Binance）
SPECIAL_SYMBOL_MAPPING = {
    'kPEPE': 'PEPEUSDT',  # Hyperliquid 的 kPEPE -> Binance 的 PEPE
    'kSHIB': 'SHIBUSDT',  # Hyperliquid 的 kSHIB -> Binance 的 SHIB
    'kFLOKI': 'FLOKIUSDT',  # Hyperliquid 的 kFLOKI -> Binance 的 FLOKI
    'kBONK': 'BONKUSDT',  # Hyperliquid 的 kBONK -> Binance 的 BONK
    'kLUNC': 'LUNCUSDT',  # Hyperliquid 的 kLUNC -> Binance 的 LUNC
    'MATIC': 'MATICUSDT',  # MATIC -> POL
}

# 反向映射（Binance -> Hyperliquid）用于 API 返回
REVERSE_SYMBOL_MAPPING = {
    'PEPEUSDT': 'kPEPE',
    'SHIBUSDT': 'kSHIB',
    'FLOKIUSDT': 'kFLOKI',
    'BONKUSDT': 'kBONK',
    'LUNCUSDT': 'kLUNC',
    'MATICUSDT': 'MATIC',
}


@lru_cache(maxsize=256)
def binance_symbol_to_hl_coin(binance_symbol: str) -> str:
    """将 Binance 交易对转回 HL coin 格式

    BTCUSDT → BTC, PEPEUSDT → kPEPE, MATICUSDT → MATIC
    """
    if binance_symbol in REVERSE_SYMBOL_MAPPING:
        return REVERSE_SYMBOL_MAPPING[binance_symbol]
    return binance_symbol.replace("USDT", "")


@lru_cache(maxsize=256)
def get_binance_symbol(hl_coin: str) -> Optional[str]:
    """将 Hyperliquid 币种转换为币安合约交易对 """
    # 过滤现货币种（以 @ 开头）
    if hl_coin.startswith('@'):
        return None
    
    # 先检查特殊映射（保持原始大小写）
    if hl_coin in SPECIAL_SYMBOL_MAPPING:
        return SPECIAL_SYMBOL_MAPPING[hl_coin]
    
    # 默认转大写并添加 USDT
    coin_upper = hl_coin.upper().strip()
    return f"{coin_upper}USDT"


async def is_invalid_symbol(symbol: str, exchange: str = "binance") -> bool:
    """检查交易对是否无效（已缓存）"""
    try:
        cache_key = f"{exchange}:invalid_symbol:{symbol}"
        cached = await redis_client.get(cache_key)
        return cached is not None
    except Exception as e:
        logger.debug(f"检查无效交易对缓存失败: {e}")
        return False


async def mark_invalid_symbol(symbol: str, exchange: str = "binance"):
    """标记交易对为无效（永久缓存）"""
    try:
        cache_key = f"{exchange}:invalid_symbol:{symbol}"
        await redis_client.set(cache_key, "1")  # 永久缓存
        logger.info(f"标记无效交易对: {exchange}:{symbol}")
    except Exception as e:
        logger.warning(f"标记无效交易对失败: {e}")


class SignalProcessor:
    """
    信号处理器
    """

    # 缓存配置
    _USER_BALANCE_MAX_SIZE = 1000  # 最大缓存用户数
    _USER_BALANCE_TTL = 3600  # 缓存过期时间（秒）

    def __init__(self):
        self._kol_tracker = get_optimized_kol_tracker()
        self._circuit_breaker = get_circuit_breaker()

        # 配置缓存 (config_id -> FollowConfig)
        self._configs: Dict[int, FollowConfig] = {}

        # 用户余额缓存 (使用 TTL 缓存防止无限增长)
        self._user_balances = TTLCache(
            max_size=self._USER_BALANCE_MAX_SIZE,
            ttl_seconds=self._USER_BALANCE_TTL
        )

        # 统计
        self._total_signals_processed = 0
        self._total_params_generated = 0
        self._signals_filtered = 0

    def add_config(self, config: FollowConfig):
        """添加跟单配置"""
        self._configs[config.config_id] = config
        logger.debug(f"添加配置: config_id={config.config_id}, kol={config.kol_wallet[:10]}...")

    def remove_config(self, config_id: int):
        """移除跟单配置"""
        if config_id in self._configs:
            del self._configs[config_id]
            logger.debug(f"移除配置: config_id={config_id}")

    def get_config(self, config_id: int) -> Optional[FollowConfig]:
        """获取配置"""
        return self._configs.get(config_id)

    def update_config(self, config: FollowConfig):
        """更新跟单配置"""
        if config.config_id in self._configs:
            self._configs[config.config_id] = config
            logger.debug(f"更新配置: config_id={config.config_id}, kol={config.kol_wallet[:10]}...")
        else:
            logger.warning(f"配置不存在: config_id={config.config_id}, 尝试添加")
            self.add_config(config)

    async def load_configs_by_ids(self, config_ids: Set[int]) -> List[FollowConfig]:
        """根据 config_ids 从数据库加载配置"""
        from sqlalchemy.orm import joinedload
        from app.models.hyperliquid_models import HLCopyConfig, CopyStatus

        loaded = []
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HLCopyConfig)
                .options(joinedload(HLCopyConfig.wallet))
                .where(HLCopyConfig.id.in_(config_ids))
            )
            db_configs = result.scalars().all()

            for db_config in db_configs:
                follow_config = self._db_to_follow_config(db_config)
                self.add_config(follow_config)
                loaded.append(follow_config)

        return loaded

    def _db_to_follow_config(self, db_config) -> FollowConfig:
        """将数据库配置转换为 FollowConfig"""
        from app.services.hyperliquid.copy_trade.models import (
            FollowConfig, CopyMode, MarginMode
        )

        # 根据 source_platform 确定 KOL 标识格式
        source_platform = getattr(db_config, 'source_platform', 'hyperliquid') or 'hyperliquid'
        kol_account_id = getattr(db_config, 'kol_account_id', None)

        if source_platform == 'binance' and kol_account_id:
            kol_wallet = f"kol_{kol_account_id}"
        elif source_platform == 'gate' and kol_account_id:
            kol_wallet = f"gate_kol_{kol_account_id}"
        else:
            # Hyperliquid：使用钱包地址
            kol_wallet = db_config.wallet.address.lower() if db_config.wallet else ""

        # 解析跟单模式
        copy_mode = getattr(db_config, 'copy_mode', 'ratio') or 'ratio'
        try:
            copy_mode = CopyMode(copy_mode)
        except ValueError:
            copy_mode = CopyMode.RATIO

        # 解析保证金模式
        margin_mode = getattr(db_config, 'margin_mode', 'follow') or 'follow'
        try:
            margin_mode = MarginMode(margin_mode)
        except ValueError:
            margin_mode = MarginMode.FOLLOW

        return FollowConfig(
            config_id=db_config.id,
            user_id=db_config.user_id,
            kol_wallet=kol_wallet,
            source_platform=source_platform,
            kol_account_id=kol_account_id or 0,
            kol_id=getattr(db_config, 'kol_id', '') or '',
            copy_mode=copy_mode,
            copy_ratio=getattr(db_config, 'copy_ratio', 1.0) or 1.0,
            fixed_amount=getattr(db_config, 'fixed_amount', 100.0) or 100.0,
            max_position=getattr(db_config, 'max_position_size', 10000.0) or 10000.0,
            min_position=getattr(db_config, 'min_position_size', 5.0) or 5.0,
            max_leverage=getattr(db_config, 'max_leverage', 50) or 50,
            margin_mode=margin_mode,
            custom_margin_type=getattr(db_config, 'margin_type', 'cross') or 'cross',
            copy_long=getattr(db_config, 'copy_long', True) if getattr(db_config, 'copy_long', None) is not None else True,
            copy_short=getattr(db_config, 'copy_short', True) if getattr(db_config, 'copy_short', None) is not None else True,
            coin_whitelist=getattr(db_config, 'allowed_symbols', []) or [],
            coin_blacklist=getattr(db_config, 'blocked_symbols', []) or [],
            execution_mode=getattr(db_config, 'execution_mode', 'binance') or 'binance',
        )

    def set_user_balance(self, user_id: int, balance: float):
        """设置用户余额缓存"""
        self._user_balances.set(user_id, balance)

    async def get_user_balance(self, user_id: int) -> float:
        """获取用户余额（从缓存或数据库）"""
        # 先从缓存获取
        cached_balance = self._user_balances.get(user_id)
        if cached_balance is not None:
            return cached_balance

        # 从数据库获取
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLUser).where(HLUser.id == user_id)
                )
                user = result.scalar_one_or_none()
                if user:
                    if user.is_demo:
                        balance = float(user.demo_balance or 0)
                    else:
                        balance = float(user.binance_balance or 0)

                    self._user_balances.set(user_id, balance)
                    return balance
        except Exception as e:
            logger.exception(f"获取用户余额失败: {e}")

        return 0

    def cleanup_expired_balances(self):
        """清理过期余额缓存"""
        self._user_balances.cleanup()

    def get_balance_cache_stats(self) -> Dict[str, Any]:
        """获取余额缓存统计信息"""
        return {
            "cache_size": self._user_balances.size(),
            "max_size": self._USER_BALANCE_MAX_SIZE,
            "ttl_seconds": self._USER_BALANCE_TTL
        }
    
    async def process_signal(
        self,
        kol_trade: KolTrade,
        config_ids: Set[int]
    ) -> List[TradeParams]:
        """处理 KOL 信号"""
        self._total_signals_processed += 1

        # 判断交易来源
        trade_source = kol_trade.source

        # 根据来源确定交易对（统一转换为币安交易对格式）
        if trade_source == TradeSource.BINANCE.value:
            # 币安交易：使用交易中携带的交易对信息 (格式: BTC)
            if not kol_trade.coin:
                logger.debug(f"跳过无效币安交易: coin 为空")
                self._signals_filtered += 1
                return []
            binance_symbol = f"{kol_trade.coin}USDT"
            if binance_symbol == "USDT":
                logger.debug(f"跳过无效币安交易: {kol_trade.coin}")
                self._signals_filtered += 1
                return []
        elif trade_source == TradeSource.HYPERLIQUID.value:
            # Hyperliquid 交易：转换为币安交易对
            binance_symbol = get_binance_symbol(kol_trade.coin)
            if not binance_symbol:
                logger.debug(f"跳过现货信号: {kol_trade.coin}")
                self._signals_filtered += 1
                return []
        elif trade_source == TradeSource.GATE.value:
            # Gate 交易：Gate 使用标准币种名称（如 PEPE），直接添加 USDT 后缀
            # Gate 合约格式: PEPE_USDT -> coin: PEPE
            # 币安对应: PEPEUSDT
            if not kol_trade.coin:
                logger.debug(f"跳过无效 Gate 交易: coin 为空")
                self._signals_filtered += 1
                return []
            binance_symbol = f"{kol_trade.coin}USDT"
            if binance_symbol == "USDT":
                logger.debug(f"跳过无效 Gate 交易: {kol_trade.coin}")
                self._signals_filtered += 1
                return []
        else:
            # 未知来源，跳过
            logger.debug(f"跳过未知来源交易: {trade_source}")
            self._signals_filtered += 1
            return []

        # 检查是否是无效交易对（已缓存）
        if await is_invalid_symbol(binance_symbol):
            logger.debug(f"跳过无效交易对: {binance_symbol}")
            self._signals_filtered += 1
            return []

        # 使用 OptimizedKolTracker 处理交易并获取 KOL 状态
        kol_info = await self._kol_tracker.process_trade(kol_trade)

        # 先过滤配置，再批量查询持仓
        valid_configs = []
        for config_id in config_ids:
            config = self._configs.get(config_id)
            if not config:
                continue

            # 如果用户熔断器激活，跳过该配置
            if await self._circuit_breaker.is_open(config.user_id):
                logger.warning(
                    f"用户 {config.user_id} 熔断器激活，跳过配置 {config_id}"
                )
                continue

            # 平台来源匹配检查
            # 交易来源(KOL账户平台)必须与配置指定的KOL平台一致
            config_source = config.source_platform
            if not config_source:
                # source_platform 为空时使用默认值 hyperliquid
                config_source = "hyperliquid"
            trade_source = kol_trade.source

            # 三分支精确匹配：只有来源与配置一致才跟单
            if trade_source != config_source:
                logger.debug(f"平台不匹配跳过: trade={trade_source}, config={config_source}, config_id={config_id}")
                continue

            # 币种过滤
            if not config.is_coin_allowed(kol_trade.coin):
                logger.debug(f"币种被过滤: {kol_trade.coin}, config_id={config_id}")
                continue

            # 方向过滤
            if kol_trade.is_buyer and not config.copy_long:
                logger.debug(f"不跟多: {kol_trade.coin}, config_id={config_id}")
                continue
            if not kol_trade.is_buyer and not config.copy_short:
                logger.debug(f"不跟空: {kol_trade.coin}, config_id={config_id}")
                continue

            valid_configs.append(config)
        
        if not valid_configs:
            return []
        
        # 批量查询所有有效配置的持仓
        valid_config_ids = {c.config_id for c in valid_configs}
        positions_map = await self._batch_get_positions(valid_config_ids, binance_symbol)
        
        # 为每个配置计算交易参数
        trade_params_list = []
        
        for config in valid_configs:
            # 从预加载的map中获取持仓
            current_position = positions_map.get(config.config_id)
            
            # 计算交易参数
            params = await self._calculate_trade_params(
                kol_trade=kol_trade,
                config=config,
                kol_info=kol_info,
                binance_symbol=binance_symbol,
                current_position=current_position  # 传入预加载的持仓
            )
            
            if params:
                trade_params_list.append(params)
                self._total_params_generated += 1
        
        return trade_params_list
    
    async def _calculate_trade_params(
        self,
        kol_trade: KolTrade,
        config: FollowConfig,
        kol_info: Dict,
        binance_symbol: str,
        current_position: Optional[Dict] = None
    ) -> Optional[TradeParams]:
        """计算单个配置的交易参数 """
        try:
            side = "BUY" if kol_trade.is_buyer else "SELL"
            
            if current_position is None:
                current_position = await self._get_user_position(
                    config.config_id,
                    binance_symbol
                )
            
            # 判断交易类型
            trade_type = self._determine_trade_type(
                side=side,
                current_position=current_position,
                kol_trade=kol_trade,
                kol_position=kol_info['position'],
                kol_position_before=kol_info.get('position_before')
            )
            
            # 如果返回 None，表示跳过跟单
            if trade_type is None:
                return None
            
            # 计算交易数量
            size = await self._calculate_size(
                kol_trade=kol_trade,
                config=config,
                kol_info=kol_info,
                current_position=current_position,
                trade_type=trade_type
            )
            
            if size <= 0:
                return None
            
            # 使用 KOL 实际杠杆
            leverage = kol_info['leverage']
            margin_type_raw = kol_info['margin_type'].upper()

            # 标准化保证金类型：CROSS -> CROSSED
            if margin_type_raw == 'CROSS':
                margin_type = 'CROSSED'
            elif margin_type_raw in ('CROSSED', 'ISOLATED'):
                margin_type = margin_type_raw
            else:
                margin_type = 'CROSSED'  # 默认全仓

            if config.margin_mode == MarginMode.CUSTOM:
                custom_margin = config.custom_margin_type.upper()
                # 标准化自定义保证金类型
                if custom_margin == 'CROSS':
                    margin_type = 'CROSSED'
                elif custom_margin in ('CROSSED', 'ISOLATED'):
                    margin_type = custom_margin
                else:
                    margin_type = 'CROSSED'  # 默认全仓
            
            reduce_only = trade_type in (TradeType.REDUCE, TradeType.CLOSE)
            
            return TradeParams(
                config_id=config.config_id,
                user_id=config.user_id,
                symbol=binance_symbol,
                side=side,
                size=size,
                leverage=leverage,
                margin_type=margin_type,
                reduce_only=reduce_only,
                trade_type=trade_type,
                kol_trade=kol_trade
            )
            
        except Exception as e:
            logger.exception(f"计算交易参数失败: {e}")
            return None
    
    def _determine_trade_type(
        self,
        side: str,
        current_position: Optional[Dict],
        kol_trade: KolTrade,
        kol_position: float,
        kol_position_before: float = None
    ) -> Optional[TradeType]:
        """判断交易类型"""
        # 使用 KOL 交易前的持仓来判断交易类型
        if kol_position_before is not None:
            # KOL 交易前没有持仓 -> 开仓
            if abs(kol_position_before) < 0.0001:
                # 用户没有持仓 -> 跟单开仓
                if not current_position or current_position.get("total_size", 0) == 0:
                    return TradeType.OPEN
                
                # 用户有持仓，判断方向是否一致
                position_side = current_position.get("side", "LONG")
                kol_is_long = kol_trade.is_buyer  # 买入=做多
                
                if (position_side == "LONG" and kol_is_long) or (position_side == "SHORT" and not kol_is_long):
                    # 方向一致 -> 加仓
                    return TradeType.ADD
                else:
                    # 方向相反 -> 不跟单（需要先平仓再开反向）
                    logger.debug(f"KOL 开仓但用户持仓方向相反，跳过: {kol_trade.coin}")
                    return None  # 跳过跟单
            
            # KOL 交易前有持仓 -> 判断是加仓还是减仓/平仓
            kol_was_long = kol_position_before > 0
            kol_is_buying = kol_trade.is_buyer
            
            # 追踪交易类型判断
            logger.debug(
                f"交易类型判断: coin={kol_trade.coin}, "
                f"KOL交易前持仓={kol_position_before:.4f}({'多' if kol_was_long else '空'}), "
                f"KOL操作={'买入' if kol_is_buying else '卖出'}, "
                f"用户持仓={current_position.get('side') if current_position else '无'} "
                f"{current_position.get('total_size', 0) if current_position else 0:.4f}"
            )
            
            # 同向操作 = 加仓
            if (kol_was_long and kol_is_buying) or (not kol_was_long and not kol_is_buying):
                # 用户没有持仓 -> 跟单开仓（用户可能刚开始跟单）
                if not current_position or current_position.get("total_size", 0) == 0:
                    logger.debug(f"KOL 加仓但用户无持仓，跟单开仓: {kol_trade.coin}")
                    return TradeType.OPEN  # 用户开仓
                
                # 用户有持仓，判断方向是否一致
                position_side = current_position.get("side", "LONG")
                if (position_side == "LONG" and kol_was_long) or (position_side == "SHORT" and not kol_was_long):
                    return TradeType.ADD
                else:
                    logger.debug(f"KOL 加仓但用户持仓方向不一致，跳过: {kol_trade.coin}")
                    return None  # 跳过跟单
            
            # 反向操作 = 减仓/平仓
            else:
                # 用户没有持仓 -> 不跟单平仓
                if not current_position or current_position.get("total_size", 0) == 0:
                    logger.debug(f"KOL 平仓但用户无持仓，跳过: {kol_trade.coin}")
                    return None  # 跳过跟单
                
                # 用户有持仓，判断方向是否一致
                position_side = current_position.get("side", "LONG")
                
                # 详细日志：追踪平仓判断
                logger.debug(
                    f"KOL 平仓判断: coin={kol_trade.coin}, "
                    f"KOL之前={'多' if kol_was_long else '空'}, "
                    f"KOL操作={'买' if kol_is_buying else '卖'}, "
                    f"用户持仓={position_side}, "
                    f"KOL交易前持仓={kol_position_before:.4f}, "
                    f"KOL交易后持仓={kol_position:.4f}"
                )
                
                if (position_side == "LONG" and kol_was_long) or (position_side == "SHORT" and not kol_was_long):
                    # 方向一致，判断是全部平仓还是减仓
                    if abs(kol_position) < 0.0001:
                        logger.debug(f"KOL 完全平仓 {kol_trade.coin}，用户也全部平仓")
                        return TradeType.CLOSE
                    return TradeType.REDUCE
                else:
                    logger.debug(f"KOL 平仓但用户持仓方向不一致，跳过: {kol_trade.coin} (KOL={'多' if kol_was_long else '空'}, 用户={position_side})")
                    return None  # 跳过跟单
        
        # 没有 kol_position_before，无法准确判断 KOL 的操作类型，跳过跟单
        logger.warning(f"缺少 KOL 交易前持仓信息，跳过跟单: {kol_trade.coin}")
        return None  # 跳过跟单
    
    async def _calculate_size(
        self,
        kol_trade: KolTrade,
        config: FollowConfig,
        kol_info: Dict,
        current_position: Optional[Dict],
        trade_type: TradeType
    ) -> float:
        """计算交易数量"""
        
        # 平仓/减仓
        if trade_type == TradeType.CLOSE:
            # 全部平仓
            if current_position:
                return abs(current_position.get("total_size", 0))
            return 0
        
        if trade_type == TradeType.REDUCE:
            # 比例减仓
            if not current_position:
                logger.warning("减仓信号但用户无持仓")
                return 0
            
            user_position_size = abs(current_position.get("total_size", 0))
            
            # 使用 KOL 交易前的持仓计算比例（如果有）
            kol_position_before = kol_info.get('position_before')
            if kol_position_before is not None and abs(kol_position_before) > 0.0001:
                # 使用交易前持仓计算减仓比例
                kol_position_for_ratio = abs(kol_position_before)
            else:
                # 降级方案：使用交易后持仓 + 交易数量
                kol_position_for_ratio = abs(kol_info['position']) + kol_trade.size
                logger.debug(f"使用降级方案计算减仓比例: {kol_position_for_ratio:.4f}")
            
            # KOL 持仓为 0（完全平仓）
            if kol_position_for_ratio <= 0.0001:
                logger.warning(f"KOL 持仓为 0，转为全部平仓")
                return user_position_size

            # 计算减仓比例
            reduce_ratio = min(kol_trade.size / abs(kol_position_for_ratio), 1.0)  # 限制最大 100%
            user_reduce_size = user_position_size * reduce_ratio
            
            # 确保不超过用户持仓
            user_reduce_size = min(user_reduce_size, user_position_size)
            
            # 检查最小减仓金额
            reduce_value = user_reduce_size * kol_trade.price
            if reduce_value < config.min_position and kol_trade.price > 0:
                # 使用最小金额对应的数量，但不超过用户持仓
                min_reduce_size = config.min_position / kol_trade.price
                user_reduce_size = min(min_reduce_size, user_position_size)
                logger.debug(f"减仓金额${reduce_value:.2f} < 最小金额${config.min_position:.2f}，调整为{user_reduce_size:.6f}")
            
            logger.debug(
                f"减仓计算: KOL交易前持仓={kol_position_for_ratio:.4f}, "
                f"KOL减仓={kol_trade.size:.4f}, "
                f"比例={reduce_ratio:.2%}, "
                f"用户持仓={user_position_size:.4f}, "
                f"用户减仓={user_reduce_size:.4f}"
            )
            
            return user_reduce_size
        
        # 开仓/加仓
        copy_mode = config.copy_mode
        if isinstance(copy_mode, str):
            try:
                copy_mode = CopyMode(copy_mode)
            except ValueError:
                logger.error(f"无效的 copy_mode: {copy_mode}, config_id={config.config_id}")
                return 0

        # 判断 KOL 来源
        kol_source = kol_trade.source

        if copy_mode == CopyMode.FIXED:
            # 固定金额
            copy_value = config.fixed_amount
            logger.debug(f"固定金额模式: copy_value=${copy_value:.2f}")
        elif copy_mode == CopyMode.RATIO:
            # 定比跟单: 用户余额 * (KOL交易/KOL余额) * 比例
            kol_balance = kol_info['balance']
            if kol_balance <= 0:
                # KOL 余额未初始化
                if kol_source == 'hyperliquid':
                    # Hyperliquid KOL 可以获取余额，如果未初始化则跳过
                    logger.warning(f"KOL余额未初始化，跳过跟单: config_id={config.config_id}")
                    return 0
                else:
                    # 非 Hyperliquid KOL (Binance/Gate) 无法获取真实余额
                    # 回退到固定比例模式：使用 copy_ratio 作为乘数
                    copy_value = kol_trade.value * config.copy_ratio
                    logger.debug(
                        f"非HL KOL 余额未初始化，回退到固定比例模式: "
                        f"KOL交易=${kol_trade.value:.2f} * {config.copy_ratio} = ${copy_value:.2f}"
                    )
            else:
                # 获取用户余额
                user_balance = await self.get_user_balance(config.user_id)
                if user_balance <= 0:
                    # HL Agent 模式：binance_balance 不代表链上余额，
                    # 首单回退到固定比例模式，后续成交后会更新缓存余额
                    if config.execution_mode == 'hyperliquid_agent':
                        copy_value = kol_trade.value * config.copy_ratio
                        logger.warning(
                            f"HL Agent 用户链上余额未初始化，回退到固定比例模式: "
                            f"user_id={config.user_id}, "
                            f"KOL交易=${kol_trade.value:.2f} × {config.copy_ratio} = ${copy_value:.2f}"
                        )
                    else:
                        logger.warning(f"用户余额为0，跳过跟单: user_id={config.user_id}")
                        return 0
                else:
                    # 定比跟单: 直接用 KOL 交易价值 * 跟单比例
                    copy_value = kol_trade.value * config.copy_ratio
                    logger.debug(
                        f"定比模式: KOL交易=${kol_trade.value:.2f}, "
                        f"用户余额=${user_balance:.2f}, 比例={config.copy_ratio}, "
                        f"跟单价值=${copy_value:.2f}"
                    )
        else:
            # 固定比例: KOL交易金额 * 比例
            copy_value = kol_trade.value * config.copy_ratio
            logger.debug(f"固定比例模式: KOL交易=${kol_trade.value:.2f} * {config.copy_ratio} = ${copy_value:.2f}")
        
        # 检查最小下单金额：小于最小金额时使用最小金额
        if copy_value < config.min_position:
            logger.debug(f"跟单金额${copy_value:.2f} < 最小金额${config.min_position:.2f}，使用最小金额")
            copy_value = config.min_position
        
        # 检查最大持仓限制
        current_value = 0.0
        if current_position:
            current_value = abs(current_position.get("total_size", 0)) * kol_trade.price

        if current_value + copy_value > config.max_position:
            copy_value = max(0, config.max_position - current_value)
        
        # 转换为数量
        if kol_trade.price <= 0:
            logger.error(f"KOL 交易价格无效 ({kol_trade.price})，无法计算跟单数量: trade_id={kol_trade.tid}")
            return 0

        return copy_value / kol_trade.price
    
    async def _get_user_position(
        self,
        config_id: int,
        symbol: str
    ) -> Optional[Dict]:
        """获取用户当前持仓（单个查询，用于向后兼容）"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyPosition).where(
                        HLCopyPosition.config_id == config_id,
                        HLCopyPosition.symbol == symbol,
                        HLCopyPosition.status == "open"
                    )
                )
                position = result.scalar_one_or_none()

                if position:
                    return {
                        "total_size": position.total_size,
                        "avg_price": position.avg_entry_price,
                        "side": position.side  # 保持 LONG/SHORT，不要转换
                    }
        except Exception as e:
            logger.exception(f"获取用户持仓失败: {e}")
        
        return None
    
    async def _batch_get_positions(
        self,
        config_ids: Set[int],
        symbol: str
    ) -> Dict[int, Optional[Dict]]:
        """批量查询持仓"""
        if not config_ids:
            return {}
        
        try:
            async with AsyncSessionLocal() as db:
                # 一次查询所有配置的持仓
                result = await db.execute(
                    select(HLCopyPosition).where(
                        HLCopyPosition.config_id.in_(config_ids),
                        HLCopyPosition.symbol == symbol,
                        HLCopyPosition.status == "open"
                    )
                )
                positions = result.scalars().all()
                
                # 转换为map
                result = {}
                for pos in positions:
                    result[pos.config_id] = {
                        "total_size": pos.total_size,
                        "avg_price": pos.avg_entry_price,
                        "side": pos.side  # 保持 LONG/SHORT，不要转换
                    }
                
                # 补充没有持仓的配置（返回None）
                for config_id in config_ids:
                    if config_id not in result:
                        result[config_id] = None
                
                logger.debug(f"批量查询持仓: {len(config_ids)}个配置, {len(positions)}个有持仓")
                return result
                
        except Exception as e:
            logger.exception(f"批量获取持仓失败: {e}")
            # 失败时返回空map，让后续逻辑使用单个查询
            return {config_id: None for config_id in config_ids}
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        tracker_stats = self._kol_tracker.get_stats()
        
        return {
            "config_count": len(self._configs),
            "total_signals_processed": self._total_signals_processed,
            "total_params_generated": self._total_params_generated,
            "signals_filtered": self._signals_filtered,
            "kol_tracker": tracker_stats,
        }
    
    def clear(self):
        """清空配置"""
        self._configs.clear()
        self._user_balances.clear()
        self._total_signals_processed = 0
        self._total_params_generated = 0
        self._signals_filtered = 0


# 全局单例
_signal_processor: Optional[SignalProcessor] = None


def get_signal_processor() -> SignalProcessor:
    """获取 SignalProcessor 单例"""
    global _signal_processor
    if _signal_processor is None:
        _signal_processor = SignalProcessor()
    return _signal_processor
