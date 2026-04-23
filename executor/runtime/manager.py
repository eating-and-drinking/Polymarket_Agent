"""Minimal executor runtime manager."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from executor.models.task import ExecutorTask


class ExecutorRuntimeManager:
    """Track simple started/stopped task lifecycle in memory."""

    def __init__(self, db=None):
        self.db = db
        self._active_tasks: set[str] = set()

    async def start_task(self, execution_task_id: str) -> None:
        if self.db is not None:
            task = await self._load_task(execution_task_id)
            if task is not None and str(task.execution_status) != "active":
                task.execution_status = "active"
                task.updated_at = datetime.now(UTC)
                await self.db.commit()
        self._active_tasks.add(execution_task_id)

    async def stop_task(self, execution_task_id: str) -> None:
        if self.db is not None:
            task = await self._load_task(execution_task_id)
            if task is not None and str(task.execution_status) != "paused":
                task.execution_status = "paused"
                task.updated_at = datetime.now(UTC)
                await self.db.commit()
        self._active_tasks.discard(execution_task_id)

    async def _load_task(self, execution_task_id: str) -> ExecutorTask | None:
        result = await self.db.execute(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
        )
        return result.scalar_one_or_none()
