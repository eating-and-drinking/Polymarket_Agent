"""BinanceTradeParser 单元测试"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.binance_trade_parser import (
    BinanceTradeParser,
    BinanceTradeParserStats,
    BinanceAccountUpdate,
    get_binance_trade_parser
)
from app.services.hyperliquid.copy_trade.models import KolTrade


class TestBinanceTradeParserStats:
    """测试 BinanceTradeParserStats 数据类"""


class TestBinanceTradeParser:
    """测试 BinanceTradeParser 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.parser = BinanceTradeParser()

    def _create_order_trade_event(
        self,
        order_id: str = "12345",
        symbol: str = "BTCUSDT",
        side: str = "BUY",
        size: str = "1.5",
        price: str = "50000.5",
        status: str = "FILLED"
    ) -> dict:
        """创建 ORDER_TRADE_UPDATE 事件"""
        return {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "s": symbol,      # 交易对
                "i": order_id,    # 订单ID
                "S": side,        # 方向
                "q": "2.0",       # 订单数量
                "p": price,       # 订单价格
                "ap": price,      # 平均成交价格
                "l": size,        # 本次成交量
                "L": price,       # 成交价格
                "X": status,      # 订单状态
                "T": 1234567890000  # 成交时间
            }
        }

    def _create_user_event(self, kol_account_id: int, event: dict) -> dict:
        """添加用户信息到事件"""
        event["_user_id"] = f"kol_{kol_account_id}"
        event["_receive_time"] = 1234567890.0
        return event

    def test_init(self):
        """测试初始化"""
        parser = BinanceTradeParser()

        assert parser.get_stats()["total_events"] == 0
        assert parser.get_stats()["registered_kols"] == 0
        assert len(parser._trade_callbacks) == 0

    def test_register_kol_account(self):
        """测试注册 KOL 账户"""
        self.parser.register_kol_account(1, "BTCUSDT")

        assert self.parser.get_kol_symbol(1) == "BTCUSDT"
        assert self.parser.get_stats()["registered_kols"] == 1

    def test_register_kol_account_overwrite(self):
        """测试覆盖注册 KOL 账户"""
        self.parser.register_kol_account(1, "BTCUSDT")
        self.parser.register_kol_account(1, "ETHUSDT")

        assert self.parser.get_kol_symbol(1) == "ETHUSDT"

    def test_unregister_kol_account(self):
        """测试取消注册 KOL 账户"""
        self.parser.register_kol_account(1, "BTCUSDT")
        self.parser.unregister_kol_account(1)

        assert self.parser.get_kol_symbol(1) is None
        assert self.parser.get_stats()["registered_kols"] == 0

    def test_unregister_not_exists(self):
        """测试取消注册不存在的账户"""
        # 不应该抛出异常
        self.parser.unregister_kol_account(999)


