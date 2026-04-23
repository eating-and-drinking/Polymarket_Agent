"""FollowConfig 币安支持测试"""

import sys
import pytest

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    FollowConfig, CopyMode, MarginMode, TradeSource
)


class TestFollowConfigBinanceFields:
    """测试 FollowConfig 币安字段"""

    def test_follow_config_has_source_platform(self):
        """测试 FollowConfig 有 source_platform 字段"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123",
            source_platform="hyperliquid"
        )

        assert config.source_platform == "hyperliquid"

    def test_follow_config_has_symbol(self):
        """测试 FollowConfig 有 symbol 字段"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123",
            source_platform="binance",
            symbol="BTCUSDT"
        )

        assert config.symbol == "BTCUSDT"

    def test_follow_config_default_source_platform(self):
        """测试 source_platform 默认值"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123"
        )

        assert config.source_platform == "hyperliquid"

    def test_follow_config_default_symbol(self):
        """测试 symbol 默认值"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123"
        )

        assert config.symbol == ""

    def test_follow_config_hyperliquid_source(self):
        """测试 HL 跟单配置"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x1234567890abcdef",
            source_platform="hyperliquid"
        )

        assert config.source_platform == "hyperliquid"
        assert config.kol_identifier == "0x1234567890abcdef"

    def test_follow_config_binance_source(self):
        """测试币安跟单配置"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="kol_1",
            source_platform="binance",
            symbol="BTCUSDT"
        )

        assert config.source_platform == "binance"
        assert config.symbol == "BTCUSDT"
        # kol_identifier 返回标准化格式: kol_1 -> binance:1
        assert config.kol_identifier == "binance:1"

    def test_follow_config_to_dict_includes_binance_fields(self):
        """测试 to_dict 包含币安字段"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="kol_1",
            source_platform="binance",
            symbol="BTCUSDT"
        )

        result = config.to_dict()

        assert "source_platform" in result
        assert result["source_platform"] == "binance"
        assert "symbol" in result
        assert result["symbol"] == "BTCUSDT"

    def test_follow_config_coin_filter_works(self):
        """测试币种过滤仍然有效"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123",
            source_platform="hyperliquid",
            coin_whitelist=["BTC", "ETH"]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("ETH") is True
        assert config.is_coin_allowed("PEPE") is False

    def test_follow_config_coin_blacklist(self):
        """测试币种黑名单"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="0x123",
            source_platform="hyperliquid",
            coin_blacklist=["PEPE", "SHIB"]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("PEPE") is False


class TestFollowConfigBinanceComplete:
    """完整币安跟单配置测试"""

    def test_complete_binance_config(self):
        """测试完整的币安跟单配置"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="kol_1",
            source_platform="binance",
            symbol="BTCUSDT",
            copy_mode=CopyMode.RATIO,
            copy_ratio=0.5,
            max_position=5000.0,
            min_position=10.0,
            margin_mode=MarginMode.FOLLOW,
            copy_long=True,
            copy_short=True,
            coin_whitelist=["BTC", "ETH"]
        )

        assert config.source_platform == "binance"
        assert config.symbol == "BTCUSDT"
        assert config.copy_ratio == 0.5
        assert config.copy_mode == CopyMode.RATIO
        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("SOL") is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
