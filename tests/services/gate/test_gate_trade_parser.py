"""Gate 交易解析器测试"""
import pytest
from decimal import Decimal

from app.services.gate.gate_trade_parser import (
    GateTradeParser,
    GateRawTrade,
    GateRawPosition,
    GateOrderType,
    GateSide,
    get_gate_trade_parser,
)


class TestGateOrderType:
    """测试订单类型枚举"""

    def test_order_types_exist(self):
        """测试订单类型定义"""
        assert GateOrderType.LIMIT.value == "limit"
        assert GateOrderType.MARKET.value == "market"
        assert GateOrderType.STOP.value == "stop"
        assert GateOrderType.STOP_MARKET.value == "stop_market"
        assert GateOrderType.TRAILING.value == "trailing"


class TestGateSide:
    """测试买卖方向枚举"""

    def test_sides_exist(self):
        """测试方向定义"""
        assert GateSide.BUY.value == "buy"
        assert GateSide.SELL.value == "sell"


class TestGateRawTrade:
    """测试原始交易数据"""

    def test_create_raw_trade(self):
        """测试创建原始交易"""
        trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="BTC_USDT",
            size=0.5,
            price=50000.0,
            side="buy",
            user_id="user123",
            order_id="order987"
        )

        assert trade.id == "12345"
        assert trade.contract == "BTC_USDT"
        assert trade.size == 0.5
        assert trade.price == 50000.0

    def test_raw_trade_defaults(self):
        """测试默认值"""
        trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="ETH_USDT",
            size=10.0,
            price=2000.0,
            side="sell",
            user_id="user123",
            order_id="order987"
        )

        assert trade.fee == 0.0
        assert trade.fee_currency == "USDT"
        assert trade.text == ""


class TestGateRawPosition:
    """测试原始持仓数据"""

    def test_create_raw_position(self):
        """测试创建原始持仓"""
        position = GateRawPosition(
            time=1700000000000,
            contract="BTC_USDT",
            size=1.5,
            entry_price=49000.0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=1500.0
        )

        assert position.contract == "BTC_USDT"
        assert position.size == 1.5
        assert position.entry_price == 49000.0


class TestGateTradeParser:
    """测试交易解析器"""

    def setup_method(self):
        """每个测试前创建新的解析器"""
        self.parser = GateTradeParser()

    def test_parse_coin_btc(self):
        """测试解析 BTC 合约"""
        coin = self.parser._parse_coin("BTC_USDT")
        assert coin == "BTC"

    def test_parse_coin_eth(self):
        """测试解析 ETH 合约"""
        coin = self.parser._parse_coin("ETH_USDT")
        assert coin == "ETH"

    def test_parse_coin_without_suffix(self):
        """测试解析无后缀合约"""
        coin = self.parser._parse_coin("BTC")
        assert coin == "BTC"

    def test_parse_coin_empty(self):
        """测试解析空合约"""
        coin = self.parser._parse_coin("")
        assert coin is None

    def test_normalize_symbol(self):
        """测试标准化合约名称"""
        symbol = self.parser.normalize_symbol("BTC_USDT")
        assert symbol == "BTCUSDT"

    def test_normalize_symbol_no_underscore(self):
        """测试标准化无下划线合约"""
        symbol = self.parser.normalize_symbol("BTCUSDT")
        assert symbol == "BTCUSDT"


class TestGateTradeParserToKolTrade:
    """测试转换为 KolTrade"""

    def setup_method(self):
        """每个测试前创建新的解析器"""
        self.parser = GateTradeParser()

    def test_parse_trade_to_kol_trade_buy(self):
        """测试解析买入交易"""
        raw_trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="BTC_USDT",
            size=0.5,
            price=50000.0,
            side="buy",
            user_id="user123",
            order_id="9876543210"
        )

        kol_trade = self.parser.parse_trade_to_kol_trade(raw_trade, kol_account_id=1)

        assert kol_trade is not None
        assert kol_trade.wallet == "gate_kol_1"
        assert kol_trade.source == "gate"
        assert kol_trade.coin == "BTC"
        assert kol_trade.side == "B"  # buy -> B
        assert kol_trade.size == 0.5
        assert kol_trade.price == 50000.0
        assert kol_trade.value == 25000.0
        assert kol_trade.is_buyer is True

    def test_parse_trade_to_kol_trade_sell(self):
        """测试解析卖出交易"""
        raw_trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="BTC_USDT",
            size=0.5,
            price=50000.0,
            side="sell",
            user_id="user123",
            order_id="9876543220"
        )

        kol_trade = self.parser.parse_trade_to_kol_trade(raw_trade, kol_account_id=1)

        assert kol_trade is not None
        assert kol_trade.side == "A"  # sell -> A
        assert kol_trade.is_buyer is False

    def test_parse_trade_to_kol_trade_different_contract(self):
        """测试解析不同合约"""
        raw_trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="ETH_USDT",
            size=10.0,
            price=2000.0,
            side="buy",
            user_id="user123",
            order_id="9876543230"
        )

        kol_trade = self.parser.parse_trade_to_kol_trade(raw_trade, kol_account_id=2)

        assert kol_trade.coin == "ETH"
        assert kol_trade.value == 20000.0
        assert kol_trade.wallet == "gate_kol_2"

    def test_parse_trade_to_kol_trade_empty_contract(self):
        """测试解析空合约"""
        raw_trade = GateRawTrade(
            id="12345",
            time=1700000000000,
            contract="",
            size=0.5,
            price=50000.0,
            side="buy",
            user_id="user123",
            order_id="9876543240"
        )

        kol_trade = self.parser.parse_trade_to_kol_trade(raw_trade, kol_account_id=1)
        assert kol_trade is None


class TestGateTradeParserToPositionSnapshot:
    """测试转换为持仓快照"""

    def setup_method(self):
        """每个测试前创建新的解析器"""
        self.parser = GateTradeParser()

    def test_parse_position_long(self):
        """测试解析多头持仓"""
        raw_position = GateRawPosition(
            time=1700000000000,
            contract="BTC_USDT",
            size=1.5,
            entry_price=49000.0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=1500.0
        )

        snapshot = self.parser.parse_position_to_snapshot(raw_position, kol_id=1)

        assert snapshot["symbol"] == "BTC"
        assert snapshot["side"] == "long"
        assert snapshot["size"] == 1.5
        assert snapshot["entry_price"] == Decimal("49000")
        assert snapshot["mark_price"] == Decimal("50000")

    def test_parse_position_short(self):
        """测试解析空头持仓"""
        raw_position = GateRawPosition(
            time=1700000000000,
            contract="BTC_USDT",
            size=-1.5,
            entry_price=51000.0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=-1500.0
        )

        snapshot = self.parser.parse_position_to_snapshot(raw_position, kol_id=1)

        assert snapshot["side"] == "short"
        assert snapshot["size"] == 1.5

    def test_parse_position_flat(self):
        """测试解析无持仓"""
        raw_position = GateRawPosition(
            time=1700000000000,
            contract="BTC_USDT",
            size=0,
            entry_price=0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=0
        )

        snapshot = self.parser.parse_position_to_snapshot(raw_position, kol_id=1)

        assert snapshot["side"] == "flat"


class TestGateTradeParserSingleton:
    """测试单例模式"""


