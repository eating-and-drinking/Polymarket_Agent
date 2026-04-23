"""In-process runtime worker for Kelly copy tasks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, cast

from app.kelly.services.execution.order import KellyOrderExecutionService
from app.kelly.services.execution.replay import KellyReplayAuditService
from app.kelly.services.runtime.events import KellyRuntimeEventService


class KellyCopyTaskRuntimeService:
    """Keeps Kelly copy tasks attached to a live in-process runtime loop."""

    def __init__(
        self,
        event_service: KellyRuntimeEventService | None = None,
        replay_audit_service: KellyReplayAuditService | None = None,
        order_execution_service: KellyOrderExecutionService | None = None,
        sleep_factory: Callable[[], Awaitable[None]] | None = None,
    ):
        self.event_service = event_service or KellyRuntimeEventService()
        self.replay_audit_service = replay_audit_service or KellyReplayAuditService()
        self.order_execution_service = order_execution_service or KellyOrderExecutionService()
        self._sleep_factory = sleep_factory or self._default_sleep
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._pending_order_requests: dict[int, asyncio.Queue[dict[str, object]]] = {}

    def start_task(self, task_id: int) -> bool:
        """Start a background runtime loop once per Kelly copy task."""
        task = self._tasks.get(task_id)
        if task is not None and not task.done():
            return False

        runtime_task = asyncio.create_task(self._run_task(task_id))
        self._tasks[task_id] = runtime_task
        self._pending_order_requests[task_id] = asyncio.Queue()
        runtime_task.add_done_callback(lambda finished: self._cleanup_task(task_id, finished))
        return True

    async def stop_task(self, task_id: int) -> bool:
        """Cancel a running background loop if one exists."""
        task = self._tasks.get(task_id)
        if task is None or task.done():
            self._tasks.pop(task_id, None)
            self._pending_order_requests.pop(task_id, None)
            return False

        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    def is_task_active(self, task_id: int) -> bool:
        """Return whether the copy task currently has a live runtime loop."""
        task = self._tasks.get(task_id)
        return task is not None and not task.done()

    async def submit_order_request(self, task_id: int, payload: dict[str, object]) -> bool:
        """Queue a concrete order request for a running Kelly copy task."""
        queue = self._pending_order_requests.get(task_id)
        if queue is None or not self.is_task_active(task_id):
            return False
        await queue.put(payload)
        return True

    async def _run_task(self, task_id: int) -> None:
        """Bootstrap replay state, then stay alive until cancelled."""
        try:
            await self.event_service.record(
                task_id,
                event_type="copy_task.runner_bootstrapped",
                event_status="running",
                payload={"task_id": task_id},
            )
            await self.replay_audit_service.record_replay_completed(
                task_id,
                payload={"phase": "bootstrap"},
            )
            while True:
                queue = self._pending_order_requests.get(task_id)
                if queue is not None:
                    try:
                        request = await asyncio.wait_for(queue.get(), timeout=0.1)
                    except TimeoutError:
                        request = None
                    if request is not None:
                        await self._process_order_request(task_id, request)
                        continue
                await self._sleep_factory()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.event_service.record(
                task_id,
                event_type="copy_task.failed",
                event_status="failed",
                payload={"reason": str(exc)},
            )
            raise

    async def _default_sleep(self) -> None:
        await asyncio.sleep(3600)

    async def _process_order_request(self, task_id: int, request: dict[str, object]) -> None:
        try:
            polymarket_account_id = request.get("polymarket_account_id")
            token_id = request.get("token_id")
            price = request.get("price")
            size = request.get("size")
            await self.order_execution_service.execute_task_order(
                task_id,
                polymarket_account_id=int(cast(Any, 0 if polymarket_account_id is None else polymarket_account_id)),
                token_id="" if token_id is None else str(token_id),
                price=float(cast(Any, 0 if price is None else price)),
                size=float(cast(Any, 0 if size is None else size)),
                side=str(request.get("side", "BUY")),
                market=None if request.get("market") is None else str(request["market"]),
                outcome=None if request.get("outcome") is None else str(request["outcome"]),
                source=None if request.get("source") is None else str(request["source"]),
            )
        except Exception as exc:
            await self.order_execution_service.record_task_order_failure(
                task_id,
                reason=str(exc),
                payload=request,
            )

    def _cleanup_task(self, task_id: int, finished_task: asyncio.Task[None]) -> None:
        current = self._tasks.get(task_id)
        if current is finished_task:
            self._tasks.pop(task_id, None)
            self._pending_order_requests.pop(task_id, None)


_kelly_copy_task_runtime_service: KellyCopyTaskRuntimeService | None = None


def get_kelly_copy_task_runtime_service() -> KellyCopyTaskRuntimeService:
    """Return the Kelly copy-task runtime singleton."""
    global _kelly_copy_task_runtime_service
    if _kelly_copy_task_runtime_service is None:
        _kelly_copy_task_runtime_service = KellyCopyTaskRuntimeService()
    return _kelly_copy_task_runtime_service
