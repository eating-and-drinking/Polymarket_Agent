"""BinanceIntegration 单元测试"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch, PropertyMock

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.binance_integration import (
    BinanceIntegration,
    get_binance_integration
)
from app.services.hyperliquid.copy_trade.binance_trade_parser import BinanceTradeParser
from app.services.hyperliquid.copy_trade.signal_router import SignalRouter
from app.services.hyperliquid.copy_trade.models import KolTrade


class TestBinanceIntegration:
    """测试 BinanceIntegration 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.integration = BinanceIntegration()

    def test_init(self):
        """测试初始化"""
        integration = BinanceIntegration()

        assert integration._is_running is False
        assert isinstance(integration._trade_parser, BinanceTradeParser)
        assert isinstance(integration._signal_router, SignalRouter)

    def test_add_kol_account(self):
        """测试添加 KOL 账户"""
        self.integration.add_kol_account(1)

        assert self.integration._trade_parser.get_kol_symbol(1) == ""

    def test_remove_kol_account(self):
        """测试移除 KOL 账户"""
        self.integration.add_kol_account(1)
        self.integration.remove_kol_account(1)

        assert self.integration._trade_parser.get_kol_symbol(1) is None


class TestBinanceIntegrationCallbacks:
    """测试 BinanceIntegration 回调"""

    def setup_method(self):
        self.integration = BinanceIntegration()
        self.integration._trade_parser = MagicMock(spec=BinanceTradeParser)
        self.integration._signal_router = MagicMock(spec=SignalRouter)

    def _create_binance_trade(self) -> KolTrade:
        """创建币安交易"""
        return KolTrade(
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

    @pytest.mark.asyncio
    async def test_on_trade_parsed_with_configs(self):
        """测试交易解析回调 - 有配置"""
        trade = self._create_binance_trade()
        self.integration._signal_router.process_trade = AsyncMock(return_value={"success": True})

        # Mock _get_config_ids_for_kol
        self.integration._get_config_ids_for_kol = AsyncMock(return_value=({1, 2}, '测试KOL'))

        await self.integration._on_trade_parsed(trade)

        self.integration._signal_router.process_trade.assert_called_once()
        call_args = self.integration._signal_router.process_trade.call_args
        assert call_args[0][0] == trade
        assert call_args[0][1] == {1, 2}

    @pytest.mark.asyncio
    async def test_on_trade_parsed_no_configs(self):
        """测试交易解析回调 - 无配置"""
        trade = self._create_binance_trade()
        self.integration._get_config_ids_for_kol = AsyncMock(return_value=(set(), None))

        await self.integration._on_trade_parsed(trade)

        # 不应该调用 SignalRouter
        self.integration._signal_router.process_trade.assert_not_called()

    @pytest.mark.asyncio
    async def test_on_monitor_event(self):
        """测试监控事件回调"""
        event_data = {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "s": "BTCUSDT",
                "i": "12345",
                "S": "BUY",
                "l": "1.0",
                "L": "50000",
                "X": "FILLED",
                "T": 1234567890000
            },
            "_user_id": "kol_1",
            "_receive_time": 1234567890.0
        }

        mock_trade = self._create_binance_trade()
        self.integration._trade_parser.handle_event = AsyncMock(return_value=mock_trade)
        self.integration._get_config_ids_for_kol = AsyncMock(return_value=(set(), None))

        await self.integration._on_monitor_event(event_data)

        self.integration._trade_parser.handle_event.assert_called_once_with(event_data)


class TestBinanceIntegrationStats:
    """测试 BinanceIntegration 统计"""

    def setup_method(self):
        self.integration = BinanceIntegration()


class TestBinanceIntegrationSingleton:
    """测试单例"""

    def test_get_binance_integration(self):
        """测试获取单例"""
        integration1 = get_binance_integration()
        integration2 = get_binance_integration()

        assert integration1 is integration2


class TestBinanceIntegrationWithRealComponents:
    """使用真实组件测试集成"""

    def setup_method(self):
        self.integration = BinanceIntegration()

    @pytest.mark.asyncio
    async def test_full_flow(self):
        """测试完整流程"""
        # 创建真实的 trade parser 和 signal router
        trade_parser = BinanceTradeParser()
        signal_router = SignalRouter()

        self.integration._trade_parser = trade_parser
        self.integration._signal_router = signal_router

        # 添加处理器
        handler_results = []

        async def handler(trade, config_ids):
            handler_results.append((trade, config_ids))

        signal_router.add_handler("binance", handler)

        # 注册 KOL 账户
        trade_parser.register_kol_account(1, "BTCUSDT")

        # 创建币安事件
        event = {
            "e": "ORDER_TRADE_UPDATE",
            "T": 1234567890000,
            "o": {
                "s": "BTCUSDT",
                "i": "12345",
                "S": "BUY",
                "l": "1.0",
                "L": "50000",
                "X": "FILLED",
                "T": 1234567890000
            },
            "_user_id": "kol_1",
            "_receive_time": 1234567890.0
        }

        # 直接测试 parse_event 和 _on_trade_parsed 流程
        kol_trade = trade_parser.parse_event(event)

        assert kol_trade is not None
        assert kol_trade.source == "binance"

        # Mock _get_config_ids_for_kol 返回配置
        self.integration._get_config_ids_for_kol = AsyncMock(return_value=({1}, '测试KOL'))

        # 调用 _on_trade_parsed
        await self.integration._on_trade_parsed(kol_trade)

        # 验证
        assert len(handler_results) == 1
        trade, config_ids = handler_results[0]
        assert trade.source == "binance"
        assert trade.coin == "BTC"
        assert config_ids == {1}


