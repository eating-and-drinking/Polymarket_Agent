"""Tests for Kelly watchlist endpoints."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.kelly.api.router import router as kelly_router
from app.kelly.api.watchlist import get_watchlist_service


class TestKellyWatchlistAPI:
    """Covers the Kelly watchlist API surface with dependency overrides."""

    def setup_method(self):
        self.app = FastAPI()
        self.app.include_router(kelly_router, prefix="/api/v1/kelly")
        self.mock_user = SimpleNamespace(id=42)
        self.mock_service = MagicMock()

        self.mock_service.get_watchlist_view = AsyncMock(
            return_value={
                "summary": {"tracked_entities_count": 1},
                "pagination": {"page": 1, "page_size": 20, "total": 1},
                "items": [
                    {
                        "watchlist_item_id": 1,
                        "entity": {
                            "proxy_wallet": "0xabc",
                            "display_name": "Alpha",
                            "ens_name": None,
                            "user_name": "Alpha",
                            "x_username": None,
                            "profile_image": "",
                            "verified_badge": False,
                        },
                        "metrics": {
                            "smart_score": None,
                            "tags": [],
                            "roi_30d_pct": None,
                            "pnl_change_30d": None,
                            "total_pnl_all": 14705.36,
                            "win_rate_pct": None,
                            "trades_count": 908,
                            "sim_100": None,
                            "recent_fill_count": 20,
                            "leaderboard_rank_all_pnl": 8032,
                            "leaderboard_volume_all": 528406.34,
                            "trades_truncated": False,
                            "last_seen_active_at": "2026-04-15T04:15:06Z",
                        },
                        "field_support": {
                            "smart_score": "missing",
                            "tags": "missing",
                            "roi_30d_pct": "missing",
                            "pnl_change_30d": "partial",
                            "total_pnl_all": "direct",
                            "win_rate_pct": "missing",
                            "trades_count": "direct",
                            "sim_100": "missing",
                        },
                        "alert_summary": {
                            "has_any_alert": False,
                            "enabled_alert_count": 0,
                        },
                        "actions": {
                            "can_remove": True,
                            "can_manage_alerts": True,
                        },
                    }
                ],
            }
        )
        self.mock_service.get_watchlist_summary_view = AsyncMock(
            return_value={
                "tracked_entities_count": 1,
                "supported_fields": {
                    "address": "direct",
                    "total_pnl_all": "direct",
                    "trades_count": "direct",
                    "roi_30d_pct": "missing",
                    "win_rate_pct": "missing",
                    "smart_score": "missing",
                    "tags": "missing",
                    "sim_100": "missing",
                },
            }
        )
        self.mock_service.create_watchlist_item = AsyncMock(
            return_value={
                "watchlist_item_id": 1,
                "proxy_wallet": "0xabc",
                "created": True,
            }
        )
        self.mock_service.delete_watchlist_item = AsyncMock(
            return_value={
                "watchlist_item_id": 1,
                "deleted": True,
            }
        )
        self.mock_service.search_watchlist_candidates = AsyncMock(
            return_value={
                "query": "alpha",
                "supported_search_types": ["polymarket_username", "wallet_address"],
                "unsupported_search_types": ["ens_name"],
                "items": [
                    {
                        "entity": {
                            "proxy_wallet": "0xabc",
                            "display_name": "Alpha",
                            "ens_name": None,
                            "user_name": "Alpha",
                            "x_username": None,
                            "profile_image": "",
                            "verified_badge": False,
                        },
                        "metrics": {
                            "smart_score": None,
                            "tags": [],
                            "roi_30d_pct": None,
                            "pnl_change_30d": None,
                            "total_pnl_all": 14705.36,
                            "win_rate_pct": None,
                            "trades_count": 908,
                            "sim_100": None,
                            "recent_fill_count": 20,
                            "leaderboard_rank_all_pnl": 8032,
                            "leaderboard_volume_all": 528406.34,
                            "trades_truncated": False,
                            "last_seen_active_at": None,
                        },
                        "field_support": {
                            "smart_score": "missing",
                            "tags": "missing",
                            "roi_30d_pct": "missing",
                            "pnl_change_30d": "partial",
                            "total_pnl_all": "direct",
                            "win_rate_pct": "missing",
                            "trades_count": "direct",
                            "sim_100": "missing",
                        },
                        "already_in_watchlist": True,
                    }
                ],
            }
        )
        self.mock_service.get_watchlist_alerts_view = AsyncMock(
            return_value={
                "watchlist_item_id": 1,
                "target": {
                    "proxy_wallet": "0xabc",
                    "display_name": None,
                    "ens_name": None,
                    "user_name": None,
                    "x_username": None,
                    "profile_image": None,
                    "verified_badge": False,
                },
                "alerts": {
                    "large_trade": {
                        "enabled": False,
                        "threshold_amount": None,
                        "threshold_pct": None,
                        "field_support": "missing",
                    },
                    "new_position": {
                        "enabled": False,
                        "threshold_amount": None,
                        "threshold_pct": None,
                        "field_support": "missing",
                    },
                    "position_closed": {
                        "enabled": False,
                        "threshold_amount": None,
                        "threshold_pct": None,
                        "field_support": "missing",
                    },
                    "win_rate_change": {
                        "enabled": False,
                        "threshold_amount": None,
                        "threshold_pct": None,
                        "field_support": "missing",
                    },
                    "pnl_change": {
                        "enabled": False,
                        "threshold_amount": None,
                        "threshold_pct": None,
                        "field_support": "missing",
                    },
                },
                "channels": {
                    "in_app": {"enabled": False, "field_support": "missing"},
                    "telegram": {"enabled": False, "field_support": "missing"},
                },
            }
        )
        self.mock_service.update_watchlist_alerts = AsyncMock(
            return_value={
                "watchlist_item_id": 1,
                "saved": True,
            }
        )

        async def override_current_user():
            return self.mock_user

        async def override_watchlist_service():
            return self.mock_service

        self.app.dependency_overrides[get_current_hl_user] = override_current_user
        self.app.dependency_overrides[get_watchlist_service] = override_watchlist_service

    @pytest.mark.asyncio
    async def test_get_watchlist(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/watchlist")

        assert response.status_code == 200
        body = response.json()
        assert body["summary"]["tracked_entities_count"] == 1
        assert body["items"][0]["entity"]["proxy_wallet"] == "0xabc"
        assert body["items"][0]["metrics"]["total_pnl_all"] == 14705.36
        self.mock_service.get_watchlist_view.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_watchlist_summary(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/watchlist/summary")

        assert response.status_code == 200
        body = response.json()
        assert body["tracked_entities_count"] == 1
        assert body["supported_fields"]["roi_30d_pct"] == "missing"

    @pytest.mark.asyncio
    async def test_search_watchlist_candidates(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/watchlist/search?q=alpha&limit=5")

        assert response.status_code == 200
        body = response.json()
        assert body["query"] == "alpha"
        assert body["items"][0]["already_in_watchlist"] is True
        self.mock_service.search_watchlist_candidates.assert_awaited_once_with(42, query="alpha", limit=5)

    @pytest.mark.asyncio
    async def test_get_watchlist_alerts(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/watchlist/1/alerts")

        assert response.status_code == 200
        body = response.json()
        assert body["watchlist_item_id"] == 1
        assert body["alerts"]["large_trade"]["field_support"] == "missing"

    @pytest.mark.asyncio
    async def test_update_watchlist_alerts(self):
        payload = {
            "alerts": {
                "large_trade": {"enabled": True, "threshold_amount": 1000},
                "pnl_change": {"enabled": True, "threshold_amount": 500},
            },
            "channels": {
                "in_app": {"enabled": True},
                "telegram": {"enabled": False},
            },
        }
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.put("/api/v1/kelly/watchlist/1/alerts", json=payload)

        assert response.status_code == 200
        assert response.json() == {"watchlist_item_id": 1, "saved": True}
        self.mock_service.update_watchlist_alerts.assert_awaited_once_with(
            42,
            1,
            {
                "alerts": {
                    "large_trade": {
                        "enabled": True,
                        "threshold_amount": 1000.0,
                        "threshold_pct": None,
                    },
                    "pnl_change": {
                        "enabled": True,
                        "threshold_amount": 500.0,
                        "threshold_pct": None,
                    },
                },
                "channels": {
                    "in_app": {"enabled": True},
                    "telegram": {"enabled": False},
                },
            },
        )

    @pytest.mark.asyncio
    async def test_translates_value_error_to_bad_request(self):
        self.mock_service.create_watchlist_item = AsyncMock(side_effect=ValueError("invalid wallet"))
        payload = {"proxy_wallet": "bad"}
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/v1/kelly/watchlist", json=payload)

        assert response.status_code == 400
        assert response.json()["detail"] == "invalid wallet"

    @pytest.mark.asyncio
    async def test_translates_not_implemented_to_service_unavailable(self):
        self.mock_service.get_watchlist_view = AsyncMock(side_effect=NotImplementedError())
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/watchlist")

        assert response.status_code == 503
        assert response.json()["detail"] == "kelly_watchlist_service_unavailable"