class TestBinanceTradeParserParse:
    """测试 BinanceTradeParser 解析"""

    def setup_method(self):
        self.parser = BinanceTradeParser()

    def _create_event(self, kol_account_id: int, **kwargs) -> dict:
        defaults = {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "s": "BTCUSDT",
                "i": "12345",
                "S": "BUY",
                "q": "2.0",
                "p": "50000",
                "ap": "50000",
                "l": "1.0",
                "L": "50000",
                "X": "FILLED",
                "T": 1234567890000
            },
            "_user_id": f"kol_{kol_account_id}",
            "_receive_time": 1234567890.0
        }
        defaults["o"].update(kwargs)
        return defaults

    def test_parse_event_success(self):
        """测试解析成功"""
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1)

        result = self.parser.parse_event(event)

        assert result is not None
        assert isinstance(result, KolTrade)
        assert result.wallet == "kol_1"
        assert result.source == "binance"
        assert result.coin == "BTC"
        assert result.side == "B"
        assert result.size == 1.0
        assert result.price == 50000
        assert result.is_buyer is True
        assert result.binance_order_id == "12345"
        assert result.binance_account_id == 1

    def test_parse_event_sell(self):
        """测试解析卖出事件"""
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1, S="SELL")

        result = self.parser.parse_event(event)

        assert result is not None
        assert result.side == "A"
        assert result.is_buyer is False

    def test_parse_event_not_filled(self):
        """测试解析未成交订单 - 当前实现会解析所有订单"""
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1, X="NEW")

        result = self.parser.parse_event(event)

        # 当前实现不过滤，会解析所有订单
        assert result is not None
        assert result.coin == "BTC"

    def test_parse_event_partial_filled(self):
        """测试解析部分成交订单 - 当前实现会解析所有订单"""
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1, X="PARTIALLY_FILLED", l="0.5")

        # 当前实现会解析所有订单
        result = self.parser.parse_event(event)

        assert result is not None
        assert result.size == 0.5

    def test_parse_event_trade_status(self):
        """测试解析 TRADE 状态的订单（测试网推送的是 TRADE 而非 FILLED）"""
        self.parser.register_kol_account(1, "BTCUSDT")

        # 创建 TRADE 状态的订单（测试网推送格式）
        event = self._create_event(1, X="TRADE", l="0.337", L="69850")

        result = self.parser.parse_event(event)

        # TRADE 状态也应该被正确解析
        assert result is not None
        assert result.coin == "BTC"
        assert result.size == 0.337
        assert result.price == 69850

    def test_parse_event_different_symbols(self):
        """测试解析不同交易对"""
        test_cases = [
            (1, "BTCUSDT", "BTC"),
            (2, "ETHUSDT", "ETH"),
            (3, "SOLUSDT", "SOL"),
            (4, "PEPEUSDT", "PEPE"),
        ]

        for kol_id, symbol, expected_coin in test_cases:
            self.parser.register_kol_account(kol_id, symbol)
            event = self._create_event(kol_id, s=symbol)
            result = self.parser.parse_event(event)

            assert result is not None
            assert result.coin == expected_coin, f"Expected {expected_coin} for {symbol}"

    def test_parse_event_no_kol_account(self):
        """测试解析 - 未注册的 KOL"""
        event = self._create_event(1)
        # 不注册 KOL，尝试从事件中获取 symbol

        result = self.parser.parse_event(event)

        assert result is not None  # 应该能从事件中获取 symbol
        assert result.coin == "BTC"

    def test_parse_event_invalid_user_id(self):
        """测试解析 - 无效的用户 ID"""
        event = self._create_event(1)
        event["_user_id"] = "invalid"

        result = self.parser.parse_event(event)

        assert result is None

    def test_parse_event_missing_user_id(self):
        """测试解析 - 缺少用户 ID"""
        event = self._create_event(1)
        del event["_user_id"]

        result = self.parser.parse_event(event)

        assert result is None

    def test_parse_event_wrong_event_type(self):
        """测试解析 - 错误的事件类型"""
        event = self._create_event(1)
        event["e"] = "ACCOUNT_UPDATE"

        result = self.parser.parse_event(event)

        assert result is None
        assert self.parser.get_stats()["order_trade_updates"] == 0


class TestBinanceTradeParserCallbacks:
    """测试 BinanceTradeParser 回调"""

    def setup_method(self):
        self.parser = BinanceTradeParser()

    def _create_event(self, kol_account_id: int) -> dict:
        return {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "s": "BTCUSDT",
                "i": "12345",
                "S": "BUY",
                "q": "2.0",
                "p": "50000",
                "ap": "50000",
                "l": "1.0",
                "L": "50000",
                "X": "FILLED",
                "T": 1234567890000
            },
            "_user_id": f"kol_{kol_account_id}",
            "_receive_time": 1234567890.0
        }

    def test_add_trade_callback(self):
        """测试添加回调"""
        callback_called = []

        def callback(trade):
            callback_called.append(trade)

        self.parser.add_trade_callback(callback)

        assert len(self.parser._trade_callbacks) == 1

    def test_remove_trade_callback(self):
        """测试移除回调"""
        def callback(trade):
            pass

        self.parser.add_trade_callback(callback)
        self.parser.remove_trade_callback(callback)

        assert len(self.parser._trade_callbacks) == 0

    def test_trade_callback_duplicate(self):
        """测试回调不重复添加"""
        def callback(trade):
            pass

        self.parser.add_trade_callback(callback)
        self.parser.add_trade_callback(callback)

        assert len(self.parser._trade_callbacks) == 1

    @pytest.mark.asyncio
    async def test_handle_event_with_callback(self):
        """测试处理事件并触发回调"""
        callback_trades = []

        def callback(trade):
            callback_trades.append(trade)

        self.parser.add_trade_callback(callback)
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1)

        result = await self.parser.handle_event(event)

        assert result is not None
        assert len(callback_trades) == 1
        assert callback_trades[0] == result

    @pytest.mark.asyncio
    async def test_handle_event_callback_exception(self):
        """测试回调异常不影响处理"""
        def bad_callback(trade):
            raise ValueError("回调异常")

        self.parser.add_trade_callback(bad_callback)
        self.parser.register_kol_account(1, "BTCUSDT")
        event = self._create_event(1)

        # 不应该抛出异常
        result = await self.parser.handle_event(event)
        assert result is not None


