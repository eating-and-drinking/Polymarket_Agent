"""Integration tests for Kelly UK client against the real executor ASGI app."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from executor.core.database import Base, configure_executor_database, dispose_executor_database
from executor.core.settings import get_settings as get_executor_settings
from executor.main import create_app as create_executor_app
from app.kelly.services.execution.uk_client import KellyUKExecutionClient


EXECUTOR_TEST_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test"


@asynccontextmanager
async def _executor_db():
    engine = create_async_engine(EXECUTOR_TEST_DATABASE_URL, future=True, poolclass=NullPool)
    async_sessionmaker(bind=engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.mark.asyncio
async def test_kelly_uk_client_roundtrip_against_executor_app():
    async with _executor_db():
        configure_executor_database(EXECUTOR_TEST_DATABASE_URL)
        app = create_executor_app()
        settings = get_executor_settings()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://executor.test",
        ) as client:
            uk_client = KellyUKExecutionClient(
                base_url="http://executor.test",
                api_key=settings.EXECUTOR_INTERNAL_API_KEY,
                client=client,
            )

            account_payload = await uk_client.sync_account(
                {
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
                }
            )
            assert account_payload["account_sync_status"] == "synced"

            task_payload = await uk_client.sync_task(
                {
                    "idempotency_key": "kelly-task-sync-42-301-v2",
                    "user_id": 42,
                    "kelly_task_id": 301,
                    "execution_account_id": account_payload["execution_account_id"],
                    "target_type": "wallet",
                    "target_id": "0xsource_wallet",
                    "task_status": "draft",
                    "config_snapshot": {"copy_mode": "fixed_amount"},
                }
            )
            execution_task_id = task_payload["execution_task_id"]
            assert task_payload["execution_status"] == "synced"

            start_payload = await uk_client.start_task(
                execution_task_id,
                {
                    "idempotency_key": "kelly-task-start-roundtrip",
                    "user_id": 42,
                    "kelly_task_id": 301,
                },
            )
            assert start_payload["execution_status"] == "accepted"

            stop_payload = await uk_client.stop_task(
                execution_task_id,
                {
                    "idempotency_key": "kelly-task-stop-roundtrip",
                    "user_id": 42,
                    "kelly_task_id": 301,
                },
            )
            assert stop_payload["execution_status"] == "paused"

            decommission_payload = await uk_client.decommission_task(
                execution_task_id,
                {
                    "idempotency_key": "kelly-task-decommission-roundtrip",
                    "user_id": 42,
                    "kelly_task_id": 301,
                    "close_positions_requested": False,
                },
            )
            assert decommission_payload["execution_status"] == "terminated"

            summary = await uk_client.get_task(execution_task_id)
            assert summary["execution_status"] == "terminated"

            events = await uk_client.get_task_events(execution_task_id)
            assert [item["event_type"] for item in events["items"]] == [
                "execution_task.accepted",
                "execution_task.paused",
                "execution_task.terminated",
            ]

        await dispose_executor_database()
