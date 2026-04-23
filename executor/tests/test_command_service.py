"""Tests for executor command service and event emission."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.errors import ExecutorTaskConflictError, ExecutorTaskNotFoundError
from executor.schemas.order import ExecutorOrderSubmitRequest
from executor.schemas.task import ExecutorTaskCommandRequest, ExecutorTaskDecommissionRequest
from executor.services.command_service import ExecutorCommandService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


@pytest.mark.asyncio
async def test_command_service_emits_events_for_all_command_types():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.submit_order = AsyncMock(
        return_value={
            "order_id": "ord_001",
            "tx_hash": "0xabc",
            "executed_price": 0.41,
            "executed_size": 12.5,
        }
    )
    provider.get_order = AsyncMock(return_value={"status": "MATCHED", "size_matched": "12.5"})
    service = ExecutorCommandService(event_service=event_service, provider=provider)

    await service.start_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-start-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )
    await service.stop_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-stop-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )
    await service.decommission_task(
        "uk_task_001",
        ExecutorTaskDecommissionRequest(
            idempotency_key="kelly-task-decommission-301-v1",
            user_id=42,
            kelly_task_id=301,
            close_positions_requested=True,
        ),
    )
    await service.submit_order(
        "uk_task_001",
        ExecutorOrderSubmitRequest(
            idempotency_key="kelly-order-301-001",
            user_id=42,
            kelly_task_id=301,
            source="PORTFOLIO_POSITION(889)",
            order={
                "token_id": "123456",
                "side": "SELL",
                "price": 0.41,
                "size": 12.5,
                "market_id": "mkt_001",
                "condition_id": "cond_001",
                "outcome": "YES",
            },
        ),
    )

    assert event_service.append_event.await_count == 6

    start_payload = event_service.append_event.await_args_list[0].args[0]
    stop_payload = event_service.append_event.await_args_list[1].args[0]
    decommission_payload = event_service.append_event.await_args_list[2].args[0]
    queued_payload = event_service.append_event.await_args_list[3].args[0]
    submitted_payload = event_service.append_event.await_args_list[4].args[0]
    executed_payload = event_service.append_event.await_args_list[5].args[0]

    assert start_payload["event_type"] == "execution_task.accepted"
    assert start_payload["event_status"] == "accepted"
    assert stop_payload["event_type"] == "execution_task.paused"
    assert stop_payload["event_status"] == "paused"
    assert decommission_payload["event_type"] == "execution_task.terminated"
    assert decommission_payload["event_status"] == "terminated"
    assert queued_payload["event_type"] == "copy_trade.queued"
    assert queued_payload["event_status"] == "pending"
    assert queued_payload["payload"]["source"] == "PORTFOLIO_POSITION(889)"
    assert submitted_payload["event_type"] == "copy_trade.submitted"
    assert submitted_payload["event_status"] == "submitted"
    assert executed_payload["event_type"] == "copy_trade.executed"
    assert executed_payload["event_status"] == "completed"


@pytest.mark.asyncio
async def test_start_and_stop_task_use_runtime_manager():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    runtime_manager = MagicMock()
    runtime_manager.start_task = AsyncMock()
    runtime_manager.stop_task = AsyncMock()
    service = ExecutorCommandService(
        event_service=event_service,
        runtime_manager=runtime_manager,
    )

    await service.start_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-start-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )
    await service.stop_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-stop-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )

    runtime_manager.start_task.assert_awaited_once_with("uk_task_001")
    runtime_manager.stop_task.assert_awaited_once_with("uk_task_001")


@pytest.mark.asyncio
async def test_submit_order_uses_provider_and_emits_submitted_and_executed_events():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.submit_order = AsyncMock(
        return_value={
            "order_id": "ord_001",
            "tx_hash": "0xabc",
            "executed_price": 0.41,
            "executed_size": 12.5,
        }
    )
    provider.get_order = AsyncMock(return_value={"status": "MATCHED", "size_matched": "12.5"})
    service = ExecutorCommandService(
        event_service=event_service,
        provider=provider,
    )

    await service.submit_order(
        "uk_task_001",
        ExecutorOrderSubmitRequest(
            idempotency_key="kelly-order-301-001",
            user_id=42,
            kelly_task_id=301,
            source="PORTFOLIO_POSITION(889)",
            order={
                "token_id": "123456",
                "side": "SELL",
                "price": 0.41,
                "size": 12.5,
                "market_id": "mkt_001",
                "condition_id": "cond_001",
                "outcome": "YES",
            },
        ),
    )

    provider.submit_order.assert_awaited_once()
    assert event_service.append_event.await_count == 3
    queued_payload = event_service.append_event.await_args_list[0].args[0]
    submitted_payload = event_service.append_event.await_args_list[1].args[0]
    executed_payload = event_service.append_event.await_args_list[2].args[0]

    assert queued_payload["event_type"] == "copy_trade.queued"
    assert submitted_payload["event_type"] == "copy_trade.submitted"
    assert submitted_payload["payload"]["order_id"] == "ord_001"
    assert executed_payload["event_type"] == "copy_trade.executed"
    assert executed_payload["payload"]["tx_hash"] == "0xabc"
    provider.get_order.assert_awaited_once()


@pytest.mark.asyncio
async def test_submit_order_with_db_loads_task_and_account_snapshot_for_provider():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.submit_order = AsyncMock(
        return_value={
            "order_id": "ord_001",
            "tx_hash": "0xabc",
            "executed_price": 0.41,
            "executed_size": 12.5,
        }
    )
    provider.get_order = AsyncMock(return_value={"status": "MATCHED", "size_matched": "12.5"})
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
    )
    account = SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-wallet-42"}})
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(account), _scalar_result(None)])
    service = ExecutorCommandService(
        db=db,
        event_service=event_service,
        provider=provider,
    )

    await service.submit_order(
        "uk_task_001",
        ExecutorOrderSubmitRequest(
            idempotency_key="kelly-order-301-001",
            user_id=42,
            kelly_task_id=301,
            source="PORTFOLIO_POSITION(889)",
            order={
                "token_id": "123456",
                "side": "SELL",
                "price": 0.41,
                "size": 12.5,
                "market_id": "mkt_001",
                "condition_id": "cond_001",
                "outcome": "YES",
            },
        ),
    )

    provider.submit_order.assert_awaited_once()
    provider.get_order.assert_awaited_once()
    _, provider_payload = provider.submit_order.await_args.args[:2]
    provider_account_snapshot = provider.submit_order.await_args.kwargs["account_snapshot"]
    assert provider_payload["order"]["token_id"] == "123456"
    assert provider_account_snapshot["account"]["privy_wallet_id"] == "privy-wallet-42"


@pytest.mark.asyncio
async def test_start_stop_and_decommission_update_task_execution_state_in_db():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.submit_order = AsyncMock()
    provider.get_order = AsyncMock()
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        execution_status="synced",
        tombstoned_at=None,
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = ExecutorCommandService(
        db=db,
        event_service=event_service,
        provider=provider,
    )

    await service.start_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-start-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )
    assert task.execution_status == "active"

    await service.stop_task(
        "uk_task_001",
        ExecutorTaskCommandRequest(
            idempotency_key="kelly-task-stop-301-v1",
            user_id=42,
            kelly_task_id=301,
        ),
    )
    assert task.execution_status == "paused"

    await service.decommission_task(
        "uk_task_001",
        ExecutorTaskDecommissionRequest(
            idempotency_key="kelly-task-decommission-301-v1",
            user_id=42,
            kelly_task_id=301,
            close_positions_requested=True,
        ),
    )
    assert task.execution_status == "terminated"
    assert task.tombstoned_at is not None
    assert db.commit.await_count >= 3


@pytest.mark.asyncio
async def test_start_task_raises_not_found_when_db_has_no_task():
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    service = ExecutorCommandService(db=db, event_service=MagicMock(), provider=MagicMock())

    with pytest.raises(ExecutorTaskNotFoundError):
        await service.start_task(
            "uk_task_missing",
            ExecutorTaskCommandRequest(
                idempotency_key="kelly-task-start-missing",
                user_id=42,
                kelly_task_id=301,
            ),
        )


@pytest.mark.asyncio
async def test_submit_order_raises_conflict_when_task_is_terminated():
    event_service = MagicMock()
    provider = MagicMock()
    provider.get_order = AsyncMock()
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        execution_status="terminated",
        tombstoned_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
    )
    account = SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-wallet-42"}})
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(account), _scalar_result(None)])
    service = ExecutorCommandService(
        db=db,
        event_service=event_service,
        provider=provider,
    )

    with pytest.raises(ExecutorTaskConflictError):
        await service.submit_order(
            "uk_task_001",
            ExecutorOrderSubmitRequest(
                idempotency_key="kelly-order-conflict",
                user_id=42,
                kelly_task_id=301,
                source="PORTFOLIO_POSITION(889)",
                order={
                    "token_id": "123456",
                    "side": "SELL",
                    "price": 0.41,
                    "size": 12.5,
                    "market_id": "mkt_001",
                    "condition_id": "cond_001",
                    "outcome": "YES",
                },
            ),
        )


@pytest.mark.asyncio
async def test_submit_order_short_circuits_provider_when_submission_was_already_recorded():
    event_service = MagicMock()
    event_service.append_event = AsyncMock()
    provider = MagicMock()
    provider.submit_order = AsyncMock()
    provider.get_order = AsyncMock()
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        execution_status="synced",
        tombstoned_at=None,
    )
    account = SimpleNamespace(account_snapshot={"account": {"privy_wallet_id": "privy-wallet-42"}})
    existing_submitted = SimpleNamespace(id=1, idempotency_key="kelly-order-301-001:submitted")
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(account),
            _scalar_result(existing_submitted),
        ]
    )
    service = ExecutorCommandService(
        db=db,
        event_service=event_service,
        provider=provider,
    )

    payload = await service.submit_order(
        "uk_task_001",
        ExecutorOrderSubmitRequest(
            idempotency_key="kelly-order-301-001",
            user_id=42,
            kelly_task_id=301,
            source="PORTFOLIO_POSITION(889)",
            order={
                "token_id": "123456",
                "side": "SELL",
                "price": 0.41,
                "size": 12.5,
                "market_id": "mkt_001",
                "condition_id": "cond_001",
                "outcome": "YES",
            },
        ),
    )

    assert payload.idempotent_replay is True
    provider.submit_order.assert_not_awaited()
    provider.get_order.assert_not_awaited()
    event_service.append_event.assert_not_awaited()
