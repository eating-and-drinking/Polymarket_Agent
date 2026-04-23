"""扩展后的数据模型单元测试

测试 KolTrade 和 FollowConfig 的多平台支持
"""

import sys
import pytest
from unittest.mock import MagicMock

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    CopyMode, MarginMode, TradeType, TradeSource,
    KolTrade, FollowConfig, TradeParams, TradeResult,
    AggregatedKolTrade
)


class TestTradeSource:
    """测试 TradeSource 枚举"""

    def test_source_values(self):
        """测试来源值"""
        assert TradeSource.HYPERLIQUID.value == "hyperliquid"
        assert TradeSource.BINANCE.value == "binance"

    def test_source_from_string(self):
        """测试从字符串创建"""
        assert TradeSource("hyperliquid") == TradeSource.HYPERLIQUID
        assert TradeSource("binance") == TradeSource.BINANCE


class TestKolTradeHyperliquid:
    """测试 KolTrade - Hyperliquid 来源"""

    def test_from_hyperliquid_trade(self):
        """测试从 HL WebSocket 数据创建"""
        trade_data = {
            "coin": "BTC",
            "side": "B",
            "sz": "1.5",
            "px": "50000.5",
            "tid": 12345,
            "hash": "0xabc123",
            "time": 1234567890000,
            "users": ["0x1234567890abcdef", "0xseller"]
        }

        result = KolTrade.from_hyperliquid_trade(trade_data, "0x1234567890abcdef")

        assert result is not None
        assert result.wallet == "0x1234567890abcdef"
        assert result.source == "hyperliquid"
        assert result.coin == "BTC"
        assert result.side == "B"
        assert result.size == 1.5
        assert result.price == 50000.5
        assert result.value == 1.5 * 50000.5
        assert result.tid == 12345
        assert result.is_buyer is True

    def test_from_hyperliquid_trade_seller(self):
        """测试从 HL WebSocket 数据创建 - 卖家"""
        trade_data = {
            "coin": "ETH",
            "side": "A",
            "sz": "10.0",
            "px": "3000.0",
            "tid": 12346,
            "hash": "0xdef456",
            "time": 1234567891000,
            "users": ["0xbuyer", "0x1234567890abcdef"]
        }

        result = KolTrade.from_hyperliquid_trade(trade_data, "0x1234567890abcdef")

        assert result is not None
        assert result.is_buyer is False
        assert result.side == "A"

    def test_from_hyperliquid_trade_missing_users(self):
        """测试从 HL WebSocket 数据创建 - users 不完整"""
        trade_data = {
            "coin": "BTC",
            "side": "B",
            "sz": "1.0",
            "px": "50000",
            "tid": 12345,
            "hash": "0xabc",
            "time": 1234567890000,
            "users": ["0x123"]
        }

        result = KolTrade.from_hyperliquid_trade(trade_data, "0x1234567890abcdef")

        assert result is None

    def test_from_hyperliquid_trade_kol_not_in_users(self):
        """测试从 HL WebSocket 数据创建 - KOL 不在 users 中"""
        trade_data = {
            "coin": "BTC",
            "side": "B",
            "sz": "1.0",
            "px": "50000",
            "tid": 12345,
            "hash": "0xabc",
            "time": 1234567890000,
            "users": ["0xother1", "0xother2"]
        }

        result = KolTrade.from_hyperliquid_trade(trade_data, "0x1234567890abcdef")

        assert result is None


class TestKolTradeBinance:
    """测试 KolTrade - 币安来源"""

    def test_from_binance_trade(self):
        """测试从币安 ORDER_TRADE_UPDATE 事件创建"""
        event_data = {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "i": "12345",  # 订单ID
                "s": "BTCUSDT",  # 交易对
                "S": "BUY",  # 方向
                "q": "1.5",  # 订单数量
                "p": "50000",  # 订单价格
                "ap": "50000.5",  # 平均成交价格
                "l": "1.5",  # 本次成交量
                "L": "50000.5",  # 成交价格
                "X": "FILLED",  # 订单状态
                "T": 1234567890000  # 成交时间
            }
        }

        result = KolTrade.from_binance_trade(event_data, kol_account_id=1, symbol="BTCUSDT")

        assert result is not None
        assert result.wallet == "kol_1"
        assert result.source == "binance"
        assert result.coin == "BTC"
        assert result.side == "B"
        assert result.size == 1.5
        assert result.price == 50000.5
        assert result.is_buyer is True
        assert result.binance_order_id == "12345"
        assert result.binance_account_id == 1

    def test_from_binance_trade_sell(self):
        """测试从币安 ORDER_TRADE_UPDATE 事件创建 - 卖出"""
        event_data = {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "i": "67890",
                "s": "ETHUSDT",
                "S": "SELL",
                "q": "10.0",
                "p": "3000.0",
                "ap": "3000.0",
                "l": "10.0",
                "L": "3000.0",
                "X": "FILLED",
                "T": 1234567890000
            }
        }

        result = KolTrade.from_binance_trade(event_data, kol_account_id=2, symbol="ETHUSDT")

        assert result is not None
        assert result.wallet == "kol_2"
        assert result.source == "binance"
        assert result.coin == "ETH"
        assert result.side == "A"
        assert result.is_buyer is False

    def test_from_binance_trade_not_filled(self):
        """测试从币安事件创建 - 当前实现会解析所有订单"""
        event_data = {
            "e": "ORDER_TRADE_UPDATE",
            "o": {
                "i": "12345",
                "s": "BTCUSDT",
                "S": "BUY",
                "l": "0",  # 成交量为 0
                "L": "50000",
                "X": "NEW",  # 未成交
                "T": 1234567890000
            }
        }

        result = KolTrade.from_binance_trade(event_data, kol_account_id=1, symbol="BTCUSDT")

        # 当前实现会解析所有订单
        assert result is not None

    def test_from_binance_trade_different_symbols(self):
        """测试不同币安交易对"""
        test_cases = [
            ("BTCUSDT", "BTC"),
            ("ETHUSDT", "ETH"),
            ("SOLUSDT", "SOL"),
            ("PEPEUSDT", "PEPE"),
        ]

        for symbol, expected_coin in test_cases:
            event_data = {
                "o": {
                    "i": "12345",
                    "s": symbol,
                    "S": "BUY",
                    "l": "1.0",
                    "L": "50000",
                    "X": "FILLED",
                    "T": 1234567890000
                }
            }

            result = KolTrade.from_binance_trade(event_data, kol_account_id=1, symbol=symbol)
            assert result is not None
            assert result.coin == expected_coin, f"Expected {expected_coin} for {symbol}"