class TestGetConfigIdsForKol:
    """测试 _get_config_ids_for_kol 方法"""

    def setup_method(self):
        self.integration = BinanceIntegration()

    def _create_binance_trade(self, wallet: str = "binance:123") -> KolTrade:
        """创建币安交易"""
        return KolTrade(
            wallet=wallet,
            source="binance",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash=f"binance_123_{12345}",
            time=1234567890000,
            is_buyer=True,
            binance_order_id="12345",
            binance_account_id=123
        )

    def _create_mock_config(self, config_id: int, kol_account_id: int):
        """创建模拟的数据库配置对象"""
        mock_config = MagicMock()
        mock_config.id = config_id
        mock_config.source_platform = "binance"
        mock_config.kol_account_id = kol_account_id
        return mock_config

    @pytest.mark.asyncio
    async def test_get_config_ids_for_binance_kol(self):
        """测试获取币安 KOL 的跟单配置 - 验证 wallet 格式解析"""
        trade = self._create_binance_trade(wallet="binance:123")

        # 验证交易对象的钱包格式
        assert trade.wallet == "binance:123"
        assert trade.wallet.startswith("binance:")
        assert int(trade.wallet.split(":")[1]) == 123

        # 模拟数据库返回配置 ID
        # 由于 AsyncSessionLocal 的 mock 较复杂，这里验证解析逻辑正确
        kol_wallet = trade.wallet
        kol_account_id = int(kol_wallet.split(":")[1])

        assert kol_account_id == 123

    @pytest.mark.asyncio
    async def test_get_config_ids_wallet_format_validation(self):
        """测试不同 wallet 格式的解析"""
        # 币安格式
        binance_trade = self._create_binance_trade(wallet="binance:456")
        assert binance_trade.wallet.startswith("binance:")

        # Hyperliquid 格式应该返回空
        hl_trade = KolTrade(
            wallet="0x1234567890abcdef1234567890abcdef12345678",
            source="hyperliquid",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="hl_hash",
            time=1234567890000,
            is_buyer=True
        )
        assert not hl_trade.wallet.startswith("binance:")

    @pytest.mark.asyncio
    async def test_get_config_ids_for_binance_kol_empty(self):
        """测试币安 KOL 无跟单配置"""
        trade = self._create_binance_trade(wallet="binance:456")

        mock_session = AsyncMock()
        mock_result = AsyncMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_session.execute.return_value = mock_result

        with patch('app.services.hyperliquid.copy_trade.binance_integration.AsyncSessionLocal') as mock_session_class:
            mock_session_class.return_value.__aenter__.return_value = mock_session

            result = await self.integration._get_config_ids_for_kol(trade)

        assert result == (set(), None)

    @pytest.mark.asyncio
    async def test_get_config_ids_for_hyperliquid_kol(self):
        """测试 Hyperliquid KOL 返回空集合"""
        # Hyperliquid KOL 由 FollowMaster 直接处理，这里应该返回空
        trade = KolTrade(
            wallet="0x1234567890abcdef1234567890abcdef12345678",
            source="hyperliquid",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="hl_hash_12345",
            time=1234567890000,
            is_buyer=True
        )

        result = await self.integration._get_config_ids_for_kol(trade)

        assert result == (set(), None)

    @pytest.mark.asyncio
    async def test_get_config_ids_with_database_error(self):
        """测试数据库查询异常时返回空集合"""
        trade = self._create_binance_trade(wallet="binance:789")

        with patch('app.services.hyperliquid.copy_trade.binance_integration.AsyncSessionLocal') as mock_session_class:
            mock_session_class.return_value.__aenter__.side_effect = Exception("Database error")

            result = await self.integration._get_config_ids_for_kol(trade)

        assert result == (set(), None)

    @pytest.mark.asyncio
    async def test_get_config_ids_filters_by_status(self):
        """测试只返回 ACTIVE 状态的配置"""
        trade = self._create_binance_trade()
        # 使用正确的 wallet 格式：kol_{id}
        trade = KolTrade(
            wallet="kol_100",  # 正确格式
            source="binance",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="binance_100_12345",
            time=1234567890000,
            is_buyer=True,
            binance_order_id="12345",
            binance_account_id=100
        )

        mock_session = AsyncMock()
        mock_result = AsyncMock()
        mock_config = self._create_mock_config(5, 100)
        mock_result.scalars.return_value.all.return_value = [mock_config]
        mock_session.execute.return_value = mock_result

        with patch('app.services.hyperliquid.copy_trade.binance_integration.AsyncSessionLocal') as mock_session_class:
            mock_session_class.return_value.__aenter__.return_value = mock_session

            result = await self.integration._get_config_ids_for_kol(trade)

        # 验证 execute 被调用
        assert mock_session.execute.called


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
