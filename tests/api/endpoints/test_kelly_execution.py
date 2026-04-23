"""Tests for Kelly internal execution callback endpoints."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import settings
from app.kelly.api.execution import get_execution_callback_service
from app.kelly.api.router import router as kelly_router


def _envelope(**overrides):
    data = {
        "event_id": "uk_evt_10001",
        "idempotency_key": "uk:copy_trade.executed:fill_001",
        "source": "uk_execution_service",
        "request_id": "req_uk_001",
        "occurred_at": "2026-04-22T10:31:00Z",
        "user_id": 42,
        "kelly_task_id": 77,
        "execution_account_id": "uk_acc_001",
        "execution_task_id": "uk_task_001",
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.42, "size": 5},
        "error": None,
    }
    data.update(overrides)
    return data


class TestKellyExecutionAPI:
    def setup_method(self):
        self.app = FastAPI()
        self.app.include_router(kelly_router, prefix="/api/v1/kelly")
        self.mock_service = MagicMock()
        self.mock_service.handle_callback = AsyncMock(
            return_value={"accepted": True, "duplicate": True, "request_id": "req_kelly_001"}
        )

        async def override_callback_service():
            return self.mock_service

        self.app.dependency_overrides[get_execution_callback_service] = override_callback_service

    @pytest.mark.asyncio
    async def test_post_execution_events_returns_duplicate_for_idempotent_replay(self):
        previous_key = settings.KELLY_UK_CALLBACK_API_KEY
        settings.KELLY_UK_CALLBACK_API_KEY = "uk-callback-key"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/v1/kelly/internal/execution/events",
                    headers={"X-API-Key": "uk-callback-key"},
                    json=_envelope(),
                )
        finally:
            settings.KELLY_UK_CALLBACK_API_KEY = previous_key

        assert response.status_code == 200
        assert response.json()["duplicate"] is True

    @pytest.mark.asyncio
    async def test_post_execution_events_rejects_invalid_api_key(self):
        previous_key = settings.KELLY_UK_CALLBACK_API_KEY
        settings.KELLY_UK_CALLBACK_API_KEY = "uk-callback-key"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/v1/kelly/internal/execution/events",
                    headers={"X-API-Key": "wrong-key"},
                    json=_envelope(),
                )
        finally:
            settings.KELLY_UK_CALLBACK_API_KEY = previous_key

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_post_execution_events_rejects_unconfigured_api_key(self):
        previous_key = settings.KELLY_UK_CALLBACK_API_KEY
        settings.KELLY_UK_CALLBACK_API_KEY = ""
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                response = await client.post(
                    "/api/v1/kelly/internal/execution/events",
                    json=_envelope(),
                )
        finally:
            settings.KELLY_UK_CALLBACK_API_KEY = previous_key

        assert response.status_code == 503
        assert response.json() == {"detail": "kelly_execution_callback_api_key_unconfigured"}
