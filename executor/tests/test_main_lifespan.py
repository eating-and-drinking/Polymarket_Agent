"""Tests for executor app lifespan wiring."""

import httpx
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from executor.main import create_app


@pytest.mark.asyncio
async def test_lifespan_starts_and_stops_callback_and_reconcile_workers():
    callback_worker = MagicMock()
    callback_worker.start = AsyncMock()
    callback_worker.stop = AsyncMock()
    reconcile_worker = MagicMock()
    reconcile_worker.start = AsyncMock()
    reconcile_worker.stop = AsyncMock()

    with patch("executor.main.get_executor_callback_worker_service", return_value=callback_worker), patch(
        "executor.main.get_executor_reconcile_worker_service",
        return_value=reconcile_worker,
    ):
        app = create_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=True),
                base_url="http://testserver",
            ) as client:
                response = await client.get("/healthz")

    assert response.status_code == 200
    callback_worker.start.assert_awaited_once()
    callback_worker.stop.assert_awaited_once()
    reconcile_worker.start.assert_awaited_once()
    reconcile_worker.stop.assert_awaited_once()
