"""HLCopyConfig 数据模型单元测试

注意：只测试不依赖数据库连接的 dataclass 模型
SQLAlchemy ORM 模型（HLCopyConfig, HLCopyPosition 等）需要数据库连接，
不适合单元测试
"""

import sys
import pytest

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    CopyMode, MarginMode, TradeType,
    KolTrade, FollowConfig, TradeParams, TradeResult,
    AggregatedKolTrade
)



class TestFollowConfig:
    """测试 FollowConfig 数据类"""



    def test_coin_allowed_with_whitelist(self):
        """测试白名单过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            coin_whitelist=["BTC", "ETH"]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("ETH") is True
        assert config.is_coin_allowed("PEPE") is False
        assert config.is_coin_allowed("btc") is True  # 大小写不敏感

    def test_coin_allowed_with_blacklist(self):
        """测试黑名单过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            coin_blacklist=["PEPE", "SHIB"]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("PEPE") is False
        assert config.is_coin_allowed("shib") is False  # 大小写不敏感

    def test_coin_allowed_no_filter(self):
        """测试无过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123"
        )

        assert config.is_coin_allowed("ANY") is True
        assert config.is_coin_allowed("PEPE") is True
        assert config.is_coin_allowed("DOGE") is True

    def test_to_dict(self):
        """测试转换为字典"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.5
        )

        result = config.to_dict()

        assert result["config_id"] == 1
        assert result["copy_mode"] == "ratio"
        assert result["copy_ratio"] == 1.5
        assert result["kol_wallet"] == "0x123"


class TestTradeParams:
    """测试 TradeParams 数据类"""


    def test_trade_params_with_minimal_fields(self):
        """测试 TradeParams 最小字段"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        assert params.kol_trade is None

    def test_trade_params_to_dict(self):
        """测试转换为字典"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.02,
            leverage=20,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.ADD
        )

        result = params.to_dict()

        assert result["config_id"] == 1
        assert result["symbol"] == "BTCUSDT"
        assert result["trade_type"] == "add"


class TestTradeResult:
    """测试 TradeResult 数据类"""




class TestAggregatedKolTrade:
    """测试 AggregatedKolTrade 数据类"""

    def test_from_trades_single(self):
        """测试单笔交易聚合"""
        trades = [
            KolTrade(
                wallet="0x123",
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
        ]

        result = AggregatedKolTrade.from_trades(trades)

        assert result is not None
        assert result.wallet == "0x123"
        assert result.coin == "BTC"
        assert result.total_size == 1.0
        assert result.avg_price == 50000.0
        assert result.trade_count == 1

    def test_from_trades_multiple(self):
        """测试多笔交易聚合"""
        trades = [
            KolTrade(
                wallet="0x123",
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
                coin="BTC",
                side="B",
                size=0.5,
                price=51000.0,
                value=25500.0,
                tid=12346,
                hash="0xabc",  # 相同 hash
                time=1234567891000,
                is_buyer=True
            )
        ]

        result = AggregatedKolTrade.from_trades(trades)

        assert result is not None
        assert result.total_size == 1.0
        assert result.total_value == 50500.0
        assert result.avg_price == 50500.0  # 50500 / 1.0
        assert result.trade_count == 2

    def test_from_trades_empty(self):
        """测试空列表"""
        result = AggregatedKolTrade.from_trades([])
        assert result is None


class TestCopyMode:
    """测试 CopyMode 枚举"""

    def test_copy_mode_values(self):
        """测试 CopyMode 值"""
        assert CopyMode.FIXED.value == "fixed"
        assert CopyMode.RATIO.value == "ratio"
        assert CopyMode.FIXED_RATIO.value == "fixed_ratio"

    def test_copy_mode_from_string(self):
        """测试从字符串创建"""
        assert CopyMode("fixed") == CopyMode.FIXED
        assert CopyMode("ratio") == CopyMode.RATIO
        assert CopyMode("fixed_ratio") == CopyMode.FIXED_RATIO


class TestMarginMode:
    """测试 MarginMode 枚举"""

    def test_margin_mode_values(self):
        """测试 MarginMode 值"""
        assert MarginMode.FOLLOW.value == "follow"
        assert MarginMode.CUSTOM.value == "custom"

    def test_margin_mode_from_string(self):
        """测试从字符串创建"""
        assert MarginMode("follow") == MarginMode.FOLLOW
        assert MarginMode("custom") == MarginMode.CUSTOM


class TestTradeType:
    """测试 TradeType 枚举"""




if __name__ == "__main__":
    pytest.main([__file__, "-v"])
