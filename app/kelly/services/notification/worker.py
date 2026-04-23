"""Background worker for Kelly notification delivery processing."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Optional

from app.core.config import settings
from app.kelly.services.notification.notification import KellyNotificationService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class KellyNotificationWorkerService:
    """Poll and process Kelly notification deliveries in the background."""

    def __init__(
        self,
        notification_service_factory: Callable[[], KellyNotificationService] | None = None,
        sleep_func: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._notification_service_factory = notification_service_factory or KellyNotificationService
        self._sleep_func = sleep_func or asyncio.sleep
        self._started = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._started:
            return

        self._started = True
        if not settings.KELLY_NOTIFICATION_WORKER_ENABLED:
            logger.info("Kelly notification worker disabled")
            return

        self._task = asyncio.create_task(self._run_loop())
        logger.info(
            "Kelly notification worker started poll_interval=%s batch_size=%s",
            settings.KELLY_NOTIFICATION_POLL_INTERVAL_SECONDS,
            settings.KELLY_NOTIFICATION_BATCH_SIZE,
        )

    async def stop(self) -> None:
        self._started = False
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        logger.info("Kelly notification worker stopped")

    async def _run_loop(self) -> None:
        try:
            while self._started:
                service = self._notification_service_factory()
                try:
                    await service.dispatch_pending_telegram_deliveries(
                        limit=settings.KELLY_NOTIFICATION_BATCH_SIZE
                    )
                    await service.retry_failed_telegram_deliveries(
                        limit=settings.KELLY_NOTIFICATION_BATCH_SIZE
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Kelly notification worker iteration failed")

                await self._sleep_func(settings.KELLY_NOTIFICATION_POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            raise


_kelly_notification_worker_service: Optional[KellyNotificationWorkerService] = None


def get_kelly_notification_worker_service() -> KellyNotificationWorkerService:
    global _kelly_notification_worker_service
    if _kelly_notification_worker_service is None:
        _kelly_notification_worker_service = KellyNotificationWorkerService()
    return _kelly_notification_worker_service
