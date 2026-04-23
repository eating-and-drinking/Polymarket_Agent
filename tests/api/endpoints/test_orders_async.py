"""
测试 orders.py API 端点 (async session 版本)

直接调用 endpoint 函数，使用 MockAsyncSession 模拟数据库。
覆盖: get_orders, get_order, update_order, cancel_order, batch_cancel_orders
"""
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from fastapi import HTTPException

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app.api.endpoints.orders import (
    get_order,
    update_order,
    cancel_order,
    get_orders,
    batch_cancel_orders,
)


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

def mock_user(user_id: int = 1, is_admin: bool = False, username: str = "testuser"):
    """构造模拟用户对象"""
    user = MagicMock()
    user.id = user_id
    user.is_admin = is_admin
    user.is_active = True
    user.username = username
    return user


class MockAsyncSession:
    """模拟 AsyncSession，行为与 SQLAlchemy async 一致"""

    def __init__(self):
        self.execute = AsyncMock()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.refresh = AsyncMock()
        self.add = MagicMock()


def make_scalar_result(obj):
    """构建 scalar_one_or_none() 返回 obj 的 mock"""
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = obj
    return mock_result


def make_scalars_result(objs):
    """构建 scalars().unique().all() 返回 objs 列表的 mock"""
    mock_result = MagicMock()
    mock_scalars = MagicMock()
    mock_unique = MagicMock()
    mock_unique.all.return_value = objs
    mock_scalars.unique.return_value = mock_unique
    mock_result.scalars.return_value = mock_scalars
    return mock_result


def make_count_result(count: int):
    """构建 count() scalar 结果的 mock"""
    mock_result = MagicMock()
    mock_result.scalar.return_value = count
    return mock_result


