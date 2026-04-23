"""Tests for Kelly portfolio endpoints."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.kelly.api.portfolio import get_portfolio_service
from app.kelly.api.router import router as kelly_router


class TestKellyPortfolioAPI:
    def setup_method(self):
        self.app = FastAPI()
        self.app.include_router(kelly_router, prefix="/api/v1/kelly")
        self.mock_user = SimpleNamespace(id=42)
        self.mock_service = MagicMock()

        self.mock_service.get_portfolio_view = AsyncMock(
            return_value={
                "summary": {
                    "active_tasks_count": 1,
                    "paused_tasks_count": 0,
                    "allocated_capital": None,
                    "unrealized_pnl": None,
                    "positions": None,
                    "usdc_balance": None,
                    "account_value": None,
                    "total_pnl": None,
                    "field_support": {
                        "active_tasks_count": "direct",
                        "paused_tasks_count": "direct",
                        "allocated_capital": "missing",
                        "unrealized_pnl": "missing",
                        "positions": "missing",
                        "usdc_balance": "missing",
                        "account_value": "missing",
                        "total_pnl": "missing",
                    },
                },
                "pagination": {"page": 1, "page_size": 20, "total": 1},
                "tasks": [
                    {
                        "task_id": 77,
                        "target": {
                            "target_type": "wallet",
                            "target_id": "0xabc123",
                            "display_name": "AlphaTrader",
                            "ens_name": None,
                            "avatar_url": "https://img/alpha.png",
                        },
                        "task_status": "running",
                        "created_at": "2026-04-18T00:20:00Z",
                        "updated_at": "2026-04-18T00:25:00Z",
                        "metrics": {
                            "position_value": None,
                            "task_pnl": None,
                            "roi_30d_pct": 0.42,
                            "win_rate_pct": 0.67,
                            "open_positions_count": None,
                            "recent_activity": {
                                "event_type": "copy_trade.executed",
                                "event_status": "completed",
                                "text": None,
                                "occurred_at": "2026-04-18T00:25:00Z",
                            },
                        },
                        "config": {
                            "copy_mode": "fixed_amount",
                            "conviction_filter": "standard",
                            "min_per_trade": 0.1,
                            "max_per_trade": 2.5,
                            "buy_cost_cap": 15.0,
                            "max_price_deviation": 5.0,
                            "price_range_min": 0.01,
                            "price_range_max": 1.0,
                            "copy_sell": True,
                            "auto_tpsl": False,
                            "no_auto_sell": False,
                        },
                        "positions": [],
                        "field_support": {
                            "position_value": "missing",
                            "task_pnl": "missing",
                            "roi_30d_pct": "direct",
                            "win_rate_pct": "direct",
                            "open_positions_count": "missing",
                            "recent_activity": "partial",
                            "positions": "missing",
                        },
                    }
                ],
            }
        )
        self.mock_service.get_portfolio_summary_view = AsyncMock(return_value=self.mock_service.get_portfolio_view.return_value["summary"])
        self.mock_service.get_portfolio_task_view = AsyncMock(return_value=self.mock_service.get_portfolio_view.return_value["tasks"][0])
        self.mock_service.create_portfolio_task = AsyncMock(
            return_value={
                "task_id": 77,
                "task_status": "draft",
                "target_type": "wallet",
                "target_id": "0xabc123",
                "config_source": "user_default",
                "config_snapshot": {"copy_mode": "fixed_amount"},
            }
        )
        self.mock_service.update_portfolio_task = AsyncMock(
            return_value={"task_id": 77, "updated": True, "config_snapshot": {"copy_mode": "nav_adjusted"}}
        )
        self.mock_service.delete_portfolio_task = AsyncMock(
            return_value={"task_id": 77, "deleted": True, "positions_closed": False, "field_support": {"positions_closed": "missing"}}
        )
        self.mock_service.sell_portfolio_position = AsyncMock(
            return_value={
                "task_id": 77,
                "position_id": 11,
                "submitted": True,
                "order_id": "ord-1",
                "tx_hash": "0xabc",
                "field_support": {"submitted": "direct"},
            }
        )
        lifecycle = {
            "task_id": 77,
            "task_status": "running",
            "last_event_type": "copy_task.started",
            "last_event_status": "running",
            "updated_at": "2026-04-18T00:25:00Z",
        }
        self.mock_service.pause_portfolio_task = AsyncMock(return_value={**lifecycle, "task_status": "stopped", "last_event_type": "copy_task.stopped", "last_event_status": "stopped"})
        self.mock_service.resume_portfolio_task = AsyncMock(return_value=lifecycle)
        self.mock_service.restart_portfolio_task = AsyncMock(return_value=lifecycle)
        self.mock_service.get_portfolio_task_history = AsyncMock(
            return_value={
                "task_id": 77,
                "items": [
                    {
                        "id": 1,
                        "event_type": "copy_trade.executed",
                        "event_status": "completed",
                        "payload": {"market": "Trump Election 2028"},
                        "created_at": "2026-04-18T00:25:00Z",
                    }
                ],
            }
        )
        self.mock_service.get_portfolio_events = AsyncMock(
            return_value={
                "pagination": {"page": 1, "page_size": 20, "total": 1},
                "items": [
                    {
                        "id": 1,
                        "event_type": "copy_trade.executed",
                        "event_status": "completed",
                        "payload": {"market": "Trump Election 2028"},
                        "created_at": "2026-04-18T00:25:00Z",
                    }
                ],
            }
        )

        async def override_current_user():
            return self.mock_user

        async def override_portfolio_service():
            return self.mock_service

        self.app.dependency_overrides[get_current_hl_user] = override_current_user
        self.app.dependency_overrides[get_portfolio_service] = override_portfolio_service

    @pytest.mark.asyncio
    async def test_get_portfolio(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/portfolio")
        assert response.status_code == 200
        body = response.json()
        assert body["summary"]["active_tasks_count"] == 1
        assert body["tasks"][0]["task_id"] == 77

    @pytest.mark.asyncio
    async def test_get_portfolio_summary(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/portfolio/summary")
        assert response.status_code == 200
        assert response.json()["field_support"]["allocated_capital"] == "missing"

    @pytest.mark.asyncio
    async def test_get_portfolio_task(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/portfolio/77")
        assert response.status_code == 200
        assert response.json()["task_status"] == "running"

    @pytest.mark.asyncio
    async def test_get_portfolio_events(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.get("/api/v1/kelly/portfolio/events")
        assert response.status_code == 200
        assert response.json()["pagination"]["total"] == 1

    @pytest.mark.asyncio
    async def test_task_lifecycle_endpoints(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            pause_response = await client.post("/api/v1/kelly/portfolio/77/pause")
            resume_response = await client.post("/api/v1/kelly/portfolio/77/resume")
            restart_response = await client.post("/api/v1/kelly/portfolio/77/restart")
        assert pause_response.status_code == 200
        assert resume_response.status_code == 200
        assert restart_response.status_code == 200

    @pytest.mark.asyncio
    async def test_sell_portfolio_position(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            response = await client.post(
                "/api/v1/kelly/portfolio/77/positions/11/sell",
                json={"price": 0.68, "size": 10},
            )
        assert response.status_code == 200
        assert response.json()["submitted"] is True