class TestBinanceTradeParserStats:
    """测试 BinanceTradeParser 统计"""

    def setup_method(self):
        self.parser = BinanceTradeParser()


    def test_reset_stats(self):
        """测试重置统计"""
        # 添加一些统计
        self.parser._stats.total_events = 10
        self.parser._stats.filled_orders = 5

        self.parser.reset_stats()

        stats = self.parser.get_stats()
        assert stats["total_events"] == 0
        assert stats["filled_orders"] == 0


class TestBinanceTradeParserSingleton:
    """测试单例"""

    def test_get_binance_trade_parser(self):
        """测试获取单例"""
        parser1 = get_binance_trade_parser()
        parser2 = get_binance_trade_parser()

        assert parser1 is parser2


class TestBinanceAccountUpdate:
    """测试 BinanceAccountUpdate 数据类"""


    def test_empty_positions(self):
        """测试空持仓"""
        update = BinanceAccountUpdate(
            kol_account_id=1,
            balances={"USDT": 5000.0},
            positions={},
            update_time=1234567890000
        )

        assert update.positions == {}


class TestHandleAccountUpdate:
    """测试 ACCOUNT_UPDATE 事件处理"""

    def setup_method(self):
        self.parser = BinanceTradeParser()

    def _create_account_update_event(
        self,
        kol_account_id: int,
        balances: list = None,
        positions: list = None
    ) -> dict:
        """创建 ACCOUNT_UPDATE 事件"""
        if balances is None:
            balances = [{"a": "USDT", "wb": "100000.12345678"}]
        if positions is None:
            positions = [
                {"s": "BTCUSDT", "pa": "1.5", "ps": "LONG"},
                {"s": "ETHUSDT", "pa": "10.0", "ps": "SHORT"}
            ]

        return {
            "e": "ACCOUNT_UPDATE",
            "E": 1564745428935,
            "a": {
                "B": balances,
                "P": positions
            },
            "_user_id": f"kol_{kol_account_id}",
            "_receive_time": 1564745428.935
        }

    def test_handle_account_update_success(self):
        """测试处理账户更新事件"""
        event = self._create_account_update_event(1)

        result = self.parser._handle_account_update(event)

        assert result is not None
        assert isinstance(result, BinanceAccountUpdate)
        assert result.kol_account_id == 1
        assert "USDT" in result.balances
        assert result.balances["USDT"] == 100000.12345678
        assert "BTCUSDT" in result.positions
        assert result.positions["BTCUSDT"] == 1.5  # LONG
        assert "ETHUSDT" in result.positions
        assert result.positions["ETHUSDT"] == -10.0  # SHORT (负数)

    def test_handle_account_update_long_position(self):
        """测试处理多头持仓"""
        event = self._create_account_update_event(1, positions=[
            {"s": "BTCUSDT", "pa": "2.0", "ps": "LONG"}
        ])

        result = self.parser._handle_account_update(event)

        assert result is not None
        assert result.positions["BTCUSDT"] == 2.0

    def test_handle_account_update_short_position(self):
        """测试处理空头持仓"""
        event = self._create_account_update_event(1, positions=[
            {"s": "BTCUSDT", "pa": "1.0", "ps": "SHORT"}
        ])

        result = self.parser._handle_account_update(event)

        assert result is not None
        assert result.positions["BTCUSDT"] == -1.0

    def test_handle_account_update_both_position(self):
        """测试处理 BOTH 持仓（无方向，应该忽略）"""
        event = self._create_account_update_event(1, positions=[
            {"s": "BTCUSDT", "pa": "5.0", "ps": "BOTH"}  # 无持仓
        ])

        result = self.parser._handle_account_update(event)

        assert result is not None
        assert "BTCUSDT" not in result.positions  # BOTH 忽略

    def test_handle_account_update_multiple_balances(self):
        """测试处理多个币种余额"""
        event = self._create_account_update_event(1, balances=[
            {"a": "USDT", "wb": "50000.0"},
            {"a": "BUSD", "wb": "10000.0"}
        ])

        result = self.parser._handle_account_update(event)

        assert result is not None
        assert result.balances["USDT"] == 50000.0
        assert result.balances["BUSD"] == 10000.0

    def test_handle_account_update_invalid_user_id(self):
        """测试处理 - 无效的用户 ID"""
        event = self._create_account_update_event(1)
        event["_user_id"] = "invalid"

        result = self.parser._handle_account_update(event)

        assert result is None

    def test_handle_account_update_missing_user_id(self):
        """测试处理 - 缺少用户 ID"""
        event = self._create_account_update_event(1)
        del event["_user_id"]

        result = self.parser._handle_account_update(event)

        assert result is None

    def test_handle_account_update_missing_account_data(self):
        """测试处理 - 缺少账户数据"""
        event = self._create_account_update_event(1)
        del event["a"]

        result = self.parser._handle_account_update(event)

        assert result is None

    def test_account_update_increments_stats(self):
        """测试账户更新事件增加统计"""
        event = self._create_account_update_event(1)

        initial = self.parser.get_stats()["account_updates"]
        self.parser._handle_account_update(event)
        final = self.parser.get_stats()["account_updates"]

        assert final == initial + 1


