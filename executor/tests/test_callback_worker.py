"""Tests for executor callback delivery worker."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.services.callback_worker import ExecutorCallbackWorkerService


@pytest.mark.asyncio
async def test_callback_worker_dispatches_pending_deliveries_once_per_loop_iteration():
    callback_service = MagicMock()
    callback_service.dispatch_pending_deliveries = AsyncMock(return_value={"processed": 1})

    async def _sleep(_: float) -> None:
        worker._started = False

    worker = ExecutorCallbackWorkerService(
        callback_service_factory=lambda: callback_service,
        sleep_func=_sleep,
    )

    await worker.start()
    await asyncio.sleep(0)
    await worker.stop()

    callback_service.dispatch_pending_deliveries.assert_awaited()


@pytest.mark.asyncio
async def test_callback_worker_stop_cancels_background_task():
    callback_service = MagicMock()
    callback_service.dispatch_pending_deliveries = AsyncMock(return_value={"processed": 0})

    async def _sleep(_: float) -> None:
        await AsyncMock()()

    worker = ExecutorCallbackWorkerService(
        callback_service_factory=lambda: callback_service,
        sleep_func=_sleep,
    )

    await worker.start()
    await worker.stop()

    assert worker._task is None


@pytest.mark.asyncio
async def test_callback_worker_runs_cleanup_after_dispatch_iteration():
    callback_service = MagicMock()
    callback_service.dispatch_pending_deliveries = AsyncMock(return_value={"processed": 0})
    callback_service.cleanup_dead_letters = AsyncMock(return_value={"deleted": 1})

    async def _sleep(_: float) -> None:
        worker._started = False

    worker = ExecutorCallbackWorkerService(
        callback_service_factory=lambda: callback_service,
        sleep_func=_sleep,
    )

    await worker.start()
    await asyncio.sleep(0)
    await worker.stop()

    callback_service.dispatch_pending_deliveries.assert_awaited()
    callback_service.cleanup_dead_letters.assert_awaited()
