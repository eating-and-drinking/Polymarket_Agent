"""Follow 系统 - 币安交易解析器

将币安 WebSocket 事件转换为 KolTrade 格式
支持币安期货用户数据流 (USER_DATA_STREAM)
"""
import time as time_module
import asyncio
from typing import Any, Callable, Dict, Optional, Set
from dataclasses import dataclass

from app.utils.logger import setup_logger
from app.services.hyperliquid.copy_trade.models import KolTrade

logger = setup_logger(__name__)


@dataclass
class BinanceTradeParserStats:
    """解析器统计"""
    total_events: int = 0
    order_trade_updates: int = 0
    account_updates: int = 0  # 新增
    filled_orders: int = 0
    ignored_orders: int = 0
    parse_errors: int = 0
    last_parse_time: Optional[float] = None


@dataclass
class BinanceAccountUpdate:
    """币安账户更新事件

    用于同步 KOL 的持仓和余额信息
    """
    kol_account_id: int
    balances: Dict[str, float]  # asset -> wallet_balance
    positions: Dict[str, float]  # symbol -> position_amount
    update_time: int


class BinanceTradeParser:
    """币安交易解析器

    将币安 WebSocket 事件转换为 KolTrade

    支持的事件类型：
    - ORDER_TRADE_UPDATE: 订单和成交更新
    - ACCOUNT_UPDATE: 账户余额和持仓更新

    ORDER_TRADE_UPDATE 示例事件数据：
    {
        "e": "ORDER_TRADE_UPDATE",
        "T": 1499403108653,
        "o": {
            "s": "BTCUSDT",      # 交易对
            "i": "12345",        # 订单ID
            "S": "BUY",          # 方向
            "q": "1.5",          # 订单数量
            "p": "50000",        # 订单价格
            "ap": "50000.5",     # 平均成交价格
            "l": "1.5",          # 本次成交量
            "L": "50000.5",      # 成交价格
            "X": "FILLED",       # 订单状态
            "T": 1234567890000   # 成交时间
        }
    }

    ACCOUNT_UPDATE 示例事件数据：
    {
        "e": "ACCOUNT_UPDATE",
        "E": 1564745428935,
        "a": {
            "B": [{"a": "USDT", "wb": "122624.12345678"}],
            "P": [{
                "s": "BTCUSDT",
                "pa": "1.5",
                "ps": "LONG"
            }]
        }
    }
    """

    # 币安事件类型
    EVENT_ORDER_TRADE_UPDATE = "ORDER_TRADE_UPDATE"
    EVENT_ACCOUNT_UPDATE = "ACCOUNT_UPDATE"

    # 订单状态
    STATUS_FILLED = "FILLED"

    # 方向映射
    SIDE_BUY = "BUY"
    SIDE_SELL = "SELL"

    # 持仓方向
    POSITION_SIDE_LONG = "LONG"
    POSITION_SIDE_SHORT = "SHORT"
    POSITION_SIDE_BOTH = "BOTH"

    def __init__(self):
        self._stats = BinanceTradeParserStats()

        # 回调函数
        self._trade_callbacks: Set[Callable[[KolTrade], Any]] = set()
        self._account_callbacks: Set[Callable[[BinanceAccountUpdate], Any]] = set()  # 新增

        # KOL 账户映射 (account_id -> symbol)
        self._kol_symbols: Dict[int, str] = {}

        # 锁
        self._lock = asyncio.Lock()

    @property
    def stats(self) -> BinanceTradeParserStats:
        """获取统计信息"""
        return self._stats

    def register_kol_account(self, kol_account_id: int, symbol: str):
        """注册 KOL 账户

        Args:
            kol_account_id: BinanceKolAccount 的数据库 ID
            symbol: 币安交易对 (如 BTCUSDT)
        """
        self._kol_symbols[kol_account_id] = symbol
        logger.debug(f"注册 KOL 账户: id={kol_account_id}, symbol={symbol}")

    def unregister_kol_account(self, kol_account_id: int):
        """取消注册 KOL 账户"""
        if kol_account_id in self._kol_symbols:
            del self._kol_symbols[kol_account_id]
            logger.debug(f"取消注册 KOL 账户: id={kol_account_id}")

    def get_kol_symbol(self, kol_account_id: int) -> Optional[str]:
        """获取 KOL 的交易对"""
        return self._kol_symbols.get(kol_account_id)

    def add_trade_callback(self, callback: Callable[[KolTrade], Any]):
        """添加交易回调

        Args:
            callback: 回调函数，接收解析后的 KolTrade
        """
        self._trade_callbacks.add(callback)
        logger.debug(f"添加交易回调: {callback.__name__}")

    def remove_trade_callback(self, callback: Callable[[KolTrade], Any]):
        """移除交易回调"""
        self._trade_callbacks.discard(callback)

    def add_account_callback(self, callback: Callable[[BinanceAccountUpdate], Any]):
        """添加账户更新回调

        Args:
            callback: 回调函数，接收解析后的 BinanceAccountUpdate
        """
        self._account_callbacks.add(callback)
        logger.debug(f"添加账户回调: {callback.__name__}")

    def remove_account_callback(self, callback: Callable[[BinanceAccountUpdate], Any]):
        """移除账户更新回调"""
        self._account_callbacks.discard(callback)

    def parse_event(self, event_data: Dict[str, Any]) -> Optional[KolTrade]:
        """解析币安 WebSocket 事件

        Args:
            event_data: 币安 WebSocket 原始数据

        Returns:
            解析后的 KolTrade，失败返回 None
        """
        self._stats.total_events += 1

        event_type = event_data.get("e")
        if not event_type:
            logger.warning("收到无效事件：缺少事件类型")
            self._stats.parse_errors += 1
            return None

        # 只处理 ORDER_TRADE_UPDATE 事件
        if event_type != self.EVENT_ORDER_TRADE_UPDATE:
            # 如果是 ACCOUNT_UPDATE，单独处理（不返回 KolTrade）
            if event_type == self.EVENT_ACCOUNT_UPDATE:
                self._handle_account_update(event_data)
            return None

        self._stats.order_trade_updates += 1

        # 解析订单数据
        order_data = event_data.get("o")
        if not order_data:
            logger.warning("收到无效事件：缺少订单数据")
            self._stats.parse_errors += 1
            return None

        # 提取 KOL 账户 ID
        user_id = event_data.get("_user_id")
        if not user_id or not user_id.startswith("kol_"):
            logger.warning("收到无效事件：缺少用户 ID")
            return None

        try:
            kol_account_id = int(user_id.split("_")[1])
        except (ValueError, IndexError):
            logger.warning(f"解析 KOL 账户 ID 失败: {user_id}")
            return None

        # 获取交易对
        symbol = self._kol_symbols.get(kol_account_id)
        if not symbol:
            # 尝试从事件中获取
            symbol = order_data.get("s", "")

        # 解析交易
        kol_trade = KolTrade.from_binance_trade(
            trade_data=event_data,
            kol_account_id=kol_account_id,
            symbol=symbol
        )

        if kol_trade is None:
            self._stats.ignored_orders += 1
            return None

        self._stats.filled_orders += 1
        # 使用更安全的方式获取时间
        try:
            self._stats.last_parse_time = asyncio.get_event_loop().time()
        except RuntimeError:
            # 当没有运行的事件循环时，使用 time.time()
            self._stats.last_parse_time = time_module.time()

        logger.debug(
            f"解析币安交易: kol_id={kol_account_id}, "
            f"coin={kol_trade.coin}, side={kol_trade.side}, "
            f"size={kol_trade.size}, price={kol_trade.price}"
        )

        return kol_trade

    def _handle_account_update(self, event_data: Dict[str, Any]) -> Optional[BinanceAccountUpdate]:
        """处理 ACCOUNT_UPDATE 事件

        用于同步 KOL 的持仓和余额信息
        """
        self._stats.account_updates += 1

        # 提取 KOL 账户 ID
        user_id = event_data.get("_user_id")
        if not user_id or not user_id.startswith("kol_"):
            logger.warning("收到无效账户更新事件：缺少用户 ID")
            return None

        try:
            kol_account_id = int(user_id.split("_")[1])
        except (ValueError, IndexError):
            logger.warning(f"解析 KOL 账户 ID 失败: {user_id}")
            return None

        # 解析账户数据
        account_data = event_data.get("a")
        if not account_data:
            logger.warning("收到无效账户更新事件：缺少账户数据")
            return None

        # 解析余额
        balances = {}
        balance_data = account_data.get("B", [])
        for balance in balance_data:
            asset = balance.get("a", "")
            wallet_balance = balance.get("wb", "0")
            try:
                balances[asset] = float(wallet_balance)
            except ValueError:
                pass

        # 解析持仓
        positions = {}
        position_data = account_data.get("P", [])
        for position in position_data:
            symbol = position.get("s", "")
            position_amount = position.get("pa", "0")
            position_side = position.get("ps", "BOTH")

            # 只处理多头和空头持仓（BOTH 表示无持仓）
            if position_side in [self.POSITION_SIDE_LONG, self.POSITION_SIDE_SHORT]:
                try:
                    # 持仓数量：多头为正，空头为负
                    amount = float(position_amount)
                    if position_side == self.POSITION_SIDE_SHORT:
                        amount = -abs(amount)
                    else:
                        amount = abs(amount)
                    positions[symbol] = amount
                except ValueError:
                    pass

        # 创建账户更新对象
        account_update = BinanceAccountUpdate(
            kol_account_id=kol_account_id,
            balances=balances,
            positions=positions,
            update_time=event_data.get("E", 0)
        )

        logger.debug(
            f"解析币安账户更新: kol_id={kol_account_id}, "
            f"positions={positions}, balances={list(balances.keys())}"
        )

        return account_update

    async def handle_event(self, event_data: Dict[str, Any]) -> Optional[KolTrade]:
        """处理币安 WebSocket 事件（带回调）

        Args:
            event_data: 币安 WebSocket 原始数据

        Returns:
            解析后的 KolTrade
        """
        event_type = event_data.get("e")

        # 处理 ACCOUNT_UPDATE 事件
        if event_type == self.EVENT_ACCOUNT_UPDATE:
            account_update = self._handle_account_update(event_data)
            if account_update:
                # 触发账户回调
                for callback in self._account_callbacks:
                    try:
                        result = callback(account_update)
                        if asyncio.iscoroutine(result):
                            await result
                    except Exception as e:
                        logger.exception(f"账户回调失败: {e}")
            return None

        # 处理 ORDER_TRADE_UPDATE 事件
        kol_trade = self.parse_event(event_data)

        if kol_trade:
            # 触发交易回调
            for callback in self._trade_callbacks:
                try:
                    result = callback(kol_trade)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception(f"交易回调失败: {e}")

        return kol_trade

    def parse_event_sync(self, event_data: Dict[str, Any]) -> Optional[KolTrade]:
        """同步解析币安 WebSocket 事件

        用于不涉及异步操作的场景
        """
        self._stats.total_events += 1

        event_type = event_data.get("e")
        if event_type != self.EVENT_ORDER_TRADE_UPDATE:
            return None

        self._stats.order_trade_updates += 1

        order_data = event_data.get("o")
        if not order_data:
            self._stats.parse_errors += 1
            return None

        # 提取 KOL 账户 ID
        user_id = event_data.get("_user_id")
        if not user_id or not user_id.startswith("kol_"):
            return None

        try:
            kol_account_id = int(user_id.split("_")[1])
        except (ValueError, IndexError):
            return None

        # 获取交易对
        symbol = self._kol_symbols.get(kol_account_id) or order_data.get("s", "") or ""

        kol_trade = KolTrade.from_binance_trade(
            trade_data=event_data,
            kol_account_id=kol_account_id,
            symbol=symbol
        )

        if kol_trade:
            self._stats.filled_orders += 1
        else:
            self._stats.ignored_orders += 1

        return kol_trade

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        total = self._stats.total_events
        return {
            "total_events": total,
            "order_trade_updates": self._stats.order_trade_updates,
            "account_updates": self._stats.account_updates,  # 新增
            "filled_orders": self._stats.filled_orders,
            "ignored_orders": self._stats.ignored_orders,
            "parse_errors": self._stats.parse_errors,
            "last_parse_time": self._stats.last_parse_time,
            "registered_kols": len(self._kol_symbols),
            "trade_callbacks": len(self._trade_callbacks),
            "account_callbacks": len(self._account_callbacks),  # 新增
            "filled_ratio": (
                self._stats.filled_orders / self._stats.order_trade_updates
                if self._stats.order_trade_updates > 0 else 0
            )
        }

    def reset_stats(self):
        """重置统计信息"""
        self._stats = BinanceTradeParserStats()
        logger.info("币安交易解析器统计已重置")


# 单例模式
_binance_parser: Optional[BinanceTradeParser] = None


def get_binance_trade_parser() -> BinanceTradeParser:
    """获取 BinanceTradeParser 单例"""
    global _binance_parser
    if _binance_parser is None:
        _binance_parser = BinanceTradeParser()
    return _binance_parser
