"""
测试 hyperliquid copy_trade commission_service.py 中的 MissingGreenlet 修复

验证 async 函数中使用 SessionLocal() 不会导致 MissingGreenlet 错误
"""

import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, timezone, timedelta

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.hyperliquid.copy_trade.commission_service import CopyTradeCommissionService


class TestCopyTradeCommissionGreenletFix:
    """测试 CopyTradeCommissionService 的 greenlet 修复"""

    @pytest.fixture
    def service(self):
        """创建服务实例"""
        return CopyTradeCommissionService()

    @pytest.mark.asyncio
    async def test_scan_pending_orders_to_redis_no_greenlet_error(self, service):
        """
        测试 _scan_pending_orders_to_redis 不会抛出 MissingGreenlet 错误

        验证点：
        1. 函数能正常执行完成（使用 AsyncSessionLocal）
        2. 不会抛出 MissingGreenlet 错误
        """
        mock_db = AsyncMock()
        # 模拟没有待扫描订单
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch('app.services.hyperliquid.copy_trade.commission_service.AsyncSessionLocal', return_value=mock_async_session):
            with patch('app.services.hyperliquid.copy_trade.commission_service.redis_client') as mock_redis:
                mock_redis.sadd = AsyncMock()

                await service._scan_pending_orders_to_redis()

                # 验证函数执行完成，没有抛出异常

    @pytest.mark.asyncio
    async def test_sync_commissions_no_greenlet_error(self, service):
        """
        测试 _sync_commissions 不会抛出 MissingGreenlet 错误

        验证点：
        1. 函数能正常执行完成（使用 AsyncSessionLocal）
        2. 返回值是整数类型
        3. 不会抛出 MissingGreenlet 错误
        """
        mock_db = AsyncMock()

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch('app.services.hyperliquid.copy_trade.commission_service.AsyncSessionLocal', return_value=mock_async_session):
            with patch('app.services.hyperliquid.copy_trade.commission_service.redis_client') as mock_redis:
                mock_redis.smembers = AsyncMock(return_value=set())

                # 直接调用 _sync_commissions，验证不会抛出 MissingGreenlet
                result = await service._sync_commissions()

                assert isinstance(result, int)

    @pytest.mark.asyncio
    async def test_sync_tpsl_order_status_no_greenlet_error(self, service):
        """
        测试 _sync_tpsl_order_status 不会抛出 MissingGreenlet 错误

        验证点：
        1. 函数能正常执行完成（使用 AsyncSessionLocal）
        2. 返回值是整数类型
        3. 不会抛出 MissingGreenlet 错误
        """
        mock_db = AsyncMock()
        # 模拟没有待同步的止盈止损订单
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()
        mock_db.rollback = AsyncMock()

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch('app.services.hyperliquid.copy_trade.commission_service.AsyncSessionLocal', return_value=mock_async_session):
            result = await service._sync_tpsl_order_status()

            assert isinstance(result, int)
            assert result == 0


class TestCopyTradeCommissionServiceLifecycle:
    """测试 CopyTradeCommissionService 的生命周期方法"""

    @pytest.fixture
    def service(self):
        return CopyTradeCommissionService()

    def test_service_initialization(self, service):
        """测试服务初始化参数正确"""
        assert service.is_running is False
        assert service.task is None
        assert service.quick_interval == 15
        assert service.slow_interval == 180
        assert service.max_api_calls_per_round == 20
        assert service.loop_counter == 0

    @pytest.mark.asyncio
    async def test_start_service(self, service):
        """测试服务启动"""
        with patch.object(service, 'task', None):
            await service.start()
            assert service.is_running is True

    @pytest.mark.asyncio
    async def test_stop_service(self, service):
        """测试服务停止"""
        service.is_running = True
        service.task = asyncio.create_task(asyncio.sleep(100))

        await service.stop()

        assert service.is_running is False

    def test_notify_order_executed(self, service):
        """测试订单成交通知"""
        # 这是一个 async 方法，需要事件循环
        async def run_test():
            with patch('app.services.hyperliquid.copy_trade.commission_service.redis_client') as mock_redis:
                mock_redis.sadd = AsyncMock()
                await service.notify_order_executed(user_id=1, symbol="BTCUSDT")

        asyncio.run(run_test())


class TestCopyTradeCommissionRedisKeys:
    """测试 Redis key 常量正确"""

    def test_redis_key_prefixes(self):
        """验证 Redis key 前缀正确"""
        from app.services.hyperliquid.copy_trade.commission_service import REDIS_KEY_PREFIX, REDIS_KEY_PENDING, REDIS_KEY_LAST_TRADE

        assert REDIS_KEY_PREFIX == "commission_sync"
        assert REDIS_KEY_PENDING == "commission_sync:pending"
        assert REDIS_KEY_LAST_TRADE == "commission_sync:last_trade"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
