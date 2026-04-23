"""Task sync helpers for Kelly -> UK execution projection."""

from __future__ import annotations

from typing import Any

from app.kelly.models.task import KellyCopyTask
from app.kelly.services.execution.idempotency import build_execution_idempotency_key
from app.kelly.services.execution.uk_client import KellyUKExecutionClient


class KellyExecutionTaskSyncService:
    """Build and send execution-task sync payloads to UK."""

    def __init__(self, uk_client: KellyUKExecutionClient | None = None):
        self.uk_client = uk_client or KellyUKExecutionClient()

    async def sync_task(self, *, task: KellyCopyTask, execution_account_id: str) -> dict[str, Any]:
        operation_key = f"{task.target_type}|{task.target_id}|{task.updated_at or task.created_at}|{task.config_snapshot}"
        request = {
            "idempotency_key": build_execution_idempotency_key(
                "task_sync",
                task_id=int(task.id),
                account_id=execution_account_id,
                operation_key=operation_key,
            ),
            "user_id": int(task.user_id),
            "kelly_task_id": int(task.id),
            "execution_account_id": execution_account_id,
            "target_type": str(task.target_type),
            "target_id": str(task.target_id),
            "task_status": str(task.task_status),
            "config_snapshot": task.config_snapshot if isinstance(task.config_snapshot, dict) else {},
        }
        return await self.uk_client.sync_task(request)
