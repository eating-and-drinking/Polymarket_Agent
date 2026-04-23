"""Gate 集成模块测试"""
import pytest
import pytest_asyncio
import asyncio
from unittest.mock import Mock, AsyncMock, patch, MagicMock

from app.services.gate.gate_integration import (
    GateIntegration,
    get_gate_integration,
)
from app.services.gate.gate_trade_parser import GateTradeParser
from app.services.gate.monitor_service import GateTradeEvent, GatePositionEvent


class TestGateIntegration:
    """测试集成模块"""

    def test_init(self):
        """测试初始化"""
        integration = GateIntegration()
        assert integration.running is False
        assert integration.monitor is None
        assert integration.parser is not None

    def test_parser_initialized(self):
        """测试解析器已初始化"""
        integration = GateIntegration()
        assert isinstance(integration.parser, GateTradeParser)

    def test_circuit_breaker_initialized(self):
        """测试熔断器已初始化"""
        integration = GateIntegration()
        assert integration.circuit_breaker is not None


class TestGateIntegrationStart:
    """测试启动功能"""

    @pytest.mark.asyncio
    async def test_start_service(self):
        """测试启动服务（不自动连接 WebSocket）"""
        integration = GateIntegration()

        with patch('app.services.gate.gate_integration.get_gate_monitor') as mock_get_monitor:
            mock_monitor = Mock()
            mock_monitor.connect = AsyncMock()
            mock_get_monitor.return_value = mock_monitor

            await integration.start()

            assert integration.running is True
            # start() 不再自动连接 WebSocket，只有添加 KOL 账户时才连接
            mock_monitor.connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_start_with_testnet(self):
        """测试使用测试网启动"""
        integration = GateIntegration()

        with patch('app.services.gate.gate_integration.get_gate_monitor') as mock_get_monitor:
            mock_monitor = Mock()
            mock_monitor.connect = AsyncMock()
            mock_get_monitor.return_value = mock_monitor

            await integration.start(is_testnet=True)

            assert integration._is_testnet is True

    @pytest.mark.asyncio
    async def test_start_already_running(self):
        """测试重复启动"""
        integration = GateIntegration()
        integration.running = True

        with patch('app.services.gate.gate_integration.get_gate_monitor') as mock_get_monitor:
            mock_monitor = Mock()
            mock_get_monitor.return_value = mock_monitor

            await integration.start()

            mock_monitor.connect.assert_not_called()


class TestGateIntegrationStop:
    """测试停止功能"""

    @pytest.mark.asyncio
    async def test_stop_service(self):
        """测试停止服务"""
        integration = GateIntegration()
        integration.running = True
        integration.monitor = Mock()
        integration.monitor.disconnect = AsyncMock()

        await integration.stop()

        assert integration.running is False
        integration.monitor.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_not_running(self):
        """测试停止未运行的服务"""
        integration = GateIntegration()
        integration.running = False

        await integration.stop()

        # 不应该报错


class TestGateIntegrationStats:
    """测试统计信息"""


    def test_stats_initial_values(self):
        """测试初始统计值"""
        integration = GateIntegration()
        stats = integration.get_stats()

        assert stats["running"] is False
        assert stats["is_testnet"] is False


class TestGateIntegrationSingleton:
    """测试单例模式"""




class TestGateIntegrationCallbacks:
    """测试回调设置"""

    def test_callbacks_passed_to_monitor(self):
        """测试回调传递给监控服务"""
        integration = GateIntegration()

        with patch('app.services.gate.gate_integration.get_gate_monitor') as mock_get_monitor:
            mock_monitor = Mock()
            mock_get_monitor.return_value = mock_monitor

            # 模拟 start 时的初始化
            async def mock_start():
                mock_monitor.set_trade_callback(integration._on_trade_event)
                mock_monitor.set_position_callback(integration._on_position_event)
                mock_monitor.set_error_callback(integration._on_error_event)

            mock_monitor.connect = AsyncMock(side_effect=mock_start)

            # 启动集成
            asyncio.run(integration.start())

            # 验证回调传递给监控
            mock_monitor.set_trade_callback.assert_called_with(integration._on_trade_event)
            mock_monitor.set_position_callback.assert_called_with(integration._on_position_event)
            mock_monitor.set_error_callback.assert_called_with(integration._on_error_event)


class TestGateIntegrationTradeEvent:
    """测试交易事件处理"""

    @pytest.mark.asyncio
    async def test_on_trade_event(self):
        """测试交易事件处理"""
        integration = GateIntegration()

        # 创建模拟交易事件 - 按官方文档字段
        trade_event = GateTradeEvent(
            id="12345",
            create_time_ms=1700000000000,
            contract="BTC_USDT",
            size=0.5,
            price=50000.0,
            user_id="user123"
        )

        # 设置 KOL 用户映射
        integration.monitor = Mock()
        integration.monitor._kol_users = {1: "user123"}
        integration.kol_tracker = Mock()
        integration.kol_tracker.process_trade = AsyncMock()

        # 模拟熔断器
        integration.circuit_breaker = Mock()
        integration.circuit_breaker.record_success = AsyncMock()

        # Mock _get_config_ids_for_kol 返回空集合（跳过数据库查询）
        integration._get_config_ids_for_kol = AsyncMock(return_value=(set(), None))

        # Mock signal_router
        integration._signal_router = Mock()
        integration._signal_router.process_trade = AsyncMock(return_value={"success": True})

        await integration._on_trade_event(trade_event)

        # 由于没有配置，应该不调用 process_trade
        integration._get_config_ids_for_kol.assert_called_once()


class TestGateIntegrationPositionEvent:
    """测试持仓事件处理"""

    @pytest.mark.asyncio
    async def test_on_position_event(self):
        """测试持仓事件处理"""
        integration = GateIntegration()

        position_event = GatePositionEvent(
            time=1700000000000,
            contract="BTC_USDT",
            size=1.5,
            entry_price=49000.0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=1500.0,
            user_id="12345"
        )

        integration.monitor = Mock()
        integration.monitor._kol_users = {}
        integration.kol_tracker = Mock()
        integration.kol_tracker.update_position = Mock()

        await integration._on_position_event(position_event)


class TestGateIntegrationErrorHandling:
    """测试错误处理"""

    @pytest.mark.asyncio
    async def test_on_error_event(self):
        """测试错误事件处理"""
        integration = GateIntegration()

        await integration._on_error_event("test_error", Exception("test"))

    @pytest.mark.asyncio
    async def test_add_kol_account_not_started(self):
        """测试未启动时添加账户"""
        integration = GateIntegration()

        with pytest.raises(RuntimeError):
            await integration.add_kol_account(1, Mock())

    @pytest.mark.asyncio
    async def test_add_kol_account_not_found(self):
        """测试添加不存在的账户"""
        integration = GateIntegration()
        integration.monitor = Mock()
        integration.running = True

        db_session = Mock()
        db_session.query.return_value.filter.return_value.first.return_value = None

        with pytest.raises(ValueError):
            await integration.add_kol_account(999, db_session)
