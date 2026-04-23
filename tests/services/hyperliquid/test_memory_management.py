"""内存管理修复综合验证测试

注意：LRUTTLCache 相关测试已删除，因为该类已被移除
"""

import sys
import pytest
import time
from unittest.mock import MagicMock, AsyncMock, patch

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.optimized_kol_tracker import OptimizedKolTracker
from app.services.hyperliquid.trading.kol_state_cache import KolStateCache


class TestOptimizedKolTrackerMemory:
    """OptimizedKolTracker 内存管理测试"""

    def test_kol_tracker_has_timestamps(self):
        """验证 KOL 追踪器有时间戳记录"""
        with patch('app.services.hyperliquid.copy_trade.optimized_kol_tracker.get_kol_state_cache') as mock_cache:
            mock_cache.return_value = MagicMock()
            tracker = OptimizedKolTracker()

            # 应该有 _kol_timestamps 字典
            assert hasattr(tracker, '_kol_timestamps')
            assert hasattr(tracker, '_last_cleanup_time')

    def test_kol_tracker_has_cleanup_methods(self):
        """验证 KOL 追踪器有清理方法"""
        with patch('app.services.hyperliquid.copy_trade.optimized_kol_tracker.get_kol_state_cache') as mock_cache:
            mock_cache.return_value = MagicMock()
            tracker = OptimizedKolTracker()

            # 应该有清理方法
            assert hasattr(tracker, '_cleanup_if_needed')
            assert hasattr(tracker, '_cleanup_expired_kols')
            assert hasattr(tracker, 'cleanup_inactive_kols')
            assert hasattr(tracker, 'clear')


class TestKolStateCacheMemory:
    """KolStateCache 内存管理测试"""

    def test_kol_state_cache_has_cleanup_methods(self):
        """验证 KOL 状态缓存有清理方法"""

        cache = KolStateCache()

        # 应该有清理方法
        assert hasattr(cache, '_cleanup_expired_entries')
        assert hasattr(cache, 'cleanup_inactive_entries')
        assert hasattr(cache, 'get_cache_stats')

    def test_kol_state_cache_cleanup_expired(self):
        """验证清理过期条目"""
        cache = KolStateCache()

        # 添加一些测试数据
        cache._update_times['test1'] = time.time() - 100  # 过期
        cache._update_times['test2'] = time.time() - 100  # 过期
        cache._update_times['test3'] = time.time()  # 不过期

        cache._last_realtime_update['test1'] = time.time() - 100
        cache._last_realtime_update['test2'] = time.time() - 100

        # 执行清理
        cache._cleanup_expired_entries(max_age=60)  # 60秒过期

        # 应该只保留 test3
        assert len(cache._update_times) == 1
        assert 'test3' in cache._update_times
        assert 'test1' not in cache._update_times
        assert 'test2' not in cache._update_times

    def test_kol_state_cache_cleanup_inactive(self):
        """验证清理不活跃条目"""
        cache = KolStateCache()

        # 添加超过限制的数据
        for i in range(15):
            cache._update_times[f'inactive{i}'] = time.time() - i

        # 执行清理（保留 10 个）
        cache.cleanup_inactive_entries(max_entries=10)

        # 应该只保留 10 个
        assert len(cache._update_times) == 10


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
