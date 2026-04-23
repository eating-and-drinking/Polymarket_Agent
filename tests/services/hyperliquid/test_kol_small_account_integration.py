"""小号跟单功能集成测试

测试完整的跟单流程：
1. 小号绑定到 KOL
2. 小号产生交易
3. 系统查找 KOL 名称
4. 查找跟单配置
5. 执行跟单
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, PropertyMock
from datetime import datetime

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import KolTrade, FollowConfig, CopyMode
from app.services.hyperliquid.copy_trade.binance_integration import BinanceIntegration
from app.services.gate.gate_integration import GateIntegration


class TestSmallAccountBindingFlow:
    """测试小号绑定流程"""

    def test_kol_trade_with_kol_name(self):
        """测试交易包含 KOL 名称"""
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="test_hash",
            time=1700000000000,
            is_buyer=True,
            kol_name="顶级交易员"
        )

        assert trade.kol_name == "顶级交易员"
        assert trade.wallet == "kol_1"

    def test_kol_trade_to_dict_includes_all_fields(self):
        """测试 to_dict 包含所有字段"""
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="test_hash",
            time=1700000000000,
            is_buyer=True,
            kol_name="顶级交易员"
        )

        result = trade.to_dict()
        assert "kol_name" in result
        assert "wallet" in result
        assert "source" in result
        assert result["kol_name"] == "顶级交易员"


class TestFollowConfigWithNewFields:
    """测试 FollowConfig 使用新字段"""

    def test_binance_follow_config(self):
        """测试币安跟单配置"""
        config = FollowConfig(
            config_id=1,
            user_id=1,
            kol_wallet="kol_1",
            source_platform="binance",
            kol_account_id=1,
            kol_id="portfolio_123",
            symbol="BTCUSDT",
            copy_mode=CopyMode.RATIO,
            copy_ratio=0.5
        )

        assert config.source_platform == "binance"
        assert config.kol_account_id == 1
        assert config.kol_id == "portfolio_123"
        assert config.symbol == "BTCUSDT"

    def test_gate_follow_config(self):
        """测试 Gate 跟单配置"""
        config = FollowConfig(
            config_id=2,
            user_id=1,
            kol_wallet="gate_kol_1",
            source_platform="gate",
            kol_account_id=1,
            kol_id="leader_456",
            symbol="ETH_USDT",
            copy_mode=CopyMode.FIXED,
            fixed_amount=100.0
        )

        assert config.source_platform == "gate"
        assert config.kol_account_id == 1
        assert config.kol_id == "leader_456"

    def test_hyperliquid_follow_config(self):
        """测试 Hyperliquid 跟单配置"""
        config = FollowConfig(
            config_id=3,
            user_id=1,
            kol_wallet="0x1234567890abcdef",
            source_platform="hyperliquid",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0
        )

        assert config.source_platform == "hyperliquid"
        assert config.kol_account_id == 0  # 默认值是 0
        assert config.kol_id == ""  # 默认值是空字符串


class TestBinanceIntegrationWithMock:
    """测试 BinanceIntegration 完整流程（Mock 外部服务）"""

    def setup_method(self):
        self.integration = BinanceIntegration()

    @pytest.mark.asyncio
    async def test_trade_with_bound_kol(self):
        """测试小号绑定 KOL 后的交易流程"""
        # 创建交易
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="test_hash",
            time=1700000000000,
            is_buyer=True
        )

        # Mock 数据库响应 - 返回绑定到 KOL 的配置
        mock_config = MagicMock()
        mock_config.id = 1
        mock_config.kol_account_id = 1

        # Mock _get_config_ids_for_kol 返回 KOL 名称
        self.integration._get_config_ids_for_kol = AsyncMock(
            return_value=({1}, "顶级交易员")
        )

        # Mock SignalRouter
        self.integration._signal_router = MagicMock()
        self.integration._signal_router.process_trade = AsyncMock(
            return_value={"success": True}
        )

        # 执行回调
        await self.integration._on_trade_parsed(trade)

        # 验证 kol_name 被设置
        assert trade.kol_name == "顶级交易员"

        # 验证 SignalRouter 被调用
        self.integration._signal_router.process_trade.assert_called_once()

    @pytest.mark.asyncio
    async def test_trade_without_bound_kol(self):
        """测试未绑定 KOL 的交易"""
        trade = KolTrade(
            wallet="kol_2",
            source="binance",
            coin="ETH",
            side="S",
            size=1.0,
            price=3000.0,
            value=3000.0,
            tid=12346,
            hash="test_hash2",
            time=1700000001000,
            is_buyer=False
        )

        # Mock 返回空配置和无 KOL 名称
        self.integration._get_config_ids_for_kol = AsyncMock(
            return_value=(set(), None)
        )

        # 执行回调
        await self.integration._on_trade_parsed(trade)

        # 验证 kol_name 为 None
        assert trade.kol_name is None


class TestGateIntegrationWithMock:
    """测试 GateIntegration 完整流程（Mock 外部服务）"""

    def setup_method(self):
        self.integration = GateIntegration()

    @pytest.mark.asyncio
    async def test_gate_trade_with_bound_kol(self):
        """测试 Gate 小号绑定 KOL 后的交易"""
        # Mock kol_tracker
        self.integration.kol_tracker = MagicMock()
        self.integration.kol_tracker.process_trade = AsyncMock()

        # Mock SignalRouter
        self.integration._signal_router = MagicMock()
        self.integration._signal_router.process_trade = AsyncMock(
            return_value={"success": True}
        )

        # Mock _get_config_ids_for_kol 返回绑定信息
        self.integration._get_config_ids_for_kol = AsyncMock(
            return_value=({1}, "Gate顶级交易员")
        )

        # 创建 mock 事件
        from app.services.gate.monitor_service import GateTradeEvent
        event = GateTradeEvent(
            id="12345",
            size=0.5,
            create_time_ms=1700000000000,
            price=50000.0,
            contract="BTC_USDT",
            is_internal=False,
            user_id="user123"
        )

        # Mock _find_kol_by_user
        self.integration._find_kol_by_user = MagicMock(return_value=1)

        # Mock parser
        mock_trade = KolTrade(
            wallet="gate_kol_1",
            source="gate",
            coin="BTC",
            side="B",
            size=0.5,
            price=50000.0,
            value=25000.0,
            tid=12345,
            hash="gate_test",
            time=1700000000000,
            is_buyer=True
        )

        self.integration.parser = MagicMock()
        self.integration.parser.parse_trade_to_kol_trade = MagicMock(
            return_value=mock_trade
        )

        # 执行
        await self.integration._on_trade_event(event)

        # 验证 kol_name 被设置
        assert mock_trade.kol_name == "Gate顶级交易员"


class TestKolNamePropagation:
    """测试 kol_name 在整个流程中的传播"""

    def test_kol_name_in_trade_execution(self):
        """测试交易执行时 kol_name 的传播"""
        # 模拟从 WebSocket 接收的交易
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="test_hash",
            time=1700000000000,
            is_buyer=True
        )

        # 模拟从数据库获取 KOL 名称
        kol_name = "顶级交易员"

        # 设置 kol_name
        trade.kol_name = kol_name

        # 验证 to_dict 包含 kol_name
        result = trade.to_dict()
        assert result["kol_name"] == "顶级交易员"

    def test_multiple_trades_same_kol(self):
        """测试同一 KOL 的多笔交易"""
        kol_name = "顶级交易员"

        trades = []
        for i in range(3):
            trade = KolTrade(
                wallet=f"kol_{i+1}",
                source="binance",
                coin="BTC",
                side="B",
                size=0.1 * (i + 1),
                price=50000.0,
                value=5000.0 * (i + 1),
                tid=12345 + i,
                hash=f"test_hash_{i}",
                time=1700000000000 + i * 1000,
                is_buyer=True,
                kol_name=kol_name
            )
            trades.append(trade)

        # 验证所有交易都有相同的 kol_name
        for trade in trades:
            assert trade.kol_name == kol_name


class TestConfigLookupWithNewFields:
    """测试使用新字段查找配置"""

    def test_find_config_by_kol_account_id(self):
        """测试通过 kol_account_id 查找配置"""
        # 模拟配置列表
        configs = [
            {
                "id": 1,
                "user_id": 1,
                "kol_account_id": 1,
                "kol_id": "portfolio_123",
                "source_platform": "binance",
                "symbol": "BTCUSDT"
            },
            {
                "id": 2,
                "user_id": 2,
                "kol_account_id": 1,
                "kol_id": "portfolio_123",
                "source_platform": "binance",
                "symbol": "ETHUSDT"
            },
            {
                "id": 3,
                "user_id": 3,
                "kol_account_id": 2,
                "kol_id": "portfolio_456",
                "source_platform": "binance",
                "symbol": "BTCUSDT"
            }
        ]

        # 查找 kol_account_id = 1 的配置
        matching_configs = [c for c in configs if c["kol_account_id"] == 1]
        assert len(matching_configs) == 2

        # 查找 kol_id = "portfolio_123" 的配置
        matching_configs = [c for c in configs if c["kol_id"] == "portfolio_123"]
        assert len(matching_configs) == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
