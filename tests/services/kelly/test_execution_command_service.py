"""Tests for Kelly execution command service."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.execution.commands import KellyExecutionCommandService


def _task(**overrides):
    data = {
        "id": 77,
        "user_id": 42,
        "task_status": "draft",
        "execution_task_id": "uk_task_001",
        "execution_account_id": "uk_acc_001",
        "updated_at": datetime(2026, 4, 22, 10, 10, tzinfo=UTC),
        "created_at": datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_execution_command_service_routes_start_stop_order_and_decommission():
    uk_client = MagicMock()
    uk_client.start_task = AsyncMock(return_value={"accepted": True, "execution_status": "accepted"})
    uk_client.stop_task = AsyncMock(return_value={"accepted": True, "execution_status": "paused"})
    uk_client.decommission_task = AsyncMock(return_value={"accepted": True, "execution_status": "terminated"})
    uk_client.submit_order = AsyncMock(return_value={"accepted": True, "execution_status": "accepted"})
    service = KellyExecutionCommandService(uk_client=uk_client)

    task = _task()

    await service.start_task(task=task, user_id=42)
    await service.stop_task(task=task, user_id=42)
    await service.decommission_task(task=task, user_id=42, close_positions_requested=False)
    await service.submit_order(
        task=task,
        user_id=42,
        order_payload={
            "token_id": "tok-1",
            "side": "BUY",
            "price": 0.42,
            "size": 5,
            "source": "COPY_TASK(0xabc123)",
        },
    )

    uk_client.start_task.assert_awaited_once()
    uk_client.stop_task.assert_awaited_once()
    uk_client.decommission_task.assert_awaited_once()
    uk_client.submit_order.assert_awaited_once()

    start_execution_task_id, start_payload = uk_client.start_task.await_args.args
    assert start_execution_task_id == "uk_task_001"
    assert start_payload["user_id"] == 42
    assert start_payload["kelly_task_id"] == 77
    assert start_payload["idempotency_key"]

    order_execution_task_id, order_payload = uk_client.submit_order.await_args.args
    assert order_execution_task_id == "uk_task_001"
    assert order_payload["source"] == "COPY_TASK(0xabc123)"
    assert order_payload["order"]["token_id"] == "tok-1"
    assert order_payload["idempotency_key"]