class TestAccountCallbacks:
    """测试账户更新回调"""

    def setup_method(self):
        self.parser = BinanceTradeParser()

    def _create_account_update_event(self, kol_account_id: int) -> dict:
        return {
            "e": "ACCOUNT_UPDATE",
            "E": 1564745428935,
            "a": {
                "B": [{"a": "USDT", "wb": "100000.0"}],
                "P": [{"s": "BTCUSDT", "pa": "1.5", "ps": "LONG"}]
            },
            "_user_id": f"kol_{kol_account_id}",
            "_receive_time": 1564745428.935
        }

    def test_add_account_callback(self):
        """测试添加账户回调"""
        callback_called = []

        def callback(update):
            callback_called.append(update)

        self.parser.add_account_callback(callback)

        assert len(self.parser._account_callbacks) == 1

    def test_remove_account_callback(self):
        """测试移除账户回调"""
        def callback(update):
            pass

        self.parser.add_account_callback(callback)
        self.parser.remove_account_callback(callback)

        assert len(self.parser._account_callbacks) == 0

    def test_account_callback_duplicate(self):
        """测试账户回调不重复添加"""
        def callback(update):
            pass

        self.parser.add_account_callback(callback)
        self.parser.add_account_callback(callback)

        assert len(self.parser._account_callbacks) == 1

    @pytest.mark.asyncio
    async def test_handle_event_account_update_callback(self):
        """测试处理账户更新事件并触发回调"""
        callback_updates = []

        def callback(update):
            callback_updates.append(update)

        self.parser.add_account_callback(callback)
        event = self._create_account_update_event(1)

        result = await self.parser.handle_event(event)

        # ACCOUNT_UPDATE 不返回 KolTrade
        assert result is None
        assert len(callback_updates) == 1
        assert isinstance(callback_updates[0], BinanceAccountUpdate)
        assert callback_updates[0].positions["BTCUSDT"] == 1.5

    @pytest.mark.asyncio
    async def test_handle_event_account_callback_exception(self):
        """测试账户回调异常不影响处理"""
        def bad_callback(update):
            raise ValueError("回调异常")

        self.parser.add_account_callback(bad_callback)
        event = self._create_account_update_event(1)

        # 不应该抛出异常
        result = await self.parser.handle_event(event)
        assert result is None


class TestAccountUpdateStats:
    """测试账户更新统计"""

    def setup_method(self):
        self.parser = BinanceTradeParser()

    def _create_account_update_event(self, kol_account_id: int) -> dict:
        return {
            "e": "ACCOUNT_UPDATE",
            "E": 1564745428935,
            "a": {
                "B": [{"a": "USDT", "wb": "100000.0"}],
                "P": [{"s": "BTCUSDT", "pa": "1.5", "ps": "LONG"}]
            },
            "_user_id": f"kol_{kol_account_id}",
            "_receive_time": 1564745428.935
        }

    def test_get_stats_includes_account_updates(self):
        """测试统计包含账户更新"""
        stats = self.parser.get_stats()

        assert "account_updates" in stats
        assert "account_callbacks" in stats
        assert stats["account_updates"] == 0
        assert stats["account_callbacks"] == 0

    def test_account_updates_after_handle(self):
        """测试处理后账户更新统计增加"""
        event = self._create_account_update_event(1)

        self.parser._handle_account_update(event)

        stats = self.parser.get_stats()
        assert stats["account_updates"] == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
