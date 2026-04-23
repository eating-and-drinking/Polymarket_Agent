"""
测试 HyperliquidOrderService._check_balance — 下单前余额检查

覆盖:
1. 余额充足 -> 无异常
2. 余额不足 -> ValueError，包含所需和可用金额
3. API 查询失败 -> 静默跳过（warn + return）
4. reduce_only 在 place_order 中被跳过（在 test_hl_orders.py 中测试）
"""

import os
import sys

import pytest
from decimal import Decimal
from unittest.mock import MagicMock, AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.hyperliquid.trading.order_service import HyperliquidOrderService


def _make_mock_wallet(wallet_address: str = "0xabc123"):
    wallet = MagicMock()
    wallet.wallet_address = wallet_address
    return wallet


class TestCheckBalance:
    """测试 _check_balance 方法"""

    @pytest.mark.asyncio
    async def test_sufficient_balance_passes(self):
        """可用余额 >= 所需保证金 -> 无异常"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "1000.0"}
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        # size=0.1, price=65000, leverage=10 => margin = 650
        await service._check_balance(
            wallet=wallet,
            size=Decimal("0.1"),
            order_price=Decimal("65000"),
            leverage=10,
        )
        # 无异常即通过

    @pytest.mark.asyncio
    async def test_insufficient_balance_raises(self):
        """可用余额 < 所需保证金 -> ValueError"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "100.0"}
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        # size=1.0, price=65000, leverage=10 => margin = 6500, available = 100
        with pytest.raises(ValueError, match="可用余额不足"):
            await service._check_balance(
                wallet=wallet,
                size=Decimal("1.0"),
                order_price=Decimal("65000"),
                leverage=10,
            )

    @pytest.mark.asyncio
    async def test_error_message_contains_amounts(self):
        """错误信息包含所需金额和可用金额"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "50.0"}
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        with pytest.raises(ValueError) as exc_info:
            await service._check_balance(
                wallet=wallet,
                size=Decimal("0.1"),
                order_price=Decimal("65000"),
                leverage=10,
            )
        error_msg = str(exc_info.value)
        assert "650.00" in error_msg  # 所需保证金
        assert "50.00" in error_msg   # 可用余额

    @pytest.mark.asyncio
    async def test_api_failure_skips_silently(self):
        """API 查询失败 -> 静默跳过，不阻塞下单"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            side_effect=Exception("network timeout")
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        # 不应抛异常
        await service._check_balance(
            wallet=wallet,
            size=Decimal("1.0"),
            order_price=Decimal("65000"),
            leverage=10,
        )

    @pytest.mark.asyncio
    async def test_skips_balance_check_when_leverage_none(self):
        """leverage=None 时跳过本地预检查，避免误判当前账户杠杆"""
        service = HyperliquidOrderService(api_client=MagicMock())
        service.api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "1.0"}
        )
        wallet = _make_mock_wallet()

        await service._check_balance(
            wallet=wallet,
            size=Decimal("0.1"),
            order_price=Decimal("65000"),
            leverage=None,
        )
        service.api_client.get_clearinghouse_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_exact_balance_passes(self):
        """可用余额恰好等于所需保证金 -> 无异常"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "650.0"}
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        # size=0.1, price=65000, leverage=10 => margin = 650.0, available = 650.0
        await service._check_balance(
            wallet=wallet,
            size=Decimal("0.1"),
            order_price=Decimal("65000"),
            leverage=10,
        )

    @pytest.mark.asyncio
    async def test_high_leverage_reduces_required_margin(self):
        """高杠杆降低所需保证金"""
        mock_api_client = MagicMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "200.0"}
        )

        service = HyperliquidOrderService(api_client=mock_api_client)
        wallet = _make_mock_wallet()

        # size=0.1, price=65000, leverage=50 => margin = 130, available = 200
        await service._check_balance(
            wallet=wallet,
            size=Decimal("0.1"),
            order_price=Decimal("65000"),
            leverage=50,
        )
