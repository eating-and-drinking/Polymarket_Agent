"""Tests for Kelly notification delivery worker."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.notification.worker import KellyNotificationWorkerService


@pytest.mark.asyncio
async def test_notification_worker_start_runs_dispatch_and_retry_loop():
    service = MagicMock()
    service.dispatch_pending_telegram_deliveries = AsyncMock(return_value={"processed": 1, "delivered": 1, "failed": 0})
    service.retry_failed_telegram_deliveries = AsyncMock(return_value={"processed": 1, "delivered": 1, "failed": 0})

    run_counter = {"count": 0}

    async def fake_sleep(_seconds: float) -> None:
        run_counter["count"] += 1
        if run_counter["count"] >= 1:
            raise asyncio.CancelledError

    worker = KellyNotificationWorkerService(
        notification_service_factory=lambda: service,
        sleep_func=fake_sleep,
    )

    await worker.start()
    await asyncio.sleep(0)
    await worker.stop()

    service.dispatch_pending_telegram_deliveries.assert_awaited()
    service.retry_failed_telegram_deliveries.assert_awaited()


@pytest.mark.asyncio
async def test_notification_worker_stop_cancels_background_task_cleanly():
    service = MagicMock()
    service.dispatch_pending_telegram_deliveries = AsyncMock(return_value={"processed": 0, "delivered": 0, "failed": 0})
    service.retry_failed_telegram_deliveries = AsyncMock(return_value={"processed": 0, "delivered": 0, "failed": 0})

    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_sleep(_seconds: float) -> None:
        started.set()
        await release.wait()

    worker = KellyNotificationWorkerService(
        notification_service_factory=lambda: service,
        sleep_func=blocking_sleep,
    )

    await worker.start()
    await started.wait()
    await worker.stop()

    assert worker._task is None
    release.set()
