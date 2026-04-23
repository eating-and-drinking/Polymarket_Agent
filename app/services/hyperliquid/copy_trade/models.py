"""Follow 系统 - 数据模型"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from enum import Enum

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class CopyMode(str, Enum):
    FIXED = "fixed"
    RATIO = "ratio"
    FIXED_RATIO = "fixed_ratio"


class MarginMode(str, Enum):
    FOLLOW = "follow"
    CUSTOM = "custom"


class TradeSource(str, Enum):
    """交易来源平台"""
    HYPERLIQUID = "hyperliquid"
    BINANCE = "binance"
    GATE = "gate"


class TradeType(str, Enum):
    OPEN = "open"
    ADD = "add"
    REDUCE = "reduce"
    CLOSE = "close"


@dataclass
class KolTrade:
    """KOL 成交信息 - 从各平台 WebSocket 解析出的 KOL 交易"""
    wallet: str              # KOL 标识 (HL 为钱包地址，币安为 kol_{id})
    coin: str                # 币种 (如 BTC, ETH)
    side: str                # 方向: B (买) / A (卖)
    size: float              # 成交数量
    price: float             # 成交价格
    value: float             # 成交金额 (size * price)
    tid: int                 # 唯一交易ID
    hash: str                # 交易哈希 (用于聚合)
    time: int                # 成交时间戳 (毫秒)
    is_buyer: bool           # KOL 是否是买方
    source: str = "hyperliquid"  # 交易来源: hyperliquid | binance (默认 HL)
    
    # KOL 名称（用于显示）
    kol_name: Optional[str] = None

    # 币安特有字段（可选）
    binance_order_id: Optional[str] = None
    binance_account_id: Optional[int] = None

    @classmethod
    def from_hyperliquid_trade(cls, trade: Dict[str, Any], kol_wallet: str) -> Optional['KolTrade']:
        """从 Hyperliquid WebSocket 数据创建 KolTrade"""
        try:
            coin = trade.get("coin", "")
            side = trade.get("side", "")
            size = float(trade.get("sz", 0))
            price = float(trade.get("px", 0))
            tid = int(trade.get("tid", 0))
            hash_val = trade.get("hash", "")
            time_val = int(trade.get("time", 0))

            users = trade.get("users", [])
            if len(users) < 2:
                logger.warning(f"trade 数据 users 字段不完整: {users}")
                return None

            kol_lower = kol_wallet.lower()

            buyer = users[0].lower()
            seller = users[1].lower()

            if kol_lower == buyer:
                is_buyer = True
            elif kol_lower == seller:
                is_buyer = False
            else:
                logger.warning(f"KOL {kol_wallet[:10]}... 不在 users 中: {users}")
                return None

            return cls(
                wallet=kol_lower,
                source=TradeSource.HYPERLIQUID.value,
                coin=coin,
                side=side,
                size=size,
                price=price,
                value=size * price,
                tid=tid,
                hash=hash_val,
                time=time_val,
                is_buyer=is_buyer,
            )
        except Exception as e:
            logger.exception(f"解析 Hyperliquid trade 数据失败: {e}")
            return None

    @classmethod
    def from_binance_trade(
        cls,
        trade_data: Dict[str, Any],
        kol_account_id: int,
        symbol: str
    ) -> Optional['KolTrade']:
        """从币安 ORDER_TRADE_UPDATE 事件创建 KolTrade

        Args:
            trade_data: 币安 WebSocket 事件数据
            kol_account_id: BinanceKolAccount 的数据库 ID
            symbol: 币安交易对 (如 BTCUSDT)
        """
        try:
            # 提取交易信息
            o = trade_data.get("o", {})

            order_id = str(o.get("i", ""))  # 订单ID
            side = o.get("S", "")  # 买卖方向: BUY | SELL
            size = float(o.get("l", 0))  # 本次成交量
            price = float(o.get("L", 0))  # 成交价格
            order_status = o.get("X", "")  # 订单状态
            time_ms = int(o.get("T", 0))  # 成交时间

            # 不过滤，订单状态由上游 _handle_message 过滤

            # 转换方向
            binance_side = "B" if side == "BUY" else "A"
            is_buyer = side == "BUY"

            # 生成唯一的 tid (使用订单ID + 时间戳)
            tid = int(f"{order_id}{time_ms}")

            # 生成 hash
            hash_val = f"binance_{kol_account_id}_{order_id}"

            # 转换币种符号 (BTCUSDT -> BTC)
            coin = symbol.replace("USDT", "").replace("USDC", "").replace("BUSD", "")

            return cls(
                wallet=f"kol_{kol_account_id}",
                source=TradeSource.BINANCE.value,
                coin=coin,
                side=binance_side,
                size=size,
                price=price,
                value=size * price,
                tid=tid,
                hash=hash_val,
                time=time_ms,
                is_buyer=is_buyer,
                binance_order_id=order_id,
                binance_account_id=kol_account_id,
            )
        except Exception as e:
            logger.exception(f"解析币安 trade 数据失败: {e}")
            return None

    # 保持向后兼容
    @classmethod
    def from_trade_data(cls, trade: Dict[str, Any], kol_wallet: str) -> Optional['KolTrade']:
        """从 Hyperliquid WebSocket 数据创建 KolTrade (向后兼容)"""
        return cls.from_hyperliquid_trade(trade, kol_wallet)

    def to_dict(self) -> Dict[str, Any]:
        result = {
            "wallet": self.wallet,
            "source": self.source,
            "coin": self.coin,
            "side": self.side,
            "size": self.size,
            "price": self.price,
            "value": self.value,
            "tid": self.tid,
            "hash": self.hash,
            "time": self.time,
            "is_buyer": self.is_buyer,
        }
        if self.kol_name:
            result["kol_name"] = self.kol_name
        if self.binance_order_id:
            result["binance_order_id"] = self.binance_order_id
        if self.binance_account_id:
            result["binance_account_id"] = self.binance_account_id
        return result


@dataclass
class FollowConfig:
    """跟单配置 - 从数据库加载的用户跟单配置"""
    config_id: int           # 配置ID
    user_id: int
    kol_wallet: str          # KOL 标识: HL(0x...), Binance(kol_{id}), Gate(gate_kol_{id})
    source_platform: str = "hyperliquid"  # 跟单来源平台: hyperliquid | binance | gate

    # 小号跟单专用字段
    kol_account_id: int = 0  # 小号ID (Binance/Gate 专用)
    kol_id: str = ""         # KOL在平台的ID (portfolio_id/leader_id)

    copy_mode: CopyMode = CopyMode.RATIO
    copy_ratio: float = 1.0
    fixed_amount: float = 100.0
    max_position: float = 10000.0
    min_position: float = 5.0

    max_leverage: int = 50

    margin_mode: MarginMode = MarginMode.FOLLOW
    custom_margin_type: str = "cross"

    copy_long: bool = True
    copy_short: bool = True

    coin_whitelist: List[str] = field(default_factory=list)
    coin_blacklist: List[str] = field(default_factory=list)

    # 币安特有配置
    symbol: str = ""  # 交易对 (BTCUSDT/BTC_USDT)

    is_demo: bool = False
    execution_mode: str = "binance"  # binance | hyperliquid_agent
    binance_api_key: Optional[str] = None
    binance_api_secret: Optional[str] = None

    @property
    def kol_identifier(self) -> str:
        """获取标准化的 KOL 标识符

        根据 kol_wallet 格式返回统一格式的标识符：
        - hyperliquid: 0x... (小写钱包地址)
        - binance: kol_{id} -> binance:{id}
        - gate: gate_kol_{id} -> gate:{id}
        """
        kol_wallet = self.kol_wallet or ""

        if kol_wallet.startswith("kol_"):
            # 币安格式: kol_123 -> binance:123
            try:
                kol_id = kol_wallet.split("_")[1]
                return f"binance:{kol_id}"
            except (IndexError, ValueError):
                return kol_wallet
        elif kol_wallet.startswith("gate_kol_"):
            # Gate 格式: gate_kol_123 -> gate:123
            try:
                kol_id = kol_wallet.split("_")[2]
                return f"gate:{kol_id}"
            except (IndexError, ValueError):
                return kol_wallet
        else:
            # Hyperliquid 格式: 0x...
            return kol_wallet.lower()

    def is_coin_allowed(self, coin: str) -> bool:
        coin_upper = coin.upper()

        if self.coin_whitelist:
            return coin_upper in [c.upper() for c in self.coin_whitelist]

        if self.coin_blacklist:
            return coin_upper not in [c.upper() for c in self.coin_blacklist]

        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "config_id": self.config_id,
            "user_id": self.user_id,
            "kol_wallet": self.kol_wallet,
            "source_platform": self.source_platform,
            "kol_account_id": self.kol_account_id,
            "kol_id": self.kol_id,
            "copy_mode": self.copy_mode.value if isinstance(self.copy_mode, CopyMode) else self.copy_mode,
            "copy_ratio": self.copy_ratio,
            "fixed_amount": self.fixed_amount,
            "max_position": self.max_position,
            "margin_mode": self.margin_mode.value if isinstance(self.margin_mode, MarginMode) else self.margin_mode,
            "custom_margin_type": self.custom_margin_type,
            "coin_whitelist": self.coin_whitelist,
            "coin_blacklist": self.coin_blacklist,
            "symbol": self.symbol,
            "is_demo": self.is_demo,
            "execution_mode": self.execution_mode,
        }


@dataclass
class TradeParams:
    """交易参数 - 计算后的跟单交易参数"""
    config_id: int
    user_id: int
    symbol: str
    side: str
    size: float
    leverage: int
    margin_type: str
    reduce_only: bool = False
    trade_type: TradeType = TradeType.OPEN
    
    kol_trade: Optional[KolTrade] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "config_id": self.config_id,
            "user_id": self.user_id,
            "symbol": self.symbol,
            "side": self.side,
            "size": self.size,
            "leverage": self.leverage,
            "margin_type": self.margin_type,
            "reduce_only": self.reduce_only,
            "trade_type": self.trade_type.value if isinstance(self.trade_type, TradeType) else self.trade_type,
        }


@dataclass
class TradeResult:
    """交易结果 - 币安下单执行结果"""
    config_id: int
    user_id: int
    success: bool
    order_id: Optional[str] = None
    filled_size: float = 0.0
    filled_price: float = 0.0
    error_message: Optional[str] = None
    execution_time_ms: float = 0.0
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "config_id": self.config_id,
            "user_id": self.user_id,
            "success": self.success,
            "order_id": self.order_id,
            "filled_size": self.filled_size,
            "filled_price": self.filled_price,
            "error_message": self.error_message,
            "execution_time_ms": self.execution_time_ms,
        }


@dataclass
class AggregatedKolTrade:
    """聚合后的 KOL 交易 - 同一订单可能分多笔成交，按 hash 聚合"""
    wallet: str
    source: str  # 交易来源: hyperliquid | binance
    coin: str
    side: str
    total_size: float
    avg_price: float
    total_value: float
    hash: str
    first_tid: int
    last_tid: int
    trade_count: int
    first_time: int
    last_time: int
    is_buyer: bool

    trades: List[KolTrade] = field(default_factory=list)

    @classmethod
    def from_trades(cls, trades: List[KolTrade]) -> Optional['AggregatedKolTrade']:
        if not trades:
            return None

        first = trades[0]
        total_size = sum(t.size for t in trades)
        total_value = sum(t.value for t in trades)
        avg_price = total_value / total_size if total_size > 0 else 0

        return cls(
            wallet=first.wallet,
            source=first.source,
            coin=first.coin,
            side=first.side,
            total_size=total_size,
            avg_price=avg_price,
            total_value=total_value,
            hash=first.hash,
            first_tid=min(t.tid for t in trades),
            last_tid=max(t.tid for t in trades),
            trade_count=len(trades),
            first_time=min(t.time for t in trades),
            last_time=max(t.time for t in trades),
            is_buyer=first.is_buyer,
            trades=trades,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wallet": self.wallet,
            "source": self.source,
            "coin": self.coin,
            "side": self.side,
            "total_size": self.total_size,
            "avg_price": self.avg_price,
            "total_value": self.total_value,
            "hash": self.hash,
            "first_tid": self.first_tid,
            "last_tid": self.last_tid,
            "trade_count": self.trade_count,
            "first_time": self.first_time,
            "last_time": self.last_time,
            "is_buyer": self.is_buyer,
        }
