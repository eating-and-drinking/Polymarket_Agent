import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.execution.order import KellyOrderExecutionService
from app.kelly.services.execution.replay import KellyReplayAuditService
from app.kelly.services.execution.trade import KellyTradeExecutionAuditService
from app.kelly.services.runtime.events import KellyRuntimeEventService
from app.kelly.services.runtime.pulse import KellyCopyTaskRuntimeService


@pytest.mark.asyncio
async def test_runtime_event_service_delegates_to_wallet_service():
    wallet_service = MagicMock()
    wallet_service.record_copy_task_event = AsyncMock(return_value={"ok": True})
    service = KellyRuntimeEventService(wallet_service=wallet_service)

    payload = await service.record(77, event_type="copy_task.started", event_status="running", payload={"foo": "bar"})

    assert payload == {"ok": True}
    wallet_service.record_copy_task_event.assert_awaited_once_with(
        77,
        event_type="copy_task.started",
        event_status="running",
        payload={"foo": "bar"},
    )


@pytest.mark.asyncio
async def test_trade_execution_audit_service_records_executed_event():
    event_service = MagicMock()
    event_service.record = AsyncMock(return_value={"task_id": 77})
    service = KellyTradeExecutionAuditService(event_service=event_service)

    payload = await service.record_trade_executed(77, order_id="ord-1")

    assert payload == {"task_id": 77}
    event_service.record.assert_awaited_once_with(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1"},
    )


@pytest.mark.asyncio
async def test_replay_audit_service_records_replay_event():
    event_service = MagicMock()
    event_service.record = AsyncMock(return_value={"task_id": 77})
    service = KellyReplayAuditService(event_service=event_service)

    payload = await service.record_replay_completed(77, payload={"source": "manual"})

    assert payload == {"task_id": 77}
    event_service.record.assert_awaited_once_with(
        77,
        event_type="copy_trade.replayed",
        event_status="completed",
        payload={"source": "manual"},
    )


@pytest.mark.asyncio
async def test_copy_task_runtime_service_bootstraps_and_tracks_live_task():
    event_service = MagicMock()
    event_service.record = AsyncMock(return_value={"task_id": 77})
    replay_service = MagicMock()
    replay_service.record_replay_completed = AsyncMock(return_value={"task_id": 77})
    service = KellyCopyTaskRuntimeService(
        event_service=event_service,
        replay_audit_service=replay_service,
    )

    scheduled = service.start_task(77)
    assert scheduled is True

    await asyncio.sleep(0)

    event_service.record.assert_awaited_once_with(
        77,
        event_type="copy_task.runner_bootstrapped",
        event_status="running",
        payload={"task_id": 77},
    )
    replay_service.record_replay_completed.assert_awaited_once_with(
        77,
        payload={"phase": "bootstrap"},
    )
    assert service.is_task_active(77) is True

    stopped = await service.stop_task(77)
    assert stopped is True
    assert service.is_task_active(77) is False


@pytest.mark.asyncio
async def test_order_execution_service_executes_real_order_and_records_audit():
    wallet_service = MagicMock()
    wallet_service.execute_order = AsyncMock(return_value={"orderID": "ord-1", "transaction_hash": "0xabc"})
    audit_service = MagicMock()
    audit_service.record_trade_executed = AsyncMock(return_value={"task_id": 77})
    service = KellyOrderExecutionService(wallet_service=wallet_service, audit_service=audit_service)

    payload = await service.execute_task_order(
        77,
        polymarket_account_id=12,
        token_id="123",
        price=0.62,
        size=10,
        side="BUY",
        market="Trump Election 2028",
        outcome="YES",
        source="COPY_TASK(TheOG)",
    )

    assert payload["orderID"] == "ord-1"
    wallet_service.execute_order.assert_awaited_once_with(
        12,
        token_id="123",
        price=0.62,
        size=10,
        side="BUY",
    )
    audit_service.record_trade_executed.assert_awaited_once()


@pytest.mark.asyncio
async def test_copy_task_runtime_service_processes_queued_order_requests():
    event_service = MagicMock()
    event_service.record = AsyncMock(return_value={"task_id": 77})
    replay_service = MagicMock()
    replay_service.record_replay_completed = AsyncMock(return_value={"task_id": 77})
    order_execution_service = MagicMock()
    order_execution_service.execute_task_order = AsyncMock(return_value={"orderID": "ord-1"})
    order_execution_service.record_task_order_failure = AsyncMock(return_value={"task_id": 77})
    async def _idle() -> None:
        await asyncio.sleep(0.05)

    service = KellyCopyTaskRuntimeService(
        event_service=event_service,
        replay_audit_service=replay_service,
        order_execution_service=order_execution_service,
        sleep_factory=_idle,
    )

    started = service.start_task(77)
    assert started is True
    await asyncio.sleep(0)

    submitted = await service.submit_order_request(
        77,
        {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
            "market": "Trump Election 2028",
            "outcome": "YES",
            "source": "COPY_TASK(TheOG)",
        },
    )
    assert submitted is True

    await asyncio.sleep(0.2)

    order_execution_service.execute_task_order.assert_awaited_once_with(
        77,
        polymarket_account_id=12,
        token_id="123",
        price=0.62,
        size=10.0,
        side="BUY",
        market="Trump Election 2028",
        outcome="YES",
        source="COPY_TASK(TheOG)",
    )
    await service.stop_task(77)


@pytest.mark.asyncio
async def test_copy_task_runtime_service_records_failed_order_request_execution():
    event_service = MagicMock()
    event_service.record = AsyncMock(return_value={"task_id": 77})
    replay_service = MagicMock()
    replay_service.record_replay_completed = AsyncMock(return_value={"task_id": 77})
    order_execution_service = MagicMock()
    order_execution_service.execute_task_order = AsyncMock(side_effect=ValueError("order failed"))
    order_execution_service.record_task_order_failure = AsyncMock(return_value={"task_id": 77})

    async def _idle() -> None:
        await asyncio.sleep(0.05)

    service = KellyCopyTaskRuntimeService(
        event_service=event_service,
        replay_audit_service=replay_service,
        order_execution_service=order_execution_service,
        sleep_factory=_idle,
    )

    assert service.start_task(77) is True
    await asyncio.sleep(0)

    submitted = await service.submit_order_request(
        77,
        {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
            "market": "Trump Election 2028",
            "outcome": "YES",
            "source": "COPY_TASK(TheOG)",
        },
    )
    assert submitted is True

    await asyncio.sleep(0.2)

    order_execution_service.execute_task_order.assert_awaited_once()
    order_execution_service.record_task_order_failure.assert_awaited_once()
    await service.stop_task(77)
