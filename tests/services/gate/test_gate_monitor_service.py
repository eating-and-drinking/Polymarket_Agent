"""Gate 监控服务测试"""
import pytest
import pytest_asyncio
from unittest.mock import Mock, AsyncMock, patch, MagicMock
import json
import hmac
import hashlib
import websockets

from app.services.gate.monitor_service import (
    GateMonitorService,
    GateTradeEvent,
    GatePositionEvent,
    get_gate_monitor,
)


class TestGateTradeEvent:
    """测试交易事件模型"""

    def test_create_trade_event(self):
        """测试创建交易事件（按官方文档字段）"""
        event = GateTradeEvent(
            id="12345",
            size=0.5,
            create_time_ms=1700000000000,
            price=50000.0,
            contract="BTC_USDT",
            is_internal=False,
            user_id="user123"
        )

        assert event.id == "12345"
        assert event.contract == "BTC_USDT"
        assert event.size == 0.5
        assert event.price == 50000.0
        # size > 0, side should be "buy"
        assert event.side == "buy"
        assert event.time == 1700000000000

    def test_side_from_size_positive(self):
        """测试 size 正数时 side 为 buy"""
        event = GateTradeEvent(
            id="12345",
            size=100.0,
            create_time_ms=1700000000000,
            price=50000.0,
            contract="BTC_USDT"
        )
        assert event.side == "buy"

    def test_side_from_size_negative(self):
        """测试 size 负数时 side 为 sell"""
        event = GateTradeEvent(
            id="12345",
            size=-100.0,
            create_time_ms=1700000000000,
            price=50000.0,
            contract="BTC_USDT"
        )
        assert event.side == "sell"

    def test_time_property_compatibility(self):
        """测试 time 属性兼容旧字段名"""
        event = GateTradeEvent(
            id="12345",
            size=100.0,
            create_time_ms=1700000000000,
            price=50000.0,
            contract="BTC_USDT"
        )
        # time 是 create_time_ms 的别名
        assert event.time == event.create_time_ms


class TestGatePositionEvent:
    """测试持仓事件模型"""

    def test_create_position_event(self):
        """测试创建持仓事件"""
        event = GatePositionEvent(
            time=1700000000000,
            contract="BTC_USDT",
            size=1.5,
            entry_price=49000.0,
            mark_price=50000.0,
            leverage=10.0,
            pnl=1500.0,
            user_id="12345"
        )

        assert event.contract == "BTC_USDT"
        assert event.size == 1.5
        assert event.entry_price == 49000.0
        assert event.user_id == "12345"


class TestGateMonitorService:
    """测试监控服务"""

    def test_init(self):
        """测试初始化"""
        monitor = GateMonitorService()
        assert monitor.running is False
        assert monitor.is_testnet is False
        assert monitor._connections == {}
        assert monitor._kol_accounts == {}

    def test_init_with_testnet(self):
        """测试使用测试网初始化"""
        monitor = GateMonitorService(is_testnet=True)
        assert monitor.is_testnet is True

    def test_ws_url_production(self):
        """测试生产环境 URL"""
        monitor = GateMonitorService(is_testnet=False)
        assert "gateio.ws" in monitor.ws_url

    def test_ws_url_testnet(self):
        """测试测试网 URL"""
        monitor = GateMonitorService(is_testnet=True)
        assert "gate.com" in monitor.ws_url
        assert "testnet" in monitor.ws_url


class TestGateMonitorServiceCallbacks:
    """测试监控服务回调"""

    def test_set_trade_callback(self):
        """测试设置交易回调"""
        monitor = GateMonitorService()
        callback = Mock()
        monitor.set_trade_callback(callback)
        assert monitor._trade_callback == callback

    def test_set_position_callback(self):
        """测试设置持仓回调"""
        monitor = GateMonitorService()
        callback = Mock()
        monitor.set_position_callback(callback)
        assert monitor._position_callback == callback

    def test_set_error_callback(self):
        """测试设置错误回调"""
        monitor = GateMonitorService()
        callback = Mock()
        monitor.set_error_callback(callback)
        assert monitor._error_callback == callback


