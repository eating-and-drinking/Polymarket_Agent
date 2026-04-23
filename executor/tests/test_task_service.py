"""Tests for executor task sync service."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.schemas.task import ExecutorTaskSyncRequest
from executor.services.task_service import ExecutorTaskService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _request(**overrides):
    data = {
        "idempotency_key": "kelly-task-sync-42-301-v2",
        "user_id": 42,
        "kelly_task_id": 301,
        "execution_account_id": "uk_acc_001",
        "target_type": "wallet",
        "target_id": "0xsource_wallet",
        "task_status": "draft",
        "config_snapshot": {"copy_mode": "fixed_amount", "min_per_trade": 1},
    }
    data.update(overrides)
    return ExecutorTaskSyncRequest(**data)


@pytest.mark.asyncio
async def test_sync_task_creates_new_executor_task_mapping():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    service = ExecutorTaskService(db=db)

    payload = await service.sync_task(_request())

    assert payload.execution_status == "synced"
    assert payload.execution_task_id.startswith("uk_task_")
    db.add.assert_called_once()
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_task_updates_existing_executor_task_mapping():
    existing = SimpleNamespace(
        id=1,
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_existing",
        target_type="wallet",
        target_id="0xsource_wallet",
        task_status="running",
        execution_status="active",
        config_snapshot={"copy_mode": "old"},
        last_event_id="evt-old",
        last_event_type="execution_task.active",
        last_event_at=None,
        last_error_code="err-old",
        last_error_message="old error",
        tombstoned_at=None,
        updated_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        created_at=datetime(2026, 4, 22, 9, 0, tzinfo=UTC),
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(existing))
    service = ExecutorTaskService(db=db)

    payload = await service.sync_task(_request(task_status="stopped"))

    assert payload.execution_task_id == "uk_task_existing"
    assert existing.task_status == "stopped"
    assert existing.execution_status == "synced"
    assert existing.config_snapshot == {"copy_mode": "fixed_amount", "min_per_trade": 1}
    assert existing.last_error_code is None
    db.add.assert_not_called()
