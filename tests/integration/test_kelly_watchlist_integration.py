"""Kelly Watchlist API integration tests against the local PostgreSQL database."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, delete, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.api_v1.api import api_router
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.core.config import DATABASE_URL
from app.core.database import SessionLocal
from app.kelly.models.watchlist import KellyWatchlistItem
from app.models.hyperliquid_models import HLUser


def create_test_app():
    @asynccontextmanager
    async def test_lifespan(app: FastAPI):
        yield

    app = FastAPI(lifespan=test_lifespan)
    app.include_router(api_router, prefix="/api/v1")
    return app


class TestKellyWatchlistIntegration:
    TEST_WALLET = "0x00000001636b011b7f863a8f537dfdb82fe3bedd"

    @pytest.fixture(scope="class")
    def engine(self):
        engine = create_engine(DATABASE_URL)
        try:
            with engine.connect():
                pass
        except OperationalError:
            engine.dispose()
            pytest.skip("PostgreSQL not available for Kelly Watchlist integration tests")
        yield engine
        engine.dispose()

    @pytest.fixture(scope="class")
    def inspector(self, engine):
        return inspect(engine)

    @pytest.fixture(scope="function")
    def db_session(self):
        session = SessionLocal()
        yield session
        session.close()

    @pytest.fixture(scope="function")
    async def client(self, db_session: Session, inspector):
        tables = set(inspector.get_table_names(schema="public"))
        if "watchlist_items" not in tables or "watchlist_alert_rules" not in tables:
            pytest.skip("Watchlist tables are not available in the local database")

        user = db_session.execute(select(HLUser).order_by(HLUser.id.asc()).limit(1)).scalar_one_or_none()
        if user is None:
            pytest.skip("No hl_users rows available for Kelly Watchlist integration tests")

        app = create_test_app()

        async def override_current_user():
            return SimpleNamespace(id=user.id)

        app.dependency_overrides[get_current_hl_user] = override_current_user

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac, user.id

    @pytest.mark.asyncio
    async def test_watchlist_round_trip(self, client, db_session: Session):
        client, user_id = client

        db_session.execute(
            delete(KellyWatchlistItem).where(
                KellyWatchlistItem.user_id == user_id,
                KellyWatchlistItem.proxy_wallet == self.TEST_WALLET,
            )
        )
        db_session.commit()

        response = await client.post(
            "/api/v1/kelly/watchlist",
            json={"proxy_wallet": self.TEST_WALLET},
        )
        assert response.status_code == 200
        created = response.json()
        watchlist_item_id = created["watchlist_item_id"]
        assert created["created"] is True

        summary_response = await client.get("/api/v1/kelly/watchlist/summary")
        assert summary_response.status_code == 200
        assert summary_response.json()["tracked_entities_count"] >= 1

        list_response = await client.get("/api/v1/kelly/watchlist")
        assert list_response.status_code == 200
        list_body = list_response.json()
        assert any(item["watchlist_item_id"] == watchlist_item_id for item in list_body["items"])

        search_response = await client.get(
            "/api/v1/kelly/watchlist/search",
            params={"q": self.TEST_WALLET, "limit": 5},
        )
        assert search_response.status_code == 200
        search_items = search_response.json()["items"]
        assert search_items
        assert search_items[0]["entity"]["proxy_wallet"] == self.TEST_WALLET
        assert search_items[0]["already_in_watchlist"] is True

        alerts_before = await client.get(f"/api/v1/kelly/watchlist/{watchlist_item_id}/alerts")
        assert alerts_before.status_code == 200
        assert alerts_before.json()["alerts"]["large_trade"]["enabled"] is False

        update_payload = {
            "alerts": {
                "large_trade": {"enabled": True, "threshold_amount": 1000},
                "pnl_change": {"enabled": True, "threshold_amount": 500},
            },
            "channels": {
                "in_app": {"enabled": True},
                "telegram": {"enabled": False},
            },
        }
        alerts_update = await client.put(
            f"/api/v1/kelly/watchlist/{watchlist_item_id}/alerts",
            json=update_payload,
        )
        assert alerts_update.status_code == 200
        assert alerts_update.json() == {"watchlist_item_id": watchlist_item_id, "saved": True}

        alerts_after = await client.get(f"/api/v1/kelly/watchlist/{watchlist_item_id}/alerts")
        assert alerts_after.status_code == 200
        alerts_after_body = alerts_after.json()
        assert alerts_after_body["alerts"]["large_trade"]["enabled"] is True
        assert alerts_after_body["alerts"]["large_trade"]["threshold_amount"] == 1000.0
        assert alerts_after_body["channels"]["in_app"]["enabled"] is True

        delete_response = await client.delete(f"/api/v1/kelly/watchlist/{watchlist_item_id}")
        assert delete_response.status_code == 200
        assert delete_response.json() == {"watchlist_item_id": watchlist_item_id, "deleted": True}
