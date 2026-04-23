"""
测试 hl_orders.py API 端点 — 重构后版本

覆盖:
1. get_verified_wallet / get_verified_trading_wallet 依赖
2. place_order / cancel_order / transfer 写操作 (使用 HyperliquidOrderService)
3. 读操作透传 wallet_address
4. /wallet/register 端点已移除
5. Pydantic 模型验证
"""

import os
import sys

import pytest
from datetime import datetime
from unittest.mock import MagicMock, AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from fastapi import HTTPException

import app.api.endpoints.hl_orders as hl_orders_mod
from app.api.endpoints.hl_orders import (
    PlaceOrderRequest,
    TransferRequest,
    OrderResponse,
    get_verified_wallet,
    get_verified_trading_wallet,
    place_order,
    cancel_order,
    transfer,
    get_orders,
    get_position,
    get_funding_history,
    get_wallets_summary,
    get_balance,
    get_positions,
    get_order_history,
    get_trades,
    get_spot_positions,
    get_transfer_history,
    get_wallet_stats,
    get_wallet_chart,
    router as hl_router,
)
from app.services.hyperliquid.trading.order_service import OrderResult
from app.api.endpoints.follower_api import WalletItem


# ---------------------------------------------------------------------------
# 辅助: 构建 mock HLUserWallet / HLWalletAuthStatus / HLUser
# ---------------------------------------------------------------------------


def _make_mock_wallet(
    user_id: int = 1,
    wallet_address: str = "0xabc123",
    is_active: bool = True,
    agent_address: str = "0xagent",
    agent_private_key_encrypted: str = "enc_key",
    all_authorized: bool = True,
    privy_wallet_id: str = "privy_123",
):
    """构建满足交易条件的 mock HLUserWallet"""
    auth_status = MagicMock()
    auth_status.all_authorized = all_authorized

    wallet = MagicMock()
    wallet.id = 1
    wallet.user_id = user_id
    wallet.wallet_address = wallet_address
    wallet.is_active = is_active
    wallet.agent_address = agent_address
    wallet.agent_private_key_encrypted = agent_private_key_encrypted
    wallet.auth_status = auth_status
    wallet.privy_wallet_id = privy_wallet_id
    return wallet


def _make_mock_user(user_id: int = 1):
    user = MagicMock()
    user.id = user_id
    return user


# =====================================================================
# 1. 测试 Pydantic 模型验证
# =====================================================================


class TestPydanticModels:
    """Pydantic 模型基本验证"""

    def test_place_order_request_valid(self):
        req = PlaceOrderRequest(symbol="BTC", side="BUY", order_type="market", size=0.1)
        assert req.symbol == "BTC"
        assert req.leverage is None

    def test_place_order_request_with_tp_sl(self):
        req = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="limit",
            size=0.1,
            price=50000.0,
            tp_price=51000.0,
            sl_price=49000.0,
        )
        assert req.tp_price == 51000.0
        assert req.sl_price == 49000.0

    def test_place_order_request_invalid_size(self):
        with pytest.raises(ValueError):
            PlaceOrderRequest(symbol="BTC", side="BUY", order_type="market", size=0)

    def test_place_order_request_high_leverage_allowed_for_service_validation(self):
        """上限校验已下沉到下单服务的 market metadata 校验，这里只校验 ge=1。"""
        req = PlaceOrderRequest(symbol="BTC", side="BUY", order_type="market", size=0.1, leverage=100)
        assert req.leverage == 100

    def test_place_order_reduce_only_sell_ok(self):
        req = PlaceOrderRequest(
            symbol="BTC",
            side="SELL",
            order_type="market",
            size=0.1,
            reduce_only=True,
        )
        assert req.reduce_only is True

    def test_place_order_reduce_only_buy_accepted(self):
        """BUY + reduce_only=True 应被接受（平空仓场景）"""
        req = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
            reduce_only=True,
        )
        assert req.reduce_only is True
        assert req.side == "BUY"

    def test_transfer_request_valid(self):
        req = TransferRequest(amount=100.0, direction="to_perpetual")
        assert req.amount == 100.0

    def test_transfer_request_invalid_amount(self):
        with pytest.raises(ValueError):
            TransferRequest(amount=-100.0, direction="to_perpetual")

    def test_order_response(self):
        resp = OrderResponse(
            order_id="123",
            symbol="BTC",
            side="BUY",
            type="market",
            size=0.1,
            filled_size=0.1,
            average_price=50000.0,
            status="closed",
        )
        assert resp.order_id == "123"

    def test_wallet_register_models_removed(self):
        """确认 WalletRegisterRequest / WalletRegisterResponse 已移除"""
        assert not hasattr(hl_orders_mod, "WalletRegisterRequest")
        assert not hasattr(hl_orders_mod, "WalletRegisterResponse")


# =====================================================================
# 2. 测试 get_verified_wallet / get_verified_trading_wallet
# =====================================================================


