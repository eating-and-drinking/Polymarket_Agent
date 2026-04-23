"""Tests for executor reconcile worker."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.services.reconcile_worker import ExecutorReconcileWorkerService


@pytest.mark.asyncio
async def test_reconcile_worker_runs_reconcile_and_cleanup_each_iteration():
    callback_service = MagicMock()
    callback_service.dispatch_pending_deliveries = AsyncMock(return_value={"processed": 1})
    callback_service.cleanup_dead_letters = AsyncMock(return_value={"deleted": 1})
    order_reconcile_service = MagicMock()
    order_reconcile_service.reconcile_submitted_orders = AsyncMock(return_value={"reconciled": 1})

    async def _sleep(_: float) -> None:
        worker._started = False

    worker = ExecutorReconcileWorkerService(
        callback_service_factory=lambda: callback_service,
        order_reconcile_service_factory=lambda: order_reconcile_service,
        sleep_func=_sleep,
    )

    await worker.start()
    await asyncio.sleep(0)
    await worker.stop()

    order_reconcile_service.reconcile_submitted_orders.assert_awaited()
    callback_service.dispatch_pending_deliveries.assert_not_awaited()
    callback_service.cleanup_dead_letters.assert_awaited()


@pytest.mark.asyncio
async def test_reconcile_worker_uses_default_factory_when_none_is_provided():
    callback_service = MagicMock()
    callback_service.dispatch_pending_deliveries = AsyncMock(return_value={"processed": 0})
    callback_service.cleanup_dead_letters = AsyncMock(return_value={"deleted": 0})
    order_reconcile_service = MagicMock()
    order_reconcile_service.reconcile_submitted_orders = AsyncMock(return_value={"reconciled": 0})

    async def _sleep(_: float) -> None:
        worker._started = False

    from executor.services import reconcile_worker as reconcile_worker_module

    original_factory = reconcile_worker_module.build_default_callback_service
    original_order_factory = reconcile_worker_module.build_default_order_reconcile_service
    reconcile_worker_module.build_default_callback_service = lambda: callback_service
    reconcile_worker_module.build_default_order_reconcile_service = lambda: order_reconcile_service
    try:
        worker = ExecutorReconcileWorkerService(
            callback_service_factory=None,
            sleep_func=_sleep,
        )

        await worker.start()
        await asyncio.sleep(0)
        await worker.stop()
    finally:
        reconcile_worker_module.build_default_callback_service = original_factory
        reconcile_worker_module.build_default_order_reconcile_service = original_order_factory

    order_reconcile_service.reconcile_submitted_orders.assert_awaited()
    callback_service.dispatch_pending_deliveries.assert_not_awaited()
