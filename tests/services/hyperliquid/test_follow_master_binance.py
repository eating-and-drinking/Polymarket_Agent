"""FollowMaster Binance 集成测试"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.follow_master import FollowMaster, get_follow_master
from app.services.hyperliquid.copy_trade.binance_integration import BinanceIntegration
from app.services.hyperliquid.copy_trade.signal_router import SignalRouter
from app.services.hyperliquid.copy_trade.models import KolTrade
import app.services.hyperliquid.copy_trade.follow_master as fm_module
import app.services.hyperliquid.copy_trade.binance_integration as bi_module
import app.services.hyperliquid.copy_trade.signal_router as sr_module


class TestFollowMasterBinanceIntegration:
    """测试 FollowMaster 币安集成"""

    def setup_method(self):
        """每个测试前的初始化"""
        # 重置单例
        fm_module._follow_master = None

        # 重置相关单例
        bi_module._binance_integration = None

        sr_module._signal_router = None

        self.master = get_follow_master()

    def teardown_method(self):
        """清理"""
        fm_module._follow_master = None

        bi_module._binance_integration = None

        sr_module._signal_router = None

    def test_follow_master_has_binance_integration(self):
        """测试 FollowMaster 包含 BinanceIntegration"""
        assert hasattr(self.master, '_binance_integration')
        assert isinstance(self.master._binance_integration, BinanceIntegration)

    def test_follow_master_has_signal_router(self):
        """测试 FollowMaster 包含 SignalRouter"""
        assert hasattr(self.master, '_signal_router')
        assert isinstance(self.master._signal_router, SignalRouter)

    def test_binance_integration_in_stats(self):
        """测试统计包含币安集成"""
        stats = self.master.get_stats()

        assert "binance_integration" in stats
        assert "signal_router" in stats

    @pytest.mark.asyncio
    async def test_binance_handler_registered(self):
        """测试币安处理器已注册"""
        # 添加一个测试处理器
        handler_called = []

        async def binance_handler(trade, config_ids):
            handler_called.append((trade, config_ids))

        self.master._signal_router.add_handler("binance", binance_handler)

        # 创建币安交易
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
            binance_account_id=1
        )

        # 调用处理器
        await self.master._signal_router.process_trade(trade, {1, 2})

        assert len(handler_called) == 1
        assert handler_called[0][0] == trade
        assert handler_called[0][1] == {1, 2}

    @pytest.mark.asyncio
    async def test_on_binance_trade_handler(self):
        """测试 _on_binance_trade 方法"""
        # Mock SignalProcessor
        self.master._signal_processor.process_signal = AsyncMock(return_value=[])

        # Mock TradeExecutor
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[])

        # 创建币安交易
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
            binance_account_id=1
        )

        # 调用 _on_binance_trade
        await self.master._on_binance_trade(trade, {1})

        # 验证调用
        self.master._signal_processor.process_signal.assert_called_once_with(
            kol_trade=trade,
            config_ids={1}
        )


class TestFollowMasterSetupCallbacks:
    """测试 FollowMaster 设置回调"""

    def setup_method(self):
        fm_module._follow_master = None
        self.master = get_follow_master()

    def teardown_method(self):
        fm_module._follow_master = None

    def test_setup_callbacks_adds_binance_handler(self):
        """测试 setup_callbacks 添加币安处理器"""
        # SignalRouter 默认已注册 binance 处理器
        assert self.master._signal_router.get_handler("binance") is not None

        # 设置回调
        self.master._setup_callbacks()

        # 验证 binance 处理器仍然存在
        assert self.master._signal_router.get_handler("binance") is not None


class TestFollowMasterBinanceLifecycle:
    """测试 FollowMaster 币安生命周期"""

    def setup_method(self):
        fm_module._follow_master = None
        bi_module._binance_integration = None
        self.master = get_follow_master()

    def teardown_method(self):
        fm_module._follow_master = None
        bi_module._binance_integration = None

    @pytest.mark.asyncio
    async def test_start_calls_binance_integration_start(self):
        """测试 start 方法调用 binance_integration.start()"""
        # Mock binance_integration.start
        self.master._binance_integration.start = AsyncMock()

        # Mock 其他组件
        self.master._trades_monitor.start = AsyncMock()
        self.master._calibration_service.start = AsyncMock()
        self.master._trades_monitor.add_callback = MagicMock()
        self.master._kol_filter.add_callback = MagicMock()
        self.master._trade_queue.start = AsyncMock()
        self.master._kol_trade_queue.start = AsyncMock()

        # Mock _load_active_configs
        self.master._load_active_configs = AsyncMock()

        # Mock Gate 集成
        self.master._gate_integration.start = AsyncMock()
        self.master._gate_integration.stop = AsyncMock()

        # 启动
        await self.master.start()

        # 验证 binance_integration.start 被调用
        self.master._binance_integration.start.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_calls_binance_integration_stop(self):
        """测试 stop 方法调用 binance_integration.stop()"""
        # 设置运行状态
        self.master._is_running = True

        # Mock binance_integration.stop
        self.master._binance_integration.stop = AsyncMock()
        self.master._gate_integration.stop = AsyncMock()

        # Mock 其他组件
        self.master._trades_monitor.stop = AsyncMock()
        self.master._calibration_service.stop = AsyncMock()
        self.master._trade_queue.stop = AsyncMock()
        self.master._kol_trade_queue.stop = AsyncMock()
        self.master._aggregation_task = None

        # 停止
        await self.master.stop()

        # 验证 binance_integration.stop 被调用
        self.master._binance_integration.stop.assert_called_once()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
