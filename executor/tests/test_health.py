"""Tests for executor service health endpoints."""

import httpx
import pytest

from executor.main import create_app


@pytest.mark.asyncio
async def test_healthz_returns_executor_metadata():
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["service"] == "executor"


@pytest.mark.asyncio
async def test_readyz_returns_ready():
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