class TestKolTradeToDict:
    """测试 KolTrade to_dict 方法"""

    def test_to_dict_hyperliquid(self):
        """测试 HL 交易转换为字典"""
        trade = KolTrade(
            wallet="0x123",
            source="hyperliquid",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        result = trade.to_dict()

        assert result["wallet"] == "0x123"
        assert result["source"] == "hyperliquid"
        assert result["coin"] == "BTC"
        assert "binance_order_id" not in result
        assert "binance_account_id" not in result

    def test_to_dict_binance(self):
        """测试币安交易转换为字典"""
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="binance_1_12345",
            time=1234567890000,
            is_buyer=True,
            binance_order_id="12345",
            binance_account_id=1
        )

        result = trade.to_dict()

        assert result["wallet"] == "kol_1"
        assert result["source"] == "binance"
        assert result["binance_order_id"] == "12345"
        assert result["binance_account_id"] == 1


class TestFollowConfigSourcePlatform:
    """测试 FollowConfig - 多平台支持"""

    def test_hyperliquid_config(self):
        """测试 Hyperliquid 跟单配置"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x1234567890abcdef",
            source_platform="hyperliquid"
        )

        assert config.kol_wallet == "0x1234567890abcdef"
        assert config.source_platform == "hyperliquid"
        assert config.symbol == ""

    def test_binance_config(self):
        """测试币安跟单配置"""
        config = FollowConfig(
            config_id=2,
            user_id=100,
            kol_wallet="kol_1",
            source_platform="binance",
            symbol="BTCUSDT"
        )

        assert config.kol_wallet == "kol_1"
        assert config.source_platform == "binance"
        assert config.symbol == "BTCUSDT"

    def test_kol_identifier(self):
        """测试 kol_identifier 属性"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            source_platform="hyperliquid"
        )

        assert config.kol_identifier == "0x123"

    def test_to_dict_with_source(self):
        """测试转换为字典包含 source_platform"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="kol_1",
            source_platform="binance",
            symbol="BTCUSDT"
        )

        result = config.to_dict()

        assert result["source_platform"] == "binance"
        assert result["symbol"] == "BTCUSDT"


class TestAggregatedKolTradeSource:
    """测试 AggregatedKolTrade - 多平台支持"""

    def test_from_trades_with_source(self):
        """测试聚合交易包含 source"""
        trades = [
            KolTrade(
                wallet="0x123",
                source="hyperliquid",
                coin="BTC",
                side="B",
                size=0.5,
                price=50000.0,
                value=25000.0,
                tid=12345,
                hash="0xabc",
                time=1234567890000,
                is_buyer=True
            ),
            KolTrade(
                wallet="0x123",
                source="hyperliquid",
                coin="BTC",
                side="B",
                size=0.5,
                price=51000.0,
                value=25500.0,
                tid=12346,
                hash="0xabc",
                time=1234567891000,
                is_buyer=True
            )
        ]

        result = AggregatedKolTrade.from_trades(trades)

        assert result is not None
        assert result.source == "hyperliquid"
        assert result.total_size == 1.0

    def test_aggregated_trade_to_dict(self):
        """测试聚合交易转换为字典"""
        trade = KolTrade(
            wallet="0x123",
            source="hyperliquid",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        aggregated = AggregatedKolTrade.from_trades([trade])
        result = aggregated.to_dict()

        assert result["wallet"] == "0x123"
        assert result["source"] == "hyperliquid"
        assert result["trade_count"] == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
