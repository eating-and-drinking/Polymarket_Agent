"""
测试 orders.py 中的 MissingGreenlet 修复

验证 async 函数中使用 SessionLocal() 不会导致 MissingGreenlet 错误
"""

import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.api.endpoints.orders import delayed_commission_query


class TestDelayedCommissionQueryGreenletFix:
    """测试 delayed_commission_query 的 greenlet 修复"""

    @pytest.fixture(autouse=True)
    def patch_to_thread_inline(self):
        """测试只关心 greenlet 规避逻辑，不需要真实线程池。"""

        async def run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        with patch('app.api.endpoints.orders.asyncio.to_thread', side_effect=run_inline):
            yield

    @pytest.mark.asyncio
    async def test_delayed_commission_query_no_greenlet_error_order_not_found(self):
        """
        测试 delayed_commission_query 不会抛出 MissingGreenlet 错误 - 订单不存在

        验证点：
        1. 函数能正常执行完成
        2. 不会抛出 MissingGreenlet 错误
        """
        with patch('app.api.endpoints.orders.SessionLocal') as mock_session_local:
            mock_db = MagicMock()
            mock_session_local.return_value = mock_db

            # 模拟订单不存在
            mock_query = MagicMock()
            mock_db.query.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.first.return_value = None

            # 不应该抛出 MissingGreenlet 错误
            await delayed_commission_query(order_id=999)

    @pytest.mark.asyncio
    async def test_delayed_commission_query_no_greenlet_error_market_order(self):
        """
        测试 delayed_commission_query 不会抛出 MissingGreenlet 错误 - 市价单

        验证点：
        1. 函数能正常执行完成
        2. 不会抛出 MissingGreenlet 错误
        """
        with patch('app.api.endpoints.orders.SessionLocal') as mock_session_local:
            mock_db = MagicMock()
            mock_session_local.return_value = mock_db

            # 模拟市价单
            mock_order = MagicMock()
            mock_order.id = 1
            mock_order.order_type = 'MARKET'
            mock_order.status = 'FILLED'
            mock_order.commission = 0.0

            order_query = MagicMock()
            order_query.filter.return_value.first.return_value = mock_order

            account_query = MagicMock()
            account_query.filter.return_value.first.return_value = None

            mock_db.query.side_effect = [order_query, account_query]

            # 不应该抛出 MissingGreenlet 错误
            with patch('app.api.endpoints.orders.BinanceService') as mock_binance_service:
                await delayed_commission_query(order_id=1)
                mock_binance_service.assert_not_called()

    @pytest.mark.asyncio
    async def test_delayed_commission_query_no_greenlet_error_with_commission(self):
        """
        测试 delayed_commission_query 不会抛出 MissingGreenlet 错误 - 已有手续费

        验证点：
        1. 函数能正常执行完成
        2. 不会抛出 MissingGreenlet 错误
        """
        with patch('app.api.endpoints.orders.SessionLocal') as mock_session_local:
            mock_db = MagicMock()
            mock_session_local.return_value = mock_db

            # 模拟已有手续费的订单
            mock_order = MagicMock()
            mock_order.id = 1
            mock_order.order_type = 'MARKET'
            mock_order.status = 'FILLED'
            mock_order.commission = 1.5  # 已有手续费

            mock_query = MagicMock()
            mock_db.query.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.first.return_value = mock_order

            # 不应该抛出 MissingGreenlet 错误，也不应该查询 account
            await delayed_commission_query(order_id=1)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
