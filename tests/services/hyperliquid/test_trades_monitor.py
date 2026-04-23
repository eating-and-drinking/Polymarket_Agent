"""TradesMonitor 测试

验证 TradesMonitor 的实际接口：
- 使用 TradesMonitorStats dataclass
- 没有公开的 subscribe/unsubscribe 方法
"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import inspect

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.trades_monitor import (
    TradesMonitor,
    TradesMonitorStats,
    get_trades_monitor
)
from app.services.hyperliquid.copy_trade.models import KolTrade
import app.services.hyperliquid.copy_trade.trades_monitor as tm_module


class TestTradesMonitorStats:
    """TradesMonitorStats 测试"""

    def test_stats_default_values(self):
        """测试默认值"""
        stats = TradesMonitorStats()

        assert stats.is_running is False
        assert stats.is_connected is False
        assert stats.subscribed_coins == 0
        assert stats.total_trades_received == 0
        assert stats.reconnect_count == 0
        assert stats.last_trade_time == 0
        assert stats.start_time == 0

    def test_stats_to_dict(self):
        """测试 to_dict 方法"""
        stats = TradesMonitorStats()
        stats.is_running = True
        stats.is_connected = True
        stats.subscribed_coins = 100
        stats.total_trades_received = 500
        stats.reconnect_count = 2

        result = stats.to_dict()

        assert result['is_running'] is True
        assert result['is_connected'] is True
        assert result['subscribed_coins'] == 100
        assert result['total_trades_received'] == 500
        assert result['reconnect_count'] == 2
        assert 'uptime_seconds' in result
        assert 'trades_per_second' in result


class TestTradesMonitorInit:
    """TradesMonitor 初始化测试"""

    def setup_method(self):
        tm_module._trades_monitor = None

    def teardown_method(self):
        tm_module._trades_monitor = None

    def test_trades_monitor_singleton(self):
        """测试单例模式"""
        monitor1 = get_trades_monitor()
        monitor2 = get_trades_monitor()
        assert monitor1 is monitor2

    def test_trades_monitor_has_required_attributes(self):
        """测试必需属性存在"""
        monitor = TradesMonitor()

        assert hasattr(monitor, '_ws')
        assert hasattr(monitor, '_session')
        assert hasattr(monitor, '_is_running')
        assert hasattr(monitor, '_lock')
        assert hasattr(monitor, '_subscribed_coins')
        assert hasattr(monitor, '_callbacks')
        assert hasattr(monitor, '_stats')
        assert hasattr(monitor, '_receive_task')
        assert hasattr(monitor, '_heartbeat_task')
        assert hasattr(monitor, '_reconnect_index')

    def test_trades_monitor_default_values(self):
        """测试默认值"""
        monitor = TradesMonitor()

        assert monitor._ws is None
        assert monitor._session is None
        assert monitor._is_running is False
        assert isinstance(monitor._subscribed_coins, set)
        assert isinstance(monitor._callbacks, list)
        assert isinstance(monitor._stats, TradesMonitorStats)
        assert monitor._receive_task is None
        assert monitor._heartbeat_task is None
        assert monitor._reconnect_index == 0


class TestTradesMonitorCallbacks:
    """回调测试"""

    def setup_method(self):
        tm_module._trades_monitor = None
        self.monitor = TradesMonitor()

    def teardown_method(self):
        tm_module._trades_monitor = None

    def test_add_callback(self):
        """测试添加回调"""
        def dummy_callback(trade):
            pass

        self.monitor.add_callback(dummy_callback)
        assert len(self.monitor._callbacks) == 1
        assert dummy_callback in self.monitor._callbacks

    def test_add_duplicate_callback(self):
        """测试重复添加"""
        def dummy_callback(trade):
            pass

        self.monitor.add_callback(dummy_callback)
        self.monitor.add_callback(dummy_callback)
        assert len(self.monitor._callbacks) == 1

    def test_remove_callback(self):
        """测试移除回调"""
        def dummy_callback(trade):
            pass

        self.monitor.add_callback(dummy_callback)
        self.monitor.remove_callback(dummy_callback)
        assert len(self.monitor._callbacks) == 0

    def test_remove_nonexistent_callback(self):
        """测试移除不存在的回调"""
        def dummy_callback(trade):
            pass

        # 不应该抛出异常
        self.monitor.remove_callback(dummy_callback)
        assert len(self.monitor._callbacks) == 0


class TestTradesMonitorStats:
    """统计测试"""

    def setup_method(self):
        tm_module._trades_monitor = None
        self.monitor = TradesMonitor()

    def teardown_method(self):
        tm_module._trades_monitor = None

    def test_get_stats_structure(self):
        """测试统计数据结构"""
        stats = self.monitor.get_stats()

        assert 'is_running' in stats
        assert 'is_connected' in stats
        assert 'subscribed_coins' in stats
        assert 'total_trades_received' in stats
        assert 'reconnect_count' in stats
        assert 'last_trade_time' in stats

    def test_stats_tracks_reconnects(self):
        """测试重连计数"""
        self.monitor._stats.reconnect_count = 5
        stats = self.monitor.get_stats()

        assert stats['reconnect_count'] == 5


class TestTradesMonitorInterfaceContract:
    """接口契约测试"""

    def setup_method(self):
        tm_module._trades_monitor = None

    def teardown_method(self):
        tm_module._trades_monitor = None

    def test_start_is_async(self):
        """验证 start 是异步方法"""
        assert inspect.iscoroutinefunction(TradesMonitor.start)

    def test_stop_is_async(self):
        """验证 stop 是异步方法"""
        assert inspect.iscoroutinefunction(TradesMonitor.stop)

    def test_add_callback_is_sync(self):
        """验证 add_callback 是同步方法"""
        assert not inspect.iscoroutinefunction(TradesMonitor.add_callback)

    def test_remove_callback_is_sync(self):
        """验证 remove_callback 是同步方法"""
        assert not inspect.iscoroutinefunction(TradesMonitor.remove_callback)

    def test_get_stats_is_sync(self):
        """验证 get_stats 是同步方法"""
        assert not inspect.iscoroutinefunction(TradesMonitor.get_stats)

    def test_add_callback_signature(self):
        """验证 add_callback 签名"""
        sig = inspect.signature(TradesMonitor.add_callback)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'callback' in params

    def test_remove_callback_signature(self):
        """验证 remove_callback 签名"""
        sig = inspect.signature(TradesMonitor.remove_callback)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'callback' in params


class TestTradesMonitorNoPublicSubscribe:
    """验证没有公开的 subscribe/unsubscribe 方法"""

    def setup_method(self):
        tm_module._trades_monitor = None

    def teardown_method(self):
        tm_module._trades_monitor = None

    def test_no_public_subscribe_method(self):
        """验证没有公开的 subscribe 方法"""
        assert not hasattr(TradesMonitor, 'subscribe')

    def test_no_public_unsubscribe_method(self):
        """验证没有公开的 unsubscribe 方法"""
        assert not hasattr(TradesMonitor, 'unsubscribe')

    def test_no_public_unsubscribe_all_method(self):
        """验证没有公开的 unsubscribe_all 方法"""
        assert not hasattr(TradesMonitor, 'unsubscribe_all')


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
