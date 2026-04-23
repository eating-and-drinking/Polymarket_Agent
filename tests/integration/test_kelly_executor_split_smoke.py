"""Top-level smoke test for the Kelly <-> executor split path."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings as kelly_settings
from app.kelly.api.execution import get_execution_callback_service
from app.kelly.api.router import router as kelly_router
from executor.core.database import Base, configure_executor_database, dispose_executor_database
from executor.core.settings import get_settings as get_executor_settings
from executor.main import create_app as create_executor_app
from executor.models.account import ExecutorAccount
from executor.models.callback import ExecutorCallbackDelivery
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask


EXECUTOR_TEST_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test"


@asynccontextmanager
async def _executor_db():
    engine = create_async_engine(EXECUTOR_TEST_DATABASE_URL, future=True, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with session_factory() as session:
            yield session
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.mark.asyncio
async def test_kelly_executor_split_smoke():
    async with _executor_db() as session:
        configure_executor_database(EXECUTOR_TEST_DATABASE_URL)

        previous_kelly_key = kelly_settings.KELLY_UK_CALLBACK_API_KEY
        previous_executor_key = get_executor_settings().KELLY_CALLBACK_API_KEY
        previous_executor_base = get_executor_settings().KELLY_BASE_URL
        kelly_settings.KELLY_UK_CALLBACK_API_KEY = "shared-callback-key"
        get_executor_settings().KELLY_CALLBACK_API_KEY = "shared-callback-key"
        get_executor_settings().KELLY_BASE_URL = "http://kelly.test"

        try:
            kelly_app = FastAPI()
            kelly_app.include_router(kelly_router, prefix="/api/v1/kelly")
            kelly_callback_service = type("KellyCallbackMock", (), {})()
            kelly_callback_service.handle_callback = AsyncMock(
                return_value={"accepted": True, "duplicate": False, "request_id": "req_kelly_001"}
            )

            async def override_kelly_callback_service():
                return kelly_callback_service

            kelly_app.dependency_overrides[get_execution_callback_service] = override_kelly_callback_service

            executor_app = create_executor_app()

            from executor.api import internal as internal_api
            from executor.provider.polymarket import ExecutorPolymarketProvider

            original_async_session_local = internal_api.AsyncSessionLocal
            original_provider_cls = internal_api.ExecutorPolymarketProvider
            internal_api.AsyncSessionLocal = lambda: _FixedSessionContext(session)
            internal_api.ExecutorPolymarketProvider = lambda: ExecutorPolymarketProvider(
                order_executor=AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
            )
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=executor_app),
                    base_url="http://executor.test",
                ) as executor_client:
                    account_response = await executor_client.post(
                        "/internal/execution/accounts/sync",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                        json={
                            "idempotency_key": "kelly-account-sync-42-77-v3",
                            "user_id": 42,
                            "polymarket_account_id": 77,
                            "wallet_binding_id": 11,
                            "execution_provider": "uk_polymarket",
                            "execution_region": "uk",
                            "account": {
                                "privy_wallet_id": "privy-wallet-42",
                                "privy_wallet_address": "0xabc123",
                                "polymarket_signer_address": "0xsigner",
                                "polymarket_funder_address": "0xfunder",
                                "signature_type": 2,
                                "enabled_status": "enabled",
                                "funding_status": "deposit_confirmed",
                                "trade_ready_status": "trade_ready",
                                "execution_auth_status": "authorized",
                            },
                            "clob_credentials": {
                                "api_key": "enc-key",
                                "api_secret": "enc-secret",
                                "api_passphrase": "enc-passphrase",
                                "derived_at": datetime(2026, 4, 22, 10, 0, tzinfo=UTC).isoformat(),
                                "last_verified_at": datetime(2026, 4, 22, 10, 5, tzinfo=UTC).isoformat(),
                                "credentials_version": "clob-v3",
                            },
                        },
                    )
                    assert account_response.status_code == 200
                    execution_account_id = account_response.json()["execution_account_id"]

                    task_response = await executor_client.post(
                        "/internal/execution/tasks/sync",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                        json={
                            "idempotency_key": "kelly-task-sync-42-301-v2",
                            "user_id": 42,
                            "kelly_task_id": 301,
                            "execution_account_id": execution_account_id,
                            "target_type": "wallet",
                            "target_id": "0xsource_wallet",
                            "task_status": "draft",
                            "config_snapshot": {"copy_mode": "fixed_amount"},
                        },
                    )
                    assert task_response.status_code == 200
                    execution_task_id = task_response.json()["execution_task_id"]

                    start_response = await executor_client.post(
                        f"/internal/execution/tasks/{execution_task_id}/commands/start",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                        json={"idempotency_key": "start-smoke-001", "user_id": 42, "kelly_task_id": 301},
                    )
                    assert start_response.status_code == 200

                    order_response = await executor_client.post(
                        f"/internal/execution/tasks/{execution_task_id}/orders",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                        json={
                            "idempotency_key": "order-smoke-001",
                            "user_id": 42,
                            "kelly_task_id": 301,
                            "source": "PORTFOLIO_POSITION(889)",
                            "order": {
                                "token_id": "123456",
                                "side": "SELL",
                                "price": 0.41,
                                "size": 12.5,
                                "market_id": "mkt_001",
                                "condition_id": "cond_001",
                                "outcome": "YES",
                            },
                        },
                    )
                    assert order_response.status_code == 200

                    summary_response = await executor_client.get(
                        f"/internal/execution/tasks/{execution_task_id}",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                    )
                    events_response = await executor_client.get(
                        f"/internal/execution/tasks/{execution_task_id}/events",
                        headers={"X-API-Key": "executor-internal-key-change-in-production"},
                    )

                assert summary_response.status_code == 200
                assert summary_response.json()["execution_status"] == "active"
                assert [item["event_type"] for item in events_response.json()["items"]] == [
                    "execution_task.accepted",
                    "copy_trade.queued",
                    "copy_trade.submitted",
                    "copy_trade.executed",
                ]
            finally:
                internal_api.AsyncSessionLocal = original_async_session_local
                internal_api.ExecutorPolymarketProvider = original_provider_cls

            accounts = (await session.execute(select(ExecutorAccount))).scalars().all()
            tasks = (await session.execute(select(ExecutorTask))).scalars().all()
            events = (await session.execute(select(ExecutorEvent).order_by(ExecutorEvent.id.asc()))).scalars().all()
            deliveries = (
                await session.execute(select(ExecutorCallbackDelivery).order_by(ExecutorCallbackDelivery.id.asc()))
            ).scalars().all()

            assert len(accounts) == 1
            assert len(tasks) == 1
            assert len(events) == 4
            assert len(deliveries) == 4
        finally:
            kelly_settings.KELLY_UK_CALLBACK_API_KEY = previous_kelly_key
            get_executor_settings().KELLY_CALLBACK_API_KEY = previous_executor_key
            get_executor_settings().KELLY_BASE_URL = previous_executor_base
            await dispose_executor_database()


class _FixedSessionContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False
