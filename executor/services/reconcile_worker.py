"""Background worker for executor reconcile/cleanup tasks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from inspect import isawaitable

from executor.core.database import AsyncSessionLocal
from executor.core.logging import setup_logging
from executor.core.settings import get_settings
from executor.services.callback_service import ExecutorCallbackService
from executor.services.callback_worker import build_default_callback_service, close_callback_service_resources
from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.services.event_service import ExecutorEventService
from executor.services.order_reconcile_service import ExecutorOrderReconcileService

logger = setup_logging()


class ExecutorReconcileWorkerService:
    """Run periodic reconcile and cleanup tasks for executor."""

    def __init__(
        self,
        callback_service_factory: Callable[[], ExecutorCallbackService] | None = None,
        order_reconcile_service_factory: Callable[[], ExecutorOrderReconcileService] | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._callback_service_factory = callback_service_factory or build_default_callback_service
        self._order_reconcile_service_factory = order_reconcile_service_factory or build_default_order_reconcile_service
        self._sleep_func = sleep_func or asyncio.sleep
        self._started = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._started = False
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run_loop(self) -> None:
        settings = get_settings()
        try:
            while self._started:
                service = self._callback_service_factory()
                order_service = self._order_reconcile_service_factory()
                try:
                    await order_service.reconcile_submitted_orders(limit=settings.EXECUTOR_CALLBACK_BATCH_SIZE)
                    await service.cleanup_dead_letters()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Executor reconcile worker iteration failed")
                finally:
                    order_db = getattr(order_service, "db", None)
                    if order_db is not None and hasattr(order_db, "close"):
                        maybe = order_db.close()
                        if isawaitable(maybe):
                            await maybe
                    await close_callback_service_resources(service)
                await self._sleep_func(settings.EXECUTOR_CALLBACK_POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            raise


_executor_reconcile_worker_service: ExecutorReconcileWorkerService | None = None


def get_executor_reconcile_worker_service() -> ExecutorReconcileWorkerService:
    global _executor_reconcile_worker_service
    if _executor_reconcile_worker_service is None:
        _executor_reconcile_worker_service = ExecutorReconcileWorkerService()
    return _executor_reconcile_worker_service


def build_default_order_reconcile_service() -> ExecutorOrderReconcileService:
    session = AsyncSessionLocal()
    event_service = ExecutorEventService(db=session)
    return ExecutorOrderReconcileService(
        db=session,
        event_service=event_service,
        provider=ExecutorPolymarketProvider(),
    )
