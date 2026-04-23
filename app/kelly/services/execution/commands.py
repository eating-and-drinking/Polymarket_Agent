"""Execution command helpers for Kelly -> UK task control."""

from __future__ import annotations

from typing import Any

from app.kelly.models.task import KellyCopyTask
from app.kelly.services.execution.idempotency import build_execution_idempotency_key
from app.kelly.services.execution.uk_client import KellyUKExecutionClient


class KellyExecutionCommandService:
    """Route UK-backed task commands through the internal execution client."""

    def __init__(self, uk_client: KellyUKExecutionClient | None = None):
        self.uk_client = uk_client or KellyUKExecutionClient()

    async def start_task(self, *, task: KellyCopyTask, user_id: int) -> dict[str, Any]:
        payload = {
            "idempotency_key": build_execution_idempotency_key(
                "task_start",
                task_id=int(task.id),
                account_id=str(task.execution_account_id or ""),
                operation_key=f"status:{getattr(task, 'task_status', '')}->running@{task.updated_at or task.created_at}",
            ),
            "user_id": user_id,
            "kelly_task_id": int(task.id),
        }
        return await self.uk_client.start_task(str(task.execution_task_id), payload)

    async def stop_task(self, *, task: KellyCopyTask, user_id: int) -> dict[str, Any]:
        payload = {
            "idempotency_key": build_execution_idempotency_key(
                "task_stop",
                task_id=int(task.id),
                account_id=str(task.execution_account_id or ""),
                operation_key=f"status:{getattr(task, 'task_status', '')}->stopped@{task.updated_at or task.created_at}",
            ),
            "user_id": user_id,
            "kelly_task_id": int(task.id),
        }
        return await self.uk_client.stop_task(str(task.execution_task_id), payload)

    async def decommission_task(
        self,
        *,
        task: KellyCopyTask,
        user_id: int,
        close_positions_requested: bool,
    ) -> dict[str, Any]:
        payload = {
            "idempotency_key": build_execution_idempotency_key(
                "task_decommission",
                task_id=int(task.id),
                account_id=str(task.execution_account_id or ""),
                operation_key=f"close_positions:{close_positions_requested}@{task.updated_at or task.created_at}",
            ),
            "user_id": user_id,
            "kelly_task_id": int(task.id),
            "close_positions_requested": close_positions_requested,
        }
        return await self.uk_client.decommission_task(str(task.execution_task_id), payload)

    async def submit_order(
        self,
        *,
        task: KellyCopyTask,
        user_id: int,
        order_payload: dict[str, Any],
    ) -> dict[str, Any]:
        operation_key = "|".join(
            [
                str(order_payload["source"]),
                str(order_payload["token_id"]),
                str(order_payload["side"]),
                str(order_payload["price"]),
                str(order_payload["size"]),
            ]
        )
        payload = {
            "idempotency_key": build_execution_idempotency_key(
                "task_order",
                task_id=int(task.id),
                account_id=str(task.execution_account_id or ""),
                operation_key=operation_key,
            ),
            "user_id": user_id,
            "kelly_task_id": int(task.id),
            "source": order_payload["source"],
            "order": order_payload,
        }
        return await self.uk_client.submit_order(str(task.execution_task_id), payload)

    async def get_task(self, *, task: KellyCopyTask) -> dict[str, Any]:
        return await self.uk_client.get_task(str(task.execution_task_id))

    async def get_task_events(
        self,
        *,
        task: KellyCopyTask,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.uk_client.get_task_events(str(task.execution_task_id), params=params or {})
