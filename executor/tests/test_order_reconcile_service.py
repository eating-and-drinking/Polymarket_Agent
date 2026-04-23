"""Tests for executor submitted-order reconciliation."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.services.order_reconcile_service import ExecutorOrderReconcileService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    result.scalars.return_value.all.return_value = value if isinstance(value, list) else [value]
    return result


def _scalars_result(values):
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    return result


@pytest.mark.asyncio
async def test_reconcile_submitted_orders_appends_executed_only_after_match():
    submitted = SimpleNamespace(
        id=1,
        event_id="evt:submitted",
        idempotency_key="idem:submitted",
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        occurred_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        payload={"order_id": "ord_001", "token_id": "tok_1", "side": "BUY", "price": 0.99, "size": 2.0},
    )
    task = SimpleNamespace(execution_task_id="uk_task_001", execution_account_id="uk_acc_001")
    account = SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-1"}})
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result([submitted]),
            _scalar_result([]),
            _scalar_result(task),
            _scalar_result(account),
            _scalars_result([]),
        ]
    )
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.get_order = AsyncMock(return_value={"status": "MATCHED", "size_matched": "2", "market": "mkt", "outcome": "Yes"})
    service = ExecutorOrderReconcileService(db=db, event_service=event_service, provider=provider)

    payload = await service.reconcile_submitted_orders(limit=20)

    assert payload == {"reconciled": 1}
    provider.get_order.assert_awaited_once()
    event_service.append_event.assert_awaited_once()
    appended = event_service.append_event.await_args.args[0]
    assert appended["event_type"] == "copy_trade.executed"
    assert appended["payload"]["order_id"] == "ord_001"
    assert appended["payload"]["order_status"] == "MATCHED"


@pytest.mark.asyncio
async def test_reconcile_submitted_orders_skips_unmatched_orders():
    submitted = SimpleNamespace(
        id=1,
        event_id="evt:submitted",
        idempotency_key="idem:submitted",
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        occurred_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        payload={"order_id": "ord_001"},
    )
    task = SimpleNamespace(execution_task_id="uk_task_001", execution_account_id="uk_acc_001")
    account = SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-1"}})
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result([submitted]),
            _scalar_result([]),
            _scalar_result(task),
            _scalar_result(account),
            _scalars_result([]),
        ]
    )
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.get_order = AsyncMock(return_value={"status": "LIVE"})
    service = ExecutorOrderReconcileService(db=db, event_service=event_service, provider=provider)

    payload = await service.reconcile_submitted_orders(limit=20)

    assert payload == {"reconciled": 0}
    event_service.append_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_submitted_orders_paginates_past_old_unmatched_events():
    older_unmatched_a = SimpleNamespace(
        id=1,
        event_id="evt:submitted:1",
        idempotency_key="idem:submitted:1",
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        occurred_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        payload={"order_id": "ord_old_1"},
    )
    older_unmatched_b = SimpleNamespace(
        id=2,
        event_id="evt:submitted:2",
        idempotency_key="idem:submitted:2",
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        occurred_at=datetime(2026, 4, 22, 10, 1, tzinfo=UTC),
        payload={"order_id": "ord_old_2"},
    )
    newer_matched = SimpleNamespace(
        id=3,
        event_id="evt:submitted:3",
        idempotency_key="idem:submitted:3",
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        occurred_at=datetime(2026, 4, 22, 10, 2, tzinfo=UTC),
        payload={"order_id": "ord_new"},
    )
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalars_result([older_unmatched_a, older_unmatched_b]),
            _scalars_result([newer_matched]),
            _scalars_result([]),
        ]
    )
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.get_order = AsyncMock(
        side_effect=[
            {"status": "LIVE"},
            {"status": "LIVE"},
            {"status": "MATCHED", "size_matched": "2", "market": "mkt", "outcome": "Yes"},
        ]
    )
    service = ExecutorOrderReconcileService(db=db, event_service=event_service, provider=provider)
    service._has_confirmed_execution = AsyncMock(return_value=False)
    service._load_task_and_account = AsyncMock(
        return_value=(
            SimpleNamespace(execution_task_id="uk_task_001", execution_account_id="uk_acc_001"),
            SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-1"}}),
        )
    )

    payload = await service.reconcile_submitted_orders(limit=2)

    assert payload == {"reconciled": 1}
    assert provider.get_order.await_count == 3
    event_service.append_event.assert_awaited_once()
    appended = event_service.append_event.await_args.args[0]
    assert appended["payload"]["order_id"] == "ord_new"
