"""Tests for Kelly notification endpoints."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.kelly.api.router import router as kelly_router
from app.kelly.api.notifications import get_notification_service


class TestKellyNotificationsAPI:
    def setup_method(self):
        self.app = FastAPI()
        self.app.include_router(kelly_router, prefix="/api/v1/kelly")
        self.mock_user = SimpleNamespace(id=42)
        self.mock_service = MagicMock()

        notification_item = {
            "id": 101,
            "type": "watchlist.large_trade",
            "severity": "warning",
            "title": "Whale trade detected",
            "message": "TheOG made a $500 trade in Election market",
            "is_read": False,
            "read_at": None,
            "occurred_at": "2026-04-21T10:00:00Z",
            "created_at": "2026-04-21T10:00:05Z",
            "source_type": "watchlist_store_alert",
            "source_id": "watch_1:alert_1",
            "task_id": None,
            "entity_address": "0xabc",
            "market_slug": "election-2028",
            "amount_usdc": 500.0,
            "metadata": {"alert_kind": "large_trade"},
        }

        self.mock_service.get_notification_summary_view = AsyncMock(
            return_value={
                "unread_count": 3,
                "recent": [notification_item],
            }
        )
        self.mock_service.get_notifications_view = AsyncMock(
            return_value={
                "pagination": {"page": 1, "page_size": 20, "total": 1},
                "items": [notification_item],
            }
        )
        self.mock_service.mark_notification_read = AsyncMock(
            return_value={
                "id": 101,
                "is_read": True,
                "read_at": "2026-04-21T10:05:00Z",
            }
        )
        self.mock_service.mark_all_notifications_read = AsyncMock(
            return_value={
                "updated_count": 3,
            }
        )

        async def override_current_user():
            return self.mock_user

        async def override_notification_service():
            return self.mock_service

        self.app.dependency_overrides[get_current_hl_user] = override_current_user
        self.app.dependency_overrides[get_notification_service] = override_notification_service

    @pytest.mark.asyncio
    async def test_get_notifications_summary(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/notifications/summary")

        assert response.status_code == 200
        body = response.json()
        assert body["unread_count"] == 3
        assert body["recent"][0]["type"] == "watchlist.large_trade"
        self.mock_service.get_notification_summary_view.assert_awaited_once_with(42, limit=5)

    @pytest.mark.asyncio
    async def test_get_notifications(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get(
                "/api/v1/kelly/notifications",
                params={
                    "page": 1,
                    "page_size": 20,
                    "type": "watchlist.large_trade",
                    "severity": "warning",
                    "is_read": "false",
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert body["pagination"]["total"] == 1
        assert body["items"][0]["source_type"] == "watchlist_store_alert"
        self.mock_service.get_notifications_view.assert_awaited_once_with(
            42,
            page=1,
            page_size=20,
            notification_type="watchlist.large_trade",
            severity="warning",
            is_read=False,
        )

    @pytest.mark.asyncio
    async def test_mark_notification_read(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.patch(
                "/api/v1/kelly/notifications/101/read",
                json={"is_read": True},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == 101
        assert body["is_read"] is True
        self.mock_service.mark_notification_read.assert_awaited_once_with(42, 101, is_read=True)

    @pytest.mark.asyncio
    async def test_mark_all_notifications_read(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.patch("/api/v1/kelly/notifications/read-all")

        assert response.status_code == 200
        assert response.json()["updated_count"] == 3
        self.mock_service.mark_all_notifications_read.assert_awaited_once_with(42)