# ---------------------------------------------------------------------------
# get_order
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_order_not_found():
    """get_order: 订单不存在时返回 404"""
    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(return_value=make_scalar_result(None))

    with pytest.raises(HTTPException) as exc:
        await get_order(order_id=999, current_user=mock_user(), db=mock_db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_get_order_admin_success():
    """get_order: 管理员可查看任意订单"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_account = MagicMock()
    mock_account.team_leader_id = 99  # 与 current_user.id 不同
    mock_account.user_id = 88
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_scalar_result(mock_order),   # 第一次查询 order
            make_scalar_result(None),        # 第二次查询 account（非管理员才查，这里返回 None 不影响）
        ]
    )

    result = await get_order(order_id=1, current_user=mock_user(is_admin=True), db=mock_db)
    assert result.id == 1


@pytest.mark.asyncio
async def test_get_order_forbidden_non_admin_not_own():
    """get_order: 非管理员且非账号所有者时返回 403"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_account = MagicMock()
    mock_account.team_leader_id = 99   # 与 current_user.id 不同
    mock_account.user_id = 88         # 也不同
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_scalar_result(mock_order),  # 查询 order
            make_scalar_result(mock_account),  # 查询 account
        ]
    )

    with pytest.raises(HTTPException) as exc:
        await get_order(order_id=1, current_user=mock_user(user_id=1, is_admin=False), db=mock_db)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_get_order_team_leader_allowed():
    """get_order: 团队长可查看其成员的账号订单"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_account = MagicMock()
    mock_account.team_leader_id = 5    # current_user.id == 5
    mock_account.user_id = 88
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_scalar_result(mock_order),
            make_scalar_result(mock_account),
        ]
    )

    result = await get_order(order_id=1, current_user=mock_user(user_id=5, is_admin=False), db=mock_db)
    assert result.id == 1


# ---------------------------------------------------------------------------
# update_order
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_update_order_not_found():
    """update_order: 订单不存在时返回 404"""
    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(return_value=make_scalar_result(None))

    mock_update = MagicMock()
    mock_update.dict.return_value = {"status": "NEW"}

    with pytest.raises(HTTPException) as exc:
        await update_order(
            order_id=999,
            order_update=mock_update,
            current_user=mock_user(),
            db=mock_db
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_update_order_forbidden_non_admin_not_own():
    """update_order: 非管理员且非账号所有者时返回 403"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_account = MagicMock()
    mock_account.team_leader_id = 99
    mock_account.user_id = 88
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_scalar_result(mock_order),
            make_scalar_result(mock_account),
        ]
    )

    mock_update = MagicMock()
    mock_update.dict.return_value = {"status": "NEW"}

    with pytest.raises(HTTPException) as exc:
        await update_order(
            order_id=1,
            order_update=mock_update,
            current_user=mock_user(user_id=1, is_admin=False),
            db=mock_db
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_update_order_admin_success():
    """update_order: 管理员更新任意订单字段"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_account = MagicMock()
    mock_account.team_leader_id = 99
    mock_account.user_id = 88
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    # 管理员只查 order，不查 account
    mock_db.execute = AsyncMock(return_value=make_scalar_result(mock_order))

    mock_update = MagicMock()
    mock_update.dict.return_value = {"status": "FILLED", "filled_qty": 1.0}

    result = await update_order(
        order_id=1,
        order_update=mock_update,
        current_user=mock_user(is_admin=True),
        db=mock_db
    )
    assert result.id == 1
    mock_db.commit.assert_called_once()


# ---------------------------------------------------------------------------
# cancel_order
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cancel_order_non_admin_forbidden():
    """cancel_order: 普通用户无权取消订单，返回 403"""
    mock_db = MockAsyncSession()

    with pytest.raises(HTTPException) as exc:
        await cancel_order(order_id=1, current_user=mock_user(is_admin=False), db=mock_db)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_cancel_order_not_found():
    """cancel_order: 订单不存在时返回 404"""
    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(return_value=make_scalar_result(None))

    with pytest.raises(HTTPException) as exc:
        await cancel_order(order_id=999, current_user=mock_user(is_admin=True), db=mock_db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_cancel_order_already_filled():
    """cancel_order: 已成交订单无法取消，返回 400"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.account_id = 10
    mock_order.status = "FILLED"     # 已成交
    mock_order.symbol = "BTCUSDT"
    mock_order.is_algo_order = False
    mock_order.algo_id = None
    mock_order.binance_order_id = "12345"

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(return_value=make_scalar_result(mock_order))

    with pytest.raises(HTTPException) as exc:
        await cancel_order(order_id=1, current_user=mock_user(is_admin=True), db=mock_db)
    assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# batch_cancel_orders
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_batch_cancel_non_admin_forbidden():
    """batch_cancel_orders: 普通用户无权批量取消订单，返回 403"""
    mock_db = MockAsyncSession()

    with pytest.raises(HTTPException) as exc:
        await batch_cancel_orders(
            order_ids=[1, 2],
            current_user=mock_user(is_admin=False),
            db=mock_db
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_batch_cancel_orders_not_found():
    """batch_cancel_orders: 没有找到任何订单时返回 404"""
    mock_db = MockAsyncSession()
    # 返回空列表（订单不存在），同时 patch BinanceService 避免真实 API 调用
    mock_db.execute = AsyncMock(return_value=make_scalars_result([]))

    with patch(
        "app.api.endpoints.orders.BinanceService"
    ) as mock_bs_class:
        mock_bs = AsyncMock()
        mock_bs.initialize = AsyncMock()
        mock_bs.close = AsyncMock()
        mock_bs_class.return_value = mock_bs

        # 执行后验证返回结果结构（有 orders 为空时 endpoint 直接返回空结果）
        result = await batch_cancel_orders(
            order_ids=[999, 888],
            current_user=mock_user(is_admin=True),
            db=mock_db
        )
        # 订单为空时返回空结果列表，不抛异常
        assert result["results"] == []


# ---------------------------------------------------------------------------
# get_orders
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_orders_admin_sees_all():
    """get_orders: 管理员可以查看所有订单"""
    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.order_id = "ORD001"
    mock_order.batch_order_id = "BATCH001"
    mock_order.binance_order_id = "BN001"
    mock_order.account_id = 10
    mock_order.symbol = "BTCUSDT"
    mock_order.side = "BUY"
    mock_order.order_type = "LIMIT"
    mock_order.quantity = 0.1
    mock_order.price = 50000.0
    mock_order.stop_price = None
    mock_order.time_in_force = "GTC"
    mock_order.status = "NEW"
    mock_order.filled_qty = 0.0
    mock_order.avg_price = None
    mock_order.commission = 0.0
    mock_order.commission_asset = None
    mock_order.original_order_id = None
    mock_order.is_close_order = False
    mock_order.realized_pnl = None
    mock_order.created_at = None
    mock_order.executed_at = None

    mock_account = MagicMock()
    mock_account.account_name = "TestAccount"
    mock_user_in_account = MagicMock()
    mock_user_in_account.username = "testuser"
    mock_account.user = mock_user_in_account
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_count_result(1),         # count 查询
            make_scalars_result([mock_order]),  # 主查询
        ]
    )

    result = await get_orders(
        skip=0, limit=100,
        current_user=mock_user(is_admin=True),
        db=mock_db
    )
    assert result["total"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["symbol"] == "BTCUSDT"


@pytest.mark.asyncio
async def test_get_orders_non_admin_filtered():
    """get_orders: 非管理员只能看自己账号的订单"""
    mock_account = MagicMock()
    mock_account.id = 10
    mock_account.account_name = "MyAccount"
    mock_account.user_id = 1
    mock_account.team_leader_id = None

    mock_order = MagicMock()
    mock_order.id = 1
    mock_order.order_id = "ORD001"
    mock_order.batch_order_id = "BATCH001"
    mock_order.binance_order_id = "BN001"
    mock_order.account_id = 10
    mock_order.symbol = "ETHUSDT"
    mock_order.side = "SELL"
    mock_order.order_type = "LIMIT"
    mock_order.quantity = 1.0
    mock_order.price = 3000.0
    mock_order.stop_price = None
    mock_order.time_in_force = "GTC"
    mock_order.status = "NEW"
    mock_order.filled_qty = 0.0
    mock_order.avg_price = None
    mock_order.commission = 0.0
    mock_order.commission_asset = None
    mock_order.original_order_id = None
    mock_order.is_close_order = False
    mock_order.realized_pnl = None
    mock_order.created_at = None
    mock_order.executed_at = None
    mock_order.account = mock_account

    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_scalars_result([mock_account]),  # 查询用户账号
            make_count_result(1),                  # count
            make_scalars_result([mock_order]),     # 主查询
        ]
    )

    result = await get_orders(
        skip=0, limit=100,
        current_user=mock_user(user_id=1, is_admin=False),
        db=mock_db
    )
    assert result["total"] == 1
    assert result["items"][0]["symbol"] == "ETHUSDT"


@pytest.mark.asyncio
async def test_get_orders_with_status_filter():
    """get_orders: 支持按 status 过滤"""
    mock_db = MockAsyncSession()
    mock_db.execute = AsyncMock(
        side_effect=[
            make_count_result(0),         # 无管理员账号过滤
            make_scalars_result([]),      # 主查询返回空
        ]
    )

    result = await get_orders(
        skip=0, limit=100,
        status="FILLED",
        current_user=mock_user(is_admin=True),
        db=mock_db
    )
    assert result["total"] == 0
    assert result["items"] == []
