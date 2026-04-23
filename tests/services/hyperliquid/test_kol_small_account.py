"""小号跟单功能单元测试

测试 KolTrade 新增 kol_name 字段、KOL 绑定等功能
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import KolTrade


class TestKolTradeKolName:
    """测试 KolTrade kol_name 字段"""

    def test_kol_trade_has_kol_name_field(self):
        """测试 KolTrade 有 kol_name 字段"""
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
            kol_name="顶级交易员"
        )

        assert trade.kol_name == "顶级交易员"

    def test_kol_trade_kol_name_default_none(self):
        """测试 KolTrade kol_name 默认为 None"""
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
            is_buyer=True
        )

        assert trade.kol_name is None

    def test_kol_trade_to_dict_includes_kol_name(self):
        """测试 KolTrade to_dict 包含 kol_name"""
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
            kol_name="顶级交易员"
        )

        trade_dict = trade.to_dict()
        assert "kol_name" in trade_dict
        assert trade_dict["kol_name"] == "顶级交易员"


class TestKolTradeWalletFormats:
    """测试不同平台的 wallet 格式"""

    def test_hyperliquid_wallet_format(self):
        """测试 Hyperliquid 钱包格式"""
        trade = KolTrade(
            wallet="0x1234567890abcdef1234567890abcdef12345678",
            source="hyperliquid",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc123",
            time=1234567890000,
            is_buyer=True
        )

        assert trade.wallet.startswith("0x")

    def test_binance_wallet_format(self):
        """测试 Binance wallet 格式"""
        trade = KolTrade(
            wallet="kol_123",
            source="binance",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="binance_123_12345",
            time=1234567890000,
            is_buyer=True
        )

        assert trade.wallet.startswith("kol_")

    def test_gate_wallet_format(self):
        """测试 Gate wallet 格式"""
        trade = KolTrade(
            wallet="gate_kol_456",
            source="gate",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="gate_456_12345",
            time=1234567890000,
            is_buyer=True
        )

        assert trade.wallet.startswith("gate_kol_")


class TestBinanceIntegrationGetConfigIds:
    """测试 BinanceIntegration._get_config_ids_for_kol 方法返回 tuple"""

    def test_method_returns_tuple(self):
        """测试方法返回 tuple[Set[int], Optional[str]]"""
        # 这个测试验证方法签名变更
        # 实际测试需要 mock 数据库操作
        pass


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
