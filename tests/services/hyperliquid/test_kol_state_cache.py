"""KolStateCache 测试"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import inspect
import time

sys.path.insert(0, '.')

from app.services.hyperliquid.trading.kol_state_cache import (
    KolStateCache,
    KolState,
    KolPosition,
    get_kol_state_cache,
    CACHE_TTL,
    MIN_UPDATE_INTERVAL,
    MAX_CONCURRENT_REQUESTS
)
import app.services.hyperliquid.trading.kol_state_cache as cache_module


class TestKolStateCacheInit:
    """初始化测试"""

    def setup_method(self):
        cache_module._kol_state_cache = None

    def teardown_method(self):
        cache_module._kol_state_cache = None



    def test_constants(self):
        """测试常量"""
        assert CACHE_TTL == 60
        assert MIN_UPDATE_INTERVAL == 5
        assert MAX_CONCURRENT_REQUESTS == 20


class TestKolPosition:
    """KolPosition 测试"""

    def test_position_creation(self):
        """测试创建"""
        pos = KolPosition(
            coin="BTC",
            size=1.0,
            entry_price=50000.0,
            leverage=10.0,
            leverage_type="cross",
            unrealized_pnl=500.0,
            margin_used=500.0,
            liquidation_price=45000.0
        )

        assert pos.coin == "BTC"
        assert pos.size == 1.0
        assert pos.entry_price == 50000.0
        assert pos.leverage == 10.0

    def test_position_to_dict(self):
        """测试转字典"""
        pos = KolPosition(
            coin="BTC",
            size=1.0,
            entry_price=50000.0,
            leverage=10.0,
            leverage_type="cross",
            unrealized_pnl=500.0,
            margin_used=500.0,
            liquidation_price=45000.0
        )

        data = pos.to_dict()
        assert data['coin'] == "BTC"
        assert data['size'] == 1.0
        assert data['entry_price'] == 50000.0

    def test_position_from_dict(self):
        """测试从字典创建"""
        data = {
            'coin': 'ETH',
            'size': 2.0,
            'entry_price': 3000.0,
            'leverage': 20.0,
            'leverage_type': 'isolated',
            'unrealized_pnl': 100.0,
            'margin_used': 150.0,
            'liquidation_price': 2500.0
        }

        pos = KolPosition.from_dict(data)
        assert pos.coin == 'ETH'
        assert pos.size == 2.0


class TestKolState:
    """KolState 测试"""

    def test_state_creation(self):
        """测试创建"""
        state = KolState(
            address="0x1234",
            account_value=10000.0,
            total_margin_used=1000.0,
            withdrawable=9000.0,
            positions={}
        )

        assert state.address == "0x1234"
        assert state.account_value == 10000.0
        assert state.total_margin_used == 1000.0
        assert state.withdrawable == 9000.0

    def test_state_with_positions(self):
        """测试带持仓创建"""
        pos = KolPosition(
            coin="BTC",
            size=1.0,
            entry_price=50000.0,
            leverage=10.0,
            leverage_type="cross",
            unrealized_pnl=500.0,
            margin_used=500.0,
            liquidation_price=45000.0
        )

        state = KolState(
            address="0x1234",
            account_value=10000.0,
            total_margin_used=1000.0,
            withdrawable=9000.0,
            positions={"BTC": pos}
        )

        assert "BTC" in state.positions
        assert state.positions["BTC"].size == 1.0

    def test_state_is_valid(self):
        """测试有效期检查"""
        state = KolState(
            address="0x1234",
            account_value=10000.0,
            total_margin_used=1000.0,
            withdrawable=9000.0,
            positions={}
        )

        # 刚刚创建，应该有效
        assert state.is_valid() is True

    def test_state_get_leverage(self):
        """测试获取杠杆"""
        pos = KolPosition(
            coin="BTC",
            size=1.0,
            entry_price=50000.0,
            leverage=10.0,
            leverage_type="cross",
            unrealized_pnl=500.0,
            margin_used=500.0,
            liquidation_price=45000.0
        )

        state = KolState(
            address="0x1234",
            account_value=10000.0,
            total_margin_used=1000.0,
            withdrawable=9000.0,
            positions={"BTC": pos}
        )

        assert state.get_leverage("BTC") == 10.0
        assert state.get_leverage("ETH") is None

    def test_state_get_position_size(self):
        """测试获取持仓数量"""
        pos = KolPosition(
            coin="BTC",
            size=1.0,
            entry_price=50000.0,
            leverage=10.0,
            leverage_type="cross",
            unrealized_pnl=500.0,
            margin_used=500.0,
            liquidation_price=45000.0
        )

        state = KolState(
            address="0x1234",
            account_value=10000.0,
            total_margin_used=1000.0,
            withdrawable=9000.0,
            positions={"BTC": pos}
        )

        assert state.get_position_size("BTC") == 1.0
        assert state.get_position_size("ETH") == 0.0


class TestKolStateCacheStats:
    """统计测试"""

    def setup_method(self):
        cache_module._kol_state_cache = None
        self.cache = KolStateCache()

    def teardown_method(self):
        cache_module._kol_state_cache = None

    def test_get_cache_stats(self):
        """测试获取统计"""
        stats = self.cache.get_cache_stats()

        assert 'update_times_count' in stats
        assert 'realtime_update_count' in stats
        assert stats['update_times_count'] == 0
        assert stats['realtime_update_count'] == 0

    def test_get_cache_stats_with_data(self):
        """测试带数据的统计"""
        self.cache._update_times["0x123"] = time.time()
        self.cache._update_times["0x456"] = time.time()
        self.cache._last_realtime_update["0x123"] = time.time()

        stats = self.cache.get_cache_stats()
        assert stats['update_times_count'] == 2
        assert stats['realtime_update_count'] == 1


class TestKolStateCacheCleanup:
    """清理测试"""

    def setup_method(self):
        cache_module._kol_state_cache = None
        self.cache = KolStateCache()

    def teardown_method(self):
        cache_module._kol_state_cache = None

    def test_cleanup_expired_entries(self):
        """测试清理过期条目"""
        now = time.time()
        self.cache._update_times["active"] = now
        self.cache._update_times["expired"] = now - 86400 * 2  # 2天前

        self.cache._last_realtime_update["active"] = now
        self.cache._last_realtime_update["expired"] = now - 86400 * 2

        self.cache._cleanup_expired_entries(max_age=86400)  # 1天

        assert "active" in self.cache._update_times
        assert "expired" not in self.cache._update_times

    def test_cleanup_inactive_entries(self):
        """测试清理不活跃条目"""
        now = time.time()
        for i in range(10):
            self.cache._update_times[f"addr_{i}"] = now - i

        # 添加实时更新时间，触发清理
        self.cache._last_realtime_update["addr_0"] = now

        # 限制最大条目数为5
        self.cache.cleanup_inactive_entries(max_entries=5)

        assert len(self.cache._update_times) <= 5


class TestKolStateCacheInterfaceContract:
    """接口契约测试"""

    def setup_method(self):
        cache_module._kol_state_cache = None

    def teardown_method(self):
        cache_module._kol_state_cache = None

    def test_get_state_is_async(self):
        """验证 get_state 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.get_state)

    def test_get_leverage_is_async(self):
        """验证 get_leverage 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.get_leverage)

    def test_get_balance_is_async(self):
        """验证 get_balance 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.get_balance)

    def test_get_position_size_is_async(self):
        """验证 get_position_size 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.get_position_size)

    def test_invalidate_is_async(self):
        """验证 invalidate 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.invalidate)

    def test_clear_is_async(self):
        """验证 clear 是异步方法"""
        assert inspect.iscoroutinefunction(KolStateCache.clear)

    def test_get_state_signature(self):
        """验证 get_state 签名"""
        sig = inspect.signature(KolStateCache.get_state)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'address' in params
        assert 'force_refresh' in params

    def test_has_semaphore(self):
        """验证有并发限制"""
        cache = KolStateCache()
        assert hasattr(cache, '_semaphore')
        assert isinstance(cache._semaphore, asyncio.Semaphore)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