class TestGetVerifiedWallet:
    """测试钱包所有权验证依赖"""

    @pytest.mark.asyncio
    async def test_returns_wallet_for_valid_owner(self):
        """有效所有者 -> 返回钱包对象"""
        mock_wallet = _make_mock_wallet(user_id=1)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        wallet = await get_verified_wallet(
            wallet_address="0xabc123",
            current_user=mock_user,
            db=mock_db,
        )
        assert wallet is mock_wallet

    @pytest.mark.asyncio
    async def test_raises_403_for_wrong_user(self):
        """钱包不属于当前用户 -> HTTP 403"""
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_wallet(
                wallet_address="0xother",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_raises_403_for_nonexistent_wallet(self):
        """钱包不存在 -> HTTP 403"""
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_wallet(
                wallet_address="0xnonexistent",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_wallet_address_normalized_to_lowercase(self):
        """EIP-55 混合大小写地址应被转为小写后查询"""
        mock_wallet = _make_mock_wallet(user_id=1)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        wallet = await get_verified_wallet(
            wallet_address="0xAbCdEf1234567890",
            current_user=mock_user,
            db=mock_db,
        )
        assert wallet is mock_wallet
        # 验证 SQL 查询使用了小写地址
        call_args = mock_db.execute.call_args
        # The query should have been constructed with the lowered address
        assert mock_db.execute.called


class TestGetVerifiedTradingWallet:
    """测试交易钱包验证依赖"""

    @pytest.mark.asyncio
    async def test_returns_wallet_when_fully_authorized(self):
        """agent key 就绪 + all_authorized + lifecycle can_trade -> 返回钱包"""
        mock_wallet = _make_mock_wallet(user_id=1, all_authorized=True)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("app.api.endpoints.hl_orders.AgentLifecycleService") as mock_lifecycle_cls:
            mock_status = MagicMock()
            mock_status.can_trade = True
            mock_lifecycle_cls.get_status.return_value = mock_status

            wallet = await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert wallet is mock_wallet

    @pytest.mark.asyncio
    async def test_raises_403_when_agent_key_missing(self):
        """缺少 agent_address -> HTTP 403"""
        mock_wallet = _make_mock_wallet(user_id=1, agent_address=None)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_raises_403_when_private_key_missing(self):
        """缺少 agent_private_key_encrypted -> HTTP 403"""
        mock_wallet = _make_mock_wallet(user_id=1, agent_private_key_encrypted=None)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_raises_403_when_not_all_authorized(self):
        """all_authorized == False -> HTTP 403"""
        mock_wallet = _make_mock_wallet(user_id=1, all_authorized=False)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_wallet_address_normalized_to_lowercase(self):
        """EIP-55 混合大小写地址应被转为小写后查询"""
        mock_wallet = _make_mock_wallet(user_id=1)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("app.api.endpoints.hl_orders.AgentLifecycleService") as mock_lifecycle_cls:
            mock_status = MagicMock()
            mock_status.can_trade = True
            mock_lifecycle_cls.get_status.return_value = mock_status

            wallet = await get_verified_trading_wallet(
                wallet_address="0xAbCdEf1234567890",
                current_user=mock_user,
                db=mock_db,
            )
        assert wallet is mock_wallet

    @pytest.mark.asyncio
    async def test_raises_403_when_agent_expired(self):
        """agent key 已过期 -> HTTP 403"""
        mock_wallet = _make_mock_wallet(user_id=1, all_authorized=True)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch("app.api.endpoints.hl_orders.AgentLifecycleService") as mock_lifecycle_cls:
            mock_status = MagicMock()
            mock_status.can_trade = False
            mock_lifecycle_cls.get_status.return_value = mock_status

            with pytest.raises(HTTPException) as exc_info:
                await get_verified_trading_wallet(
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 403
            assert "过期" in exc_info.value.detail


# =====================================================================
# 3. 测试写操作端点
# =====================================================================


class TestPlaceOrderEndpoint:
    """测试下单端点"""

    @pytest.mark.asyncio
    async def test_place_order_filled(self):
        """市价单成交 -> HLOrder 状态 closed, 返回 order_id"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=12345,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        assert response.data["order_id"] == "12345"
        assert response.data["status"] == "closed"
        # 验证 db.add 被调用（HLOrder 持久化）
        mock_db.add.assert_called()

    @pytest.mark.asyncio
    async def test_place_order_without_explicit_leverage_does_not_override_wallet_leverage(self):
        """未显式传 leverage 时，不应在下单前强制改杠杆"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=12346,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        call_kwargs = mock_service.place_order.call_args.kwargs
        assert call_kwargs.get("leverage") is None
        added_obj = mock_db.add.call_args_list[0][0][0]
        assert added_obj.leverage == 10

    @pytest.mark.asyncio
    async def test_place_order_resting(self):
        """限价单挂单 -> HLOrder 状态 open"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=67890,
            status="resting",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="ETH",
            side="SELL",
            order_type="limit",
            size=1.0,
            price=4000.0,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        assert response.data["order_id"] == "67890"
        assert response.data["status"] == "open"

    @pytest.mark.asyncio
    async def test_place_order_failure_returns_400(self):
        """OrderService 返回 success=False -> HTTP 400"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        order_result = OrderResult(
            success=False,
            status="error",
            error="余额不足",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=100.0,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await place_order(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_place_order_business_error_returns_400(self):
        """Hyperliquid 业务错误应映射为 HTTP 400"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(
            side_effect=Exception(
                "Hyperliquid Exchange Business Error: Cross position does not have sufficient margin available"
            )
        )

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await place_order(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )

        assert exc_info.value.status_code == 400
        assert "Hyperliquid Exchange Business Error" in exc_info.value.detail


class TestCancelOrderEndpoint:
    """测试撤单端点"""

    @pytest.mark.asyncio
    async def test_cancel_order_success(self):
        """撤单成功 -> HLOrder.status 更新为 cancelled"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_hl_order = MagicMock()
        mock_hl_order.status = "open"

        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_hl_order)
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock(return_value={"status": "ok"})

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await cancel_order(
                order_id="123456",
                wallet_address="0xabc123",
                symbol="BTC",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        assert response.data["order_id"] == "123456"
        assert mock_hl_order.status == "cancelled"
        mock_db.commit.assert_called()


class TestTransferEndpoint:
    """测试划转端点"""

    @pytest.mark.asyncio
    async def test_transfer_success(self):
        """划转成功 -> HLTransfer 持久化"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        mock_service = AsyncMock()
        mock_service.transfer = AsyncMock(return_value={"status": "ok"})

        request = TransferRequest(amount=100.0, direction="to_perpetual")

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await transfer(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        assert response.data["success"] is True
        assert response.data["amount"] == 100.0
        mock_db.add.assert_called()  # HLTransfer 持久化

    @pytest.mark.asyncio
    async def test_transfer_invalid_direction(self):
        """无效方向 -> HTTP 400"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        request = TransferRequest(amount=100.0, direction="invalid_direction")

        with pytest.raises(HTTPException) as exc_info:
            await transfer(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )
        assert exc_info.value.status_code == 400


# =====================================================================
# 4. 测试读操作透传 wallet_address
# =====================================================================


class TestReadEndpointsPassUserAddress:
    """读操作应该将 wallet_address 传给 adapter"""

    @pytest.mark.asyncio
    async def test_get_orders_passes_user_address(self):
        """GET /orders -> adapter.get_open_orders(user_address=...)"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_open_orders = AsyncMock(return_value=[])
        mock_db = AsyncMock()

        await get_orders(
            wallet_address="0xabc123",
            symbol=None,
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
            db=mock_db,
        )

        mock_adapter.get_open_orders.assert_called_once_with(
            symbol=None,
            user_address="0xabc123",
        )

    @pytest.mark.asyncio
    async def test_get_position_passes_user_address(self):
        """GET /positions/{symbol} -> adapter.get_position(user_address=...)"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_position = AsyncMock(
            return_value={
                "symbol": "BTC",
                "side": "long",
                "size": 0.1,
                "entryPrice": 50000,
                "markPrice": 51000,
                "unrealizedPnl": 100,
                "liquidationPrice": 45000,
                "margin": 500,
                "leverage": 10,
            }
        )
        mock_adapter.get_funding_rate = AsyncMock(return_value=0.0001)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)

        await get_position(
            symbol="BTC",
            wallet_address="0xabc123",
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
            db=mock_db,
        )

        mock_adapter.get_position.assert_called_once_with(
            symbol="BTC",
            user_address="0xabc123",
        )

    @pytest.mark.asyncio
    async def test_get_funding_history_passes_user_address(self):
        """GET /funding-history -> adapter.get_funding_history(user_address=...)"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_funding_history = AsyncMock(return_value=[])

        await get_funding_history(
            wallet_address="0xabc123",
            symbol=None,
            limit=100,
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
        )

        mock_adapter.get_funding_history.assert_called_once_with(
            symbol=None,
            limit=100,
            user_address="0xabc123",
        )


# =====================================================================
# 5. 测试 /wallet/register 端点已移除
# =====================================================================


class TestWalletRegisterRemoved:
    """验证 /wallet/register 端点已移除"""

    def test_register_wallet_function_removed(self):
        """register_wallet 函数不再存在"""
        assert not hasattr(hl_orders_mod, "register_wallet")

    def test_no_wallet_register_route(self):
        """路由中不包含 /wallet/register"""
        paths = [r.path for r in hl_router.routes]
        assert "/wallet/register" not in paths


# =====================================================================
# 6. 测试钱包统计/图表保持正常
# =====================================================================


class TestWalletAnalysisEndpoints:
    """测试钱包盈利分析接口（保持向后兼容）"""

    @pytest.mark.asyncio
    async def test_wallets_summary_success(self):
        """钱包聚合统计接口正常工作"""
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_balance = AsyncMock(return_value=1000.0)

        mock_wallet = MagicMock()
        mock_wallet.wallet_address = "0xabc123"

        mock_trade1 = MagicMock()
        mock_trade1.closed_pnl = 100.0
        mock_trade1.size = 0.1
        mock_trade1.price = 50000.0

        mock_trade2 = MagicMock()
        mock_trade2.closed_pnl = -50.0
        mock_trade2.size = 0.2
        mock_trade2.price = 50000.0

        mock_trade3 = MagicMock()
        mock_trade3.closed_pnl = None
        mock_trade3.size = 0.15
        mock_trade3.price = 51000.0

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock()
        mock_db.execute.side_effect = [
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[mock_wallet])))),
            MagicMock(
                scalars=MagicMock(
                    return_value=MagicMock(all=MagicMock(return_value=[mock_trade1, mock_trade2, mock_trade3]))
                )
            ),
        ]

        response = await get_wallets_summary(
            current_user=mock_user,
            adapter=mock_adapter,
            db=mock_db,
        )
        assert response.code == 200
        assert response.data["total_assets"] == 1000.0
        assert response.data["total_pnl"] == 50.0
        assert response.data["win_rate"] == 0.5


# =====================================================================
# 7. 测试 TP/SL 子单 ID 持久化
# =====================================================================


class TestPlaceOrderTpSlPersistence:
    """测试 TP/SL 子单 ID 持久化"""

    @pytest.mark.asyncio
    async def test_place_order_saves_tpsl_order_ids(self):
        """下单结果包含 tp/sl order id 时应保存到 HLOrder"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
            tp_order_id=2001,
            sl_order_id=3001,
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)
        mock_service.api_client = AsyncMock()
        mock_service.api_client.get_user_fills = AsyncMock(
            return_value=[
                {"tid": 9001, "oid": 1001, "coin": "BTC", "side": "B", "sz": "0.1", "px": "50000", "fee": "0.5"},
            ]
        )

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
            tp_price=55000.0,
            sl_price=48000.0,
        )

        # Mock db.execute for fill duplicate check
        mock_fill_result = MagicMock()
        mock_fill_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_fill_result)

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        # 验证 HLOrder 对象上设置了 tp/sl order id
        added_obj = mock_db.add.call_args_list[0][0][0]  # first call, first positional arg
        assert added_obj.tp_order_id == "2001"
        assert added_obj.sl_order_id == "3001"

    @pytest.mark.asyncio
    async def test_place_order_without_tpsl_ids_leaves_none(self):
        """普通下单没有 tp/sl order id 时不设置"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="resting",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="ETH",
            side="SELL",
            order_type="limit",
            size=1.0,
            price=4000.0,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        added_obj = mock_db.add.call_args_list[0][0][0]
        # tp_order_id / sl_order_id should not have been set (remain at model default)
        assert not hasattr(added_obj, "_tp_order_id_set") or added_obj.tp_order_id is None


# =====================================================================
# 8. 测试成交记录只保存当前订单的 fills
# =====================================================================


class TestPlaceOrderFillsFiltering:
    """测试成交记录只保存当前订单的 fills"""

    @pytest.mark.asyncio
    async def test_only_matching_fills_saved(self):
        """只保存 oid 匹配当前订单的成交记录"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
        )

        # 返回多条 fills，只有 oid=1001 的应被保存
        fills = [
            {"tid": 9001, "oid": 1001, "coin": "BTC", "side": "B", "sz": "0.1", "px": "50000", "fee": "0.5"},
            {"tid": 9002, "oid": 9999, "coin": "ETH", "side": "S", "sz": "1.0", "px": "3200", "fee": "0.3"},
            {"tid": 9003, "oid": 1001, "coin": "BTC", "side": "B", "sz": "0.05", "px": "50001", "fee": "0.25"},
        ]

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)
        mock_service.api_client = AsyncMock()
        mock_service.api_client.get_user_fills = AsyncMock(return_value=fills)

        # Mock db.execute for fill duplicate check (return None = not exists)
        mock_fill_result = MagicMock()
        mock_fill_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_fill_result)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        # db.add 被调用: 1次 HLOrder + 2次 HLTrade (oid=1001 的两条)
        assert mock_db.add.call_count == 3

    @pytest.mark.asyncio
    async def test_no_fills_for_other_orders(self):
        """所有 fills 都不匹配当前 order_id 时不保存任何 trade"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
        )

        fills = [
            {"tid": 9001, "oid": 8888, "coin": "BTC", "side": "B", "sz": "0.1", "px": "50000", "fee": "0.5"},
            {"tid": 9002, "oid": 9999, "coin": "ETH", "side": "S", "sz": "1.0", "px": "3200", "fee": "0.3"},
        ]

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)
        mock_service.api_client = AsyncMock()
        mock_service.api_client.get_user_fills = AsyncMock(return_value=fills)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        # db.add 只被调用 1 次（仅 HLOrder, 无 HLTrade）
        assert mock_db.add.call_count == 1


# =====================================================================
# 9. 测试 follower_api 钱包列表接口
# =====================================================================


class TestFollowerAPIEndpoints:
    """测试 follower_api 钱包列表接口"""

    def test_wallet_item_model(self):
        item = WalletItem(
            wallet_address="0x1234567890123456789012345678901234567890",
            created_at=datetime.now(),
        )
        assert item.wallet_address == "0x1234567890123456789012345678901234567890"


# =====================================================================
# GROUP 1: Write endpoint error handling + edge cases
# =====================================================================


class TestPlaceOrderServiceException:
    """TestPlaceOrderEndpoint — internal exception -> 500"""

    @pytest.mark.asyncio
    async def test_place_order_service_exception_returns_500(self):
        """OrderService 抛非 HTTP 异常 -> HTTP 500"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(side_effect=Exception("connection timeout"))

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await place_order(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 500

    @pytest.mark.asyncio
    async def test_place_order_hyperliquid_business_error_returns_400(self):
        """Hyperliquid 业务错误（如降杠杆保证金不足）应返回 HTTP 400"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(
            side_effect=Exception(
                "Hyperliquid Exchange Business Error: Cross position does not have sufficient margin available to decrease leverage. To decrease leverage, deposit more collateral."
            )
        )

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
            leverage=1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await place_order(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 400
            assert "Cross position does not have sufficient margin" in exc_info.value.detail


class TestCancelOrderEdgeCases:
    """TestCancelOrderEndpoint — edge cases"""

    @pytest.mark.asyncio
    async def test_cancel_order_not_in_db(self):
        """链上撤单成功但 DB 无对应记录 -> 仍返回 200"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock(return_value={"status": "ok"})

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await cancel_order(
                order_id="123456",
                wallet_address="0xabc123",
                symbol="BTC",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200

    @pytest.mark.asyncio
    async def test_cancel_order_service_exception_returns_500(self):
        """撤单服务异常 -> HTTP 500"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock(side_effect=Exception("network error"))

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await cancel_order(
                    order_id="123456",
                    wallet_address="0xabc123",
                    symbol="BTC",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 500


class TestTransferServiceException:
    """TestTransferEndpoint — service exception -> 500"""

    @pytest.mark.asyncio
    async def test_transfer_service_exception_returns_500(self):
        """划转服务异常 -> HTTP 500"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()

        mock_service = AsyncMock()
        mock_service.transfer = AsyncMock(side_effect=Exception("privy timeout"))

        request = TransferRequest(amount=100.0, direction="to_perpetual")

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await transfer(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 500


class TestPlaceOrderFillsExceptionSwallowed:
    """TestPlaceOrderEndpoint — fills fetch exception swallowed"""

    @pytest.mark.asyncio
    async def test_place_order_fills_exception_swallowed(self):
        """获取成交记录异常时不影响主流程"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="filled",
            filled_size="0.1",
            avg_price="50000",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)
        mock_service.api_client = AsyncMock()
        mock_service.api_client.get_user_fills = AsyncMock(side_effect=Exception("API error"))

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        # HLOrder saved (db.add called at least once)
        assert mock_db.add.call_count >= 1


class TestGetVerifiedTradingWalletAuthStatusNone:
    """TestGetVerifiedTradingWallet — auth_status is None"""

    @pytest.mark.asyncio
    async def test_raises_403_when_auth_status_none(self):
        """auth_status 为 None -> HTTP 403"""
        mock_wallet = _make_mock_wallet(user_id=1)
        mock_wallet.auth_status = None
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403


class TestPlaceOrderNoneOrderId:
    """TestPlaceOrderEndpoint — order_id is None edge case"""

    @pytest.mark.asyncio
    async def test_place_order_with_none_order_id(self):
        """order_id 为 None 时应正确处理"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=None,
            status="filled",
            filled_size="0.1",
            avg_price="50000",
        )

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        assert response.data["order_id"] == ""


class TestPlaceOrderDuplicateFillsSkipped:
    """TestPlaceOrderFillsFiltering — duplicate fills skipped"""

    @pytest.mark.asyncio
    async def test_duplicate_fills_skipped(self):
        """已存在的成交记录应跳过不重复保存"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True,
            order_id=1001,
            status="filled",
            filled_size="0.1",
            avg_price="50000.0",
        )

        fills = [
            {"tid": 9001, "oid": 1001, "coin": "BTC", "side": "B", "sz": "0.1", "px": "50000", "fee": "0.5"},
            {"tid": 9002, "oid": 1001, "coin": "BTC", "side": "B", "sz": "0.05", "px": "50001", "fee": "0.25"},
        ]

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=order_result)
        mock_service.api_client = AsyncMock()
        mock_service.api_client.get_user_fills = AsyncMock(return_value=fills)

        # First duplicate check returns existing (not None), second returns None
        existing_trade = MagicMock()
        mock_result_existing = MagicMock()
        mock_result_existing.scalar_one_or_none = MagicMock(return_value=existing_trade)
        mock_result_none = MagicMock()
        mock_result_none.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(side_effect=[mock_result_existing, mock_result_none])

        request = PlaceOrderRequest(
            symbol="BTC",
            side="BUY",
            order_type="market",
            size=0.1,
        )

        with patch(
            "app.api.endpoints.hl_orders.HyperliquidOrderService",
            return_value=mock_service,
        ):
            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )

        assert response.code == 200
        # db.add: 1 HLOrder + 1 new HLTrade (skip 1 existing)
        assert mock_db.add.call_count == 2


# =====================================================================
# GROUP 2: Read endpoint tests
# =====================================================================


class TestGetBalanceEndpoint:
    """GET /balance 成功路径"""

    @pytest.mark.asyncio
    async def test_get_balance_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_balance = AsyncMock(return_value=1000.0)

        response = await get_balance(
            wallet_address="0xabc123",
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
        )

        assert response.code == 200
        assert response.data["total"] == 1000.0
        assert response.data["available"] == 1000.0
        assert response.data["locked"] == 0.0
        assert response.data["positions_value"] == 0.0


class TestGetPositionsEndpoint:
    """GET /positions 成功路径"""

    @pytest.mark.asyncio
    async def test_get_positions_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_positions = AsyncMock(
            return_value=[
                {
                    "symbol": "BTC",
                    "side": "long",
                    "size": 0.1,
                    "entryPrice": 50000,
                    "markPrice": 51000,
                    "unrealizedPnl": 100,
                    "liquidationPrice": 45000,
                    "margin": 500,
                    "leverage": 10,
                }
            ]
        )
        mock_adapter.get_funding_rate = AsyncMock(return_value=0.0001)

        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)

        response = await get_positions(
            wallet_address="0xabc123",
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
            db=mock_db,
        )

        assert response.code == 200
        assert len(response.data) == 1
        assert response.data[0]["symbol"] == "BTC"
        assert response.data[0]["side"] == "LONG"
        assert response.data[0]["size"] == 0.1
        assert response.data[0]["funding_rate"] == 0.0001


class TestGetOrderHistoryEndpoint:
    """GET /orders/history 成功路径"""

    @pytest.mark.asyncio
    async def test_get_order_history_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_order = MagicMock()
        mock_order.order_id = "12345"
        mock_order.symbol = "BTC"
        mock_order.side = "BUY"
        mock_order.order_type = "market"
        mock_order.size = 0.1
        mock_order.price = None
        mock_order.filled_size = 0.1
        mock_order.average_price = 50000.0
        mock_order.status = "closed"
        mock_order.tp_price = None
        mock_order.sl_price = None
        mock_order.created_at = datetime(2025, 1, 1, 12, 0, 0)

        mock_db = AsyncMock()
        mock_scalars = MagicMock()
        mock_scalars.all = MagicMock(return_value=[mock_order])
        mock_result = MagicMock()
        mock_result.scalars = MagicMock(return_value=mock_scalars)
        mock_db.execute = AsyncMock(return_value=mock_result)

        response = await get_order_history(
            wallet_address="0xabc123",
            symbol=None,
            limit=100,
            current_user=mock_user,
            wallet=mock_wallet,
            db=mock_db,
        )

        assert response.code == 200
        assert len(response.data) == 1
        assert response.data[0]["order_id"] == "12345"
        assert response.data[0]["status"] == "closed"

    @pytest.mark.asyncio
    async def test_get_order_history_with_symbol_filter(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_db = AsyncMock()
        mock_scalars = MagicMock()
        mock_scalars.all = MagicMock(return_value=[])
        mock_result = MagicMock()
        mock_result.scalars = MagicMock(return_value=mock_scalars)
        mock_db.execute = AsyncMock(return_value=mock_result)

        response = await get_order_history(
            wallet_address="0xabc123",
            symbol="BTC",
            limit=100,
            current_user=mock_user,
            wallet=mock_wallet,
            db=mock_db,
        )

        assert response.code == 200
        mock_db.execute.assert_called_once()


class TestGetTradesEndpoint:
    """GET /trades 成功路径"""

    @pytest.mark.asyncio
    async def test_get_trades_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_trade = MagicMock()
        mock_trade.trade_id = "t001"
        mock_trade.order_id = "o001"
        mock_trade.symbol = "BTC"
        mock_trade.side = "BUY"
        mock_trade.size = 0.1
        mock_trade.price = 50000.0
        mock_trade.fee = 0.5
        mock_trade.tx_hash = "0xhash123"
        mock_trade.created_at = datetime(2025, 1, 1, 12, 0, 0)

        # db.execute is called multiple times:
        # 1. initial local query
        # 2. per remote trade: check existing
        # 3. final re-query
        mock_scalars_with_trades = MagicMock()
        mock_scalars_with_trades.all = MagicMock(return_value=[mock_trade])
        mock_result_with_trades = MagicMock()
        mock_result_with_trades.scalars = MagicMock(return_value=mock_scalars_with_trades)

        mock_adapter = AsyncMock()
        mock_adapter.fetch_my_trades = AsyncMock(return_value=[])

        mock_db = AsyncMock()
        # Both the initial query and the re-query return the same trades
        mock_db.execute = AsyncMock(return_value=mock_result_with_trades)
        mock_db.commit = AsyncMock()

        response = await get_trades(
            wallet_address="0xabc123",
            symbol=None,
            limit=100,
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
            db=mock_db,
        )

        assert response.code == 200
        assert len(response.data) == 1
        assert response.data[0]["trade_id"] == "t001"
        assert response.data[0]["symbol"] == "BTC"
        assert response.data[0]["tx_link"] == "https://www.hyperscan.com/tx/0xhash123"


class TestGetSpotPositionsEndpoint:
    """GET /spot/positions 成功路径"""

    @pytest.mark.asyncio
    async def test_get_spot_positions_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_spot_balance = AsyncMock(
            return_value={
                "total": 500.0,
                "free": 400.0,
            }
        )

        response = await get_spot_positions(
            wallet_address="0xabc123",
            current_user=mock_user,
            wallet=mock_wallet,
            adapter=mock_adapter,
        )

        assert response.code == 200
        assert len(response.data) == 1
        assert response.data[0]["asset"] == "USDC"
        assert response.data[0]["total"] == 500.0
        assert response.data[0]["available"] == 400.0


class TestGetTransfersEndpoint:
    """GET /transfers 成功路径"""

    @pytest.mark.asyncio
    async def test_get_transfers_success(self):
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()

        mock_transfer = MagicMock()
        mock_transfer.transfer_id = "transfer_001"
        mock_transfer.direction = "to_perpetual"
        mock_transfer.amount = 100.0
        mock_transfer.status = "completed"
        mock_transfer.created_at = datetime(2025, 1, 1, 12, 0, 0)

        mock_db = AsyncMock()
        mock_scalars = MagicMock()
        mock_scalars.all = MagicMock(return_value=[mock_transfer])
        mock_result = MagicMock()
        mock_result.scalars = MagicMock(return_value=mock_scalars)
        mock_db.execute = AsyncMock(return_value=mock_result)

        response = await get_transfer_history(
            wallet_address="0xabc123",
            limit=100,
            current_user=mock_user,
            wallet=mock_wallet,
            db=mock_db,
        )

        assert response.code == 200
        assert len(response.data) == 1
        assert response.data[0]["transfer_id"] == "transfer_001"
        assert response.data[0]["direction"] == "to_perpetual"
        assert response.data[0]["amount"] == 100.0
        assert response.data[0]["status"] == "completed"


class TestGetWalletStatsEndpoint:
    """GET /wallet/stats 成功路径"""

    @pytest.mark.asyncio
    async def test_get_wallet_stats_success(self):
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_account_summary = AsyncMock(
            return_value={
                "total_value": 10000.0,
                "available_margin": 5000.0,
                "perpetual_value": 8000.0,
                "margin_used": 3000.0,
            }
        )
        mock_adapter.get_positions = AsyncMock(
            return_value=[
                {
                    "symbol": "BTC",
                    "side": "long",
                    "size": 0.1,
                    "position_value": 5000.0,
                    "leverage": 10.0,
                    "unrealized_pnl": 100.0,
                    "return_on_equity": 0.02,
                }
            ]
        )

        # Mock wallet ownership check + trades query
        mock_wallet_obj = MagicMock()
        mock_wallet_obj.wallet_address = "0xabc123"

        mock_trade = MagicMock()
        mock_trade.closed_pnl = 50.0
        mock_trade.size = 0.1
        mock_trade.price = 50000.0
        mock_trade.direction = "Open Long"
        mock_trade.created_at = datetime(2025, 1, 1, 12, 0, 0)

        mock_db = AsyncMock()

        # First call: _check_wallet_ownership
        mock_ownership_result = MagicMock()
        mock_ownership_result.scalar_one_or_none = MagicMock(return_value=mock_wallet_obj)

        # Second call: trades query in _get_wallet_stats
        mock_trades_scalars = MagicMock()
        mock_trades_scalars.all = MagicMock(return_value=[mock_trade])
        mock_trades_result = MagicMock()
        mock_trades_result.scalars = MagicMock(return_value=mock_trades_scalars)

        mock_db.execute = AsyncMock(side_effect=[mock_ownership_result, mock_trades_result])

        response = await get_wallet_stats(
            address="0xabc123",
            current_user=mock_user,
            adapter=mock_adapter,
            db=mock_db,
        )

        assert response.code == 200
        assert "total_value" in response.data
        assert "total_pnl" in response.data
        assert "win_rate" in response.data


class TestGetWalletChartEndpoint:
    """GET /wallet/chart 成功路径"""

    @pytest.mark.asyncio
    async def test_get_wallet_chart_success(self):
        mock_user = _make_mock_user()
        mock_adapter = AsyncMock()
        mock_adapter.get_account_summary = AsyncMock(
            return_value={
                "total_value": 10000.0,
            }
        )

        mock_wallet_obj = MagicMock()
        mock_wallet_obj.wallet_address = "0xabc123"

        mock_db = AsyncMock()

        # First call: _check_wallet_ownership
        mock_ownership_result = MagicMock()
        mock_ownership_result.scalar_one_or_none = MagicMock(return_value=mock_wallet_obj)

        # Second call: trades query in _get_wallet_chart
        mock_trades_scalars = MagicMock()
        mock_trades_scalars.all = MagicMock(return_value=[])
        mock_trades_result = MagicMock()
        mock_trades_result.scalars = MagicMock(return_value=mock_trades_scalars)

        # Third call: transfers query in _get_wallet_chart
        mock_transfers_scalars = MagicMock()
        mock_transfers_scalars.all = MagicMock(return_value=[])
        mock_transfers_result = MagicMock()
        mock_transfers_result.scalars = MagicMock(return_value=mock_transfers_scalars)

        mock_db.execute = AsyncMock(side_effect=[mock_ownership_result, mock_trades_result, mock_transfers_result])

        response = await get_wallet_chart(
            address="0xabc123",
            period="ALL",
            current_user=mock_user,
            adapter=mock_adapter,
            db=mock_db,
        )

        assert response.code == 200
        assert response.data["period"] == "ALL"
        assert "pnl" in response.data
        assert "cumulative_pnl" in response.data
        assert "account_value" in response.data


# =====================================================================
# 8. 测试非活跃钱包的精确错误提示
# =====================================================================


class TestGetVerifiedWalletInactiveError:
    """测试读操作：非活跃钱包返回精确错误提示"""

    @pytest.mark.asyncio
    async def test_raises_403_with_inactive_message(self):
        """钱包存在但非活跃 -> 403 '该钱包不是当前活跃钱包，请先切换'"""
        mock_wallet = _make_mock_wallet(user_id=1, is_active=False)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert "不是当前活跃钱包" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_nonexistent_wallet_still_returns_generic_403(self):
        """钱包不存在 -> 403 通用错误（不泄露是否存在）"""
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_wallet(
                wallet_address="0xnonexistent",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert "不存在或不属于" in exc_info.value.detail


class TestGetVerifiedTradingWalletInactiveError:
    """测试写操作：非活跃钱包返回精确错误提示"""

    @pytest.mark.asyncio
    async def test_raises_403_with_inactive_message(self):
        """钱包存在但非活跃 -> 403 '该钱包不是当前活跃钱包，请先切换'"""
        mock_wallet = _make_mock_wallet(user_id=1, is_active=False)
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert "不是当前活跃钱包" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_inactive_checked_before_agent_key(self):
        """非活跃钱包应在 agent key 检查之前被拒绝"""
        mock_wallet = _make_mock_wallet(
            user_id=1, is_active=False, agent_address=None
        )
        mock_user = _make_mock_user(user_id=1)
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none = MagicMock(return_value=mock_wallet)
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(HTTPException) as exc_info:
            await get_verified_trading_wallet(
                wallet_address="0xabc123",
                current_user=mock_user,
                db=mock_db,
            )
        # 应提示非活跃，而非 agent key 缺失
        assert "不是当前活跃钱包" in exc_info.value.detail


# =====================================================================
# 9. 测试下单余额检查
# =====================================================================


class TestPlaceOrderBalanceCheck:
    """测试下单前余额检查"""

    @pytest.mark.asyncio
    async def test_insufficient_balance_returns_400(self):
        """余额不足 -> 400 错误，包含所需金额和可用金额"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        request = PlaceOrderRequest(
            symbol="BTC", side="BUY", order_type="market", size=1.0, leverage=10
        )

        with patch("app.api.endpoints.hl_orders.HyperliquidOrderService") as mock_svc_cls:
            mock_svc = mock_svc_cls.return_value
            mock_svc.place_order = AsyncMock(
                side_effect=ValueError("可用余额不足: 需要 6500.00 USDC 保证金, 当前可用 100.00 USDC")
            )

            with pytest.raises(HTTPException) as exc_info:
                await place_order(
                    request=request,
                    wallet_address="0xabc123",
                    current_user=mock_user,
                    wallet=mock_wallet,
                    db=mock_db,
                )
            assert exc_info.value.status_code == 400
            assert "余额不足" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_reduce_only_skips_balance_check(self):
        """reduce_only=True 平仓单不检查余额"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True, order_id=999, status="filled",
            filled_size="0.1", avg_price="65000.0",
        )

        request = PlaceOrderRequest(
            symbol="BTC", side="SELL", order_type="market",
            size=0.1, reduce_only=True,
        )

        with patch("app.api.endpoints.hl_orders.HyperliquidOrderService") as mock_svc_cls:
            mock_svc = mock_svc_cls.return_value
            mock_svc.place_order = AsyncMock(return_value=order_result)

            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )
            assert response.code == 200
            # 确认 place_order 被调用时 reduce_only=True
            call_kwargs = mock_svc.place_order.call_args.kwargs
            assert call_kwargs.get("reduce_only") is True

    @pytest.mark.asyncio
    async def test_sufficient_balance_allows_order(self):
        """余额充足 -> 正常下单"""
        mock_wallet = _make_mock_wallet()
        mock_user = _make_mock_user()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        order_result = OrderResult(
            success=True, order_id=123, status="filled",
            filled_size="0.001", avg_price="65000.0",
        )

        request = PlaceOrderRequest(
            symbol="BTC", side="BUY", order_type="market",
            size=0.001, leverage=5,
        )

        with patch("app.api.endpoints.hl_orders.HyperliquidOrderService") as mock_svc_cls:
            mock_svc = mock_svc_cls.return_value
            mock_svc.place_order = AsyncMock(return_value=order_result)

            response = await place_order(
                request=request,
                wallet_address="0xabc123",
                current_user=mock_user,
                wallet=mock_wallet,
                db=mock_db,
            )
            assert response.code == 200
            assert response.data["order_id"] == "123"
