"""Live executor app integration against a real configured test database."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings as kelly_settings
from app.kelly.api.execution import get_execution_callback_service
from app.kelly.api.router import router as kelly_router
from executor.core.database import Base, AsyncSessionLocal, configure_executor_database, dispose_executor_database
from executor.core.settings import get_settings
from executor.main import create_app
from executor.models.account import ExecutorAccount
from executor.models.callback import ExecutorCallbackDelivery
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask


EXECUTOR_TEST_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test"


@pytest.mark.asyncio
async def test_real_executor_app_uses_configured_database_for_sync_endpoints():
    engine = create_async_engine(EXECUTOR_TEST_DATABASE_URL, future=True, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    configure_executor_database(EXECUTOR_TEST_DATABASE_URL)
    try:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://executor.test",
        ) as client:
            account_response = await client.post(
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

            task_response = await client.post(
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

        async with AsyncSessionLocal() as session:
            account = await session.scalar(
                select(ExecutorAccount).where(ExecutorAccount.execution_account_id == execution_account_id)
            )
            task = await session.scalar(
                select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
            )

        assert account is not None
        assert task is not None
        assert task.kelly_task_id == 301
    finally:
        await dispose_executor_database()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.mark.asyncio
async def test_real_executor_app_order_flow_hits_real_kelly_callback_route():
    engine = create_async_engine(EXECUTOR_TEST_DATABASE_URL, future=True, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    configure_executor_database(EXECUTOR_TEST_DATABASE_URL)
    previous_kelly_key = kelly_settings.KELLY_UK_CALLBACK_API_KEY
    previous_executor_key = get_settings().KELLY_CALLBACK_API_KEY
    previous_executor_base = get_settings().KELLY_BASE_URL
    kelly_settings.KELLY_UK_CALLBACK_API_KEY = "shared-callback-key"
    get_settings().KELLY_CALLBACK_API_KEY = "shared-callback-key"
    get_settings().KELLY_BASE_URL = "http://kelly.test"

    kelly_app = FastAPI()
    kelly_app.include_router(kelly_router, prefix="/api/v1/kelly")
    kelly_callback_service = type("KellyCallbackMock", (), {})()
    kelly_callback_service.handle_callback = AsyncMock(
        return_value={"accepted": True, "duplicate": False, "request_id": "req_kelly_001"}
    )

    async def override_kelly_callback_service():
        return kelly_callback_service

    kelly_app.dependency_overrides[get_execution_callback_service] = override_kelly_callback_service

    try:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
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
            execution_task_id = task_response.json()["execution_task_id"]

            from executor.api import internal as internal_api
            from executor.provider.polymarket import ExecutorPolymarketProvider

            original_provider_cls = internal_api.ExecutorPolymarketProvider
            internal_api.ExecutorPolymarketProvider = lambda: ExecutorPolymarketProvider(
                order_executor=AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
            )
            try:
                response = await executor_client.post(
                    f"/internal/execution/tasks/{execution_task_id}/orders",
                    headers={"X-API-Key": "executor-internal-key-change-in-production"},
                    json={
                        "idempotency_key": "kelly-order-live-001",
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
            finally:
                internal_api.ExecutorPolymarketProvider = original_provider_cls

            assert response.status_code == 200

        async with AsyncSessionLocal() as session:
            deliveries = (
                await session.execute(
                    select(ExecutorCallbackDelivery).order_by(ExecutorCallbackDelivery.id.asc())
                )
            ).scalars().all()
            events = (
                await session.execute(
                    select(ExecutorEvent).order_by(ExecutorEvent.id.asc())
                )
            ).scalars().all()

        assert len(events) == 3
        assert len(deliveries) == 3

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=kelly_app),
            base_url="http://kelly.test",
        ) as kelly_client:
            from executor.services.callback_service import ExecutorCallbackService

            async with AsyncSessionLocal() as session:
                callback_service = ExecutorCallbackService(db=session, http_client=kelly_client)
                for delivery in deliveries:
                    await callback_service.dispatch_delivery(delivery)

        assert kelly_callback_service.handle_callback.await_count == 3
    finally:
        kelly_settings.KELLY_UK_CALLBACK_API_KEY = previous_kelly_key
        get_settings().KELLY_CALLBACK_API_KEY = previous_executor_key
        get_settings().KELLY_BASE_URL = previous_executor_base
        await dispose_executor_database()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()
