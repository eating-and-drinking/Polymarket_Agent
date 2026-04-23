"""Background worker for executor callback delivery dispatch."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from inspect import isawaitable

import httpx

from executor.core.database import AsyncSessionLocal
from executor.core.logging import setup_logging
from executor.core.settings import get_settings
from executor.services.callback_service import ExecutorCallbackService

logger = setup_logging()


def build_default_callback_service() -> ExecutorCallbackService:
    session = AsyncSessionLocal()
    client = httpx.AsyncClient(timeout=10.0, trust_env=False)
    return ExecutorCallbackService(db=session, http_client=client)


async def close_callback_service_resources(service: ExecutorCallbackService) -> None:
    db = getattr(service, "db", None)
    if db is not None and hasattr(db, "close"):
        maybe = db.close()
        if isawaitable(maybe):
            await maybe
    http_client = getattr(service, "http_client", None)
    if http_client is not None and hasattr(http_client, "aclose"):
        maybe = http_client.aclose()
        if isawaitable(maybe):
            await maybe


class ExecutorCallbackWorkerService:
    """Poll and dispatch pending callback deliveries."""

    def __init__(
        self,
        callback_service_factory: Callable[[], ExecutorCallbackService] | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._callback_service_factory = callback_service_factory or build_default_callback_service
        self._sleep_func = sleep_func or asyncio.sleep
        self._started = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._started:
            return

        self._started = True
        settings = get_settings()
        if not settings.EXECUTOR_CALLBACK_WORKER_ENABLED:
            logger.info("Executor callback worker disabled")
            return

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
                try:
                    await service.dispatch_pending_deliveries(limit=settings.EXECUTOR_CALLBACK_BATCH_SIZE)
                    await service.cleanup_dead_letters()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Executor callback worker iteration failed")
                finally:
                    await close_callback_service_resources(service)
                await self._sleep_func(settings.EXECUTOR_CALLBACK_POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            raise


_executor_callback_worker_service: ExecutorCallbackWorkerService | None = None


def get_executor_callback_worker_service() -> ExecutorCallbackWorkerService:
    global _executor_callback_worker_service
    if _executor_callback_worker_service is None:
        _executor_callback_worker_service = ExecutorCallbackWorkerService()
    return _executor_callback_worker_service
