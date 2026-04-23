"""Tests for executor runtime manager persistence behavior."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.runtime.manager import ExecutorRuntimeManager


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


@pytest.mark.asyncio
async def test_start_task_updates_execution_status_and_timestamp_in_db():
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_status="synced",
        updated_at=None,
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    manager = ExecutorRuntimeManager(db=db)

    await manager.start_task("uk_task_001")

    assert task.execution_status == "active"
    assert task.updated_at is not None
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_task_updates_execution_status_and_is_idempotent():
    task = SimpleNamespace(
        execution_task_id="uk_task_001",
        execution_status="active",
        updated_at=None,
    )
    db = AsyncMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    manager = ExecutorRuntimeManager(db=db)

    await manager.stop_task("uk_task_001")
    first_updated_at = task.updated_at
    await manager.stop_task("uk_task_001")

    assert task.execution_status == "paused"
    assert first_updated_at is not None
    assert task.updated_at == first_updated_at
