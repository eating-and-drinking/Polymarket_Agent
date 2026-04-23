"""Executor task sync service."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from executor.models.task import ExecutorTask
from executor.schemas.task import ExecutorTaskSyncRequest, ExecutorTaskSyncResponse


class ExecutorTaskService:
    """Create or update executor task mappings from Kelly sync payloads."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def sync_task(self, payload: ExecutorTaskSyncRequest) -> ExecutorTaskSyncResponse:
        existing = await self._find_existing_task(payload)
        if existing is None:
            execution_task_id = self._build_execution_task_id(payload)
            task = ExecutorTask(
                user_id=payload.user_id,
                kelly_task_id=payload.kelly_task_id,
                execution_account_id=payload.execution_account_id,
                execution_task_id=execution_task_id,
                target_type=payload.target_type,
                target_id=payload.target_id,
                task_status=payload.task_status,
                execution_status="synced",
                config_snapshot=payload.config_snapshot,
                last_error_code=None,
                last_error_message=None,
            )
            self.db.add(task)
            await self.db.commit()
            await self.db.refresh(task)
        else:
            existing.user_id = payload.user_id
            existing.target_type = payload.target_type
            existing.target_id = payload.target_id
            existing.task_status = payload.task_status
            existing.execution_status = "synced"
            existing.config_snapshot = payload.config_snapshot
            existing.last_error_code = None
            existing.last_error_message = None
            task = existing
            await self.db.commit()
            await self.db.refresh(task)

        return ExecutorTaskSyncResponse(
            request_id=payload.idempotency_key,
            execution_task_id=task.execution_task_id,
            execution_status=task.execution_status,
            idempotent_replay=False,
        )

    async def _find_existing_task(self, payload: ExecutorTaskSyncRequest) -> ExecutorTask | None:
        result = await self.db.execute(
            select(ExecutorTask).where(
                ExecutorTask.kelly_task_id == payload.kelly_task_id,
                ExecutorTask.execution_account_id == payload.execution_account_id,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _build_execution_task_id(payload: ExecutorTaskSyncRequest) -> str:
        raw = f"{payload.execution_account_id}|{payload.kelly_task_id}|{payload.target_type}|{payload.target_id}"
        return f"uk_task_{sha256(raw.encode('utf-8')).hexdigest()[:16]}"
