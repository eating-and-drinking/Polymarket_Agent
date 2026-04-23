"""Executor real database integration tests."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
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
from executor.core.database import Base
from executor.core.settings import get_settings as get_executor_settings
from executor.main import create_app as create_executor_app
from executor.models.account import ExecutorAccount
from executor.models.callback import ExecutorCallbackDelivery
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask
from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.runtime.manager import ExecutorRuntimeManager
from executor.schemas.account import (
    ExecutorAccountIdentity,
    ExecutorAccountSyncRequest,
    ExecutorClobCredentials,
)
from executor.schemas.order import ExecutorOrderSubmitRequest
from executor.schemas.task import ExecutorTaskCommandRequest, ExecutorTaskSyncRequest
from executor.services.account_service import ExecutorAccountService
from executor.services.callback_service import ExecutorCallbackService
from executor.services.command_service import ExecutorCommandService
from executor.services.event_service import ExecutorEventService
from executor.services.task_service import ExecutorTaskService


EXECUTOR_TEST_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test"


@asynccontextmanager
async def executor_db_session_ctx():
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


def _account_sync_request() -> ExecutorAccountSyncRequest:
    return ExecutorAccountSyncRequest(
        idempotency_key="kelly-account-sync-42-77-v3",
        user_id=42,
        polymarket_account_id=77,
        wallet_binding_id=11,
        execution_provider="uk_polymarket",
        execution_region="uk",
        account=ExecutorAccountIdentity(
            privy_wallet_id="privy-wallet-42",
            privy_wallet_address="0xabc123",
            polymarket_signer_address="0xsigner",
            polymarket_funder_address="0xfunder",
            signature_type=2,
            enabled_status="enabled",
            funding_status="deposit_confirmed",
            trade_ready_status="trade_ready",
            execution_auth_status="authorized",
        ),
        clob_credentials=ExecutorClobCredentials(
            api_key="enc-key",
            api_secret="enc-secret",
            api_passphrase="enc-passphrase",
            derived_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
            last_verified_at=datetime(2026, 4, 22, 10, 5, tzinfo=UTC),
            credentials_version="clob-v3",
        ),
    )


def _task_sync_request(execution_account_id: str) -> ExecutorTaskSyncRequest:
    return ExecutorTaskSyncRequest(
        idempotency_key="kelly-task-sync-42-301-v2",
        user_id=42,
        kelly_task_id=301,
        execution_account_id=execution_account_id,
        target_type="wallet",
        target_id="0xsource_wallet",
        task_status="draft",
        config_snapshot={"copy_mode": "fixed_amount", "min_per_trade": 1},
    )


@pytest.mark.asyncio
async def test_account_and_task_sync_persist_rows():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())

        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        account_row = await executor_db_session.scalar(
            select(ExecutorAccount).where(ExecutorAccount.execution_account_id == account_payload.execution_account_id)
        )
        task_row = await executor_db_session.scalar(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == task_payload.execution_task_id)
        )

        assert account_row is not None
        assert account_row.account_sync_status == "synced"
        assert task_row is not None
        assert task_row.execution_status == "synced"
        assert task_row.kelly_task_id == 301


@pytest.mark.asyncio
async def test_order_command_persists_events_and_callback_deliveries_in_real_db():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        http_client = MagicMock()
        http_client.post = AsyncMock(return_value=httpx.Response(200, json={"accepted": True}))
        callback_service = ExecutorCallbackService(db=executor_db_session, http_client=http_client)
        event_service = ExecutorEventService(db=executor_db_session, callback_service=callback_service)
        order_executor = AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
        provider = ExecutorPolymarketProvider(order_executor=order_executor)
        command_service = ExecutorCommandService(
            db=executor_db_session,
            event_service=event_service,
            runtime_manager=ExecutorRuntimeManager(db=executor_db_session),
            provider=provider,
        )

        await command_service.start_task(
            task_payload.execution_task_id,
            ExecutorTaskCommandRequest(
                idempotency_key="kelly-task-start-301-v1",
                user_id=42,
                kelly_task_id=301,
            ),
        )
        await command_service.submit_order(
            task_payload.execution_task_id,
            ExecutorOrderSubmitRequest(
                idempotency_key="kelly-order-301-001",
                user_id=42,
                kelly_task_id=301,
                source="PORTFOLIO_POSITION(889)",
                order={
                    "token_id": "123456",
                    "side": "SELL",
                    "price": 0.41,
                    "size": 12.5,
                    "market_id": "mkt_001",
                    "condition_id": "cond_001",
                    "outcome": "YES",
                },
            ),
        )

        events = (
            await executor_db_session.execute(
                select(ExecutorEvent)
                .where(ExecutorEvent.execution_task_id == task_payload.execution_task_id)
                .order_by(ExecutorEvent.occurred_at.asc(), ExecutorEvent.id.asc())
            )
        ).scalars().all()
        deliveries = (
            await executor_db_session.execute(
                select(ExecutorCallbackDelivery)
                .where(ExecutorCallbackDelivery.event_id.in_([event.event_id for event in events]))
                .order_by(ExecutorCallbackDelivery.id.asc())
            )
        ).scalars().all()
        refreshed_task = await executor_db_session.scalar(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == task_payload.execution_task_id)
        )

        assert [event.event_type for event in events] == [
            "execution_task.accepted",
            "copy_trade.queued",
            "copy_trade.submitted",
            "copy_trade.executed",
        ]
        assert len(deliveries) == 4
        assert refreshed_task is not None
        assert refreshed_task.execution_status == "active"
        assert refreshed_task.last_event_type == "copy_trade.executed"


@pytest.mark.asyncio
async def test_start_and_stop_commands_update_summary_and_event_stream_in_real_db():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        callback_service = ExecutorCallbackService(db=executor_db_session, http_client=MagicMock())
        event_service = ExecutorEventService(db=executor_db_session, callback_service=callback_service)
        command_service = ExecutorCommandService(
            db=executor_db_session,
            event_service=event_service,
            runtime_manager=ExecutorRuntimeManager(db=executor_db_session),
            provider=MagicMock(),
        )

        await command_service.start_task(
            task_payload.execution_task_id,
            ExecutorTaskCommandRequest(
                idempotency_key="kelly-task-start-301-v1",
                user_id=42,
                kelly_task_id=301,
            ),
        )
        summary_after_start = await event_service.get_task_summary(task_payload.execution_task_id)

        await command_service.stop_task(
            task_payload.execution_task_id,
            ExecutorTaskCommandRequest(
                idempotency_key="kelly-task-stop-301-v1",
                user_id=42,
                kelly_task_id=301,
            ),
        )
        summary_after_stop = await event_service.get_task_summary(task_payload.execution_task_id)
        events = await event_service.get_task_events(task_payload.execution_task_id)

        assert summary_after_start.execution_status == "active"
        assert summary_after_stop.execution_status == "paused"
        assert [event.event_type for event in events.items] == [
            "execution_task.accepted",
            "execution_task.paused",
        ]


@pytest.mark.asyncio
async def test_failed_callback_deliveries_become_dead_letters_in_real_db():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        failing_http = MagicMock()
        failing_http.post = AsyncMock(side_effect=httpx.HTTPError("kelly unavailable"))
        callback_service = ExecutorCallbackService(db=executor_db_session, http_client=failing_http)
        event_service = ExecutorEventService(db=executor_db_session, callback_service=callback_service)
        provider = ExecutorPolymarketProvider(
            order_executor=AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
        )
        command_service = ExecutorCommandService(
            db=executor_db_session,
            event_service=event_service,
            runtime_manager=ExecutorRuntimeManager(db=executor_db_session),
            provider=provider,
        )

        await command_service.submit_order(
            task_payload.execution_task_id,
            ExecutorOrderSubmitRequest(
                idempotency_key="kelly-order-301-deadletter",
                user_id=42,
                kelly_task_id=301,
                source="PORTFOLIO_POSITION(889)",
                order={
                    "token_id": "123456",
                    "side": "SELL",
                    "price": 0.41,
                    "size": 12.5,
                    "market_id": "mkt_001",
                    "condition_id": "cond_001",
                    "outcome": "YES",
                },
            ),
        )

        deliveries = (
            await executor_db_session.execute(
                select(ExecutorCallbackDelivery)
                .where(ExecutorCallbackDelivery.delivery_status == "pending")
                .order_by(ExecutorCallbackDelivery.id.asc())
            )
        ).scalars().all()
        assert len(deliveries) == 3

        for delivery in deliveries:
            for _ in range(3):
                await callback_service.dispatch_delivery(delivery)

        dead_letters = (
            await executor_db_session.execute(
                select(ExecutorCallbackDelivery).where(ExecutorCallbackDelivery.dead_lettered.is_(True))
            )
        ).scalars().all()

        assert len(dead_letters) == 3


@pytest.mark.asyncio
async def test_real_internal_api_order_flow_persists_to_db_and_reaches_kelly_callback():
    async with executor_db_session_ctx() as executor_db_session:
        kelly_app = FastAPI()
        kelly_app.include_router(kelly_router, prefix="/api/v1/kelly")
        kelly_callback_service = MagicMock()
        kelly_callback_service.handle_callback = AsyncMock(
            return_value={"accepted": True, "duplicate": False, "request_id": "req_kelly_001"}
        )

        async def override_kelly_callback_service():
            return kelly_callback_service

        kelly_app.dependency_overrides[get_execution_callback_service] = override_kelly_callback_service

        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        previous_kelly_key = kelly_settings.KELLY_UK_CALLBACK_API_KEY
        previous_executor_key = get_executor_settings().KELLY_CALLBACK_API_KEY
        previous_executor_base = get_executor_settings().KELLY_BASE_URL
        kelly_settings.KELLY_UK_CALLBACK_API_KEY = "shared-callback-key"
        get_executor_settings().KELLY_CALLBACK_API_KEY = "shared-callback-key"
        get_executor_settings().KELLY_BASE_URL = "http://kelly.test"

        try:
            executor_app = create_executor_app()
            transport = httpx.ASGITransport(app=kelly_app)

            from executor.api import internal as internal_api
            from executor.provider.polymarket import ExecutorPolymarketProvider

            original_async_session_local = internal_api.AsyncSessionLocal
            original_provider_cls = internal_api.ExecutorPolymarketProvider
            internal_api.AsyncSessionLocal = lambda: _FixedSessionContext(executor_db_session)
            internal_api.ExecutorPolymarketProvider = lambda: ExecutorPolymarketProvider(
                order_executor=AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
            )
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=executor_app),
                    base_url="http://executor.test",
                ) as executor_client, httpx.AsyncClient(
                    transport=transport,
                    base_url="http://kelly.test",
                ) as kelly_client:
                    response = await executor_client.post(
                        f"/internal/execution/tasks/{task_payload.execution_task_id}/orders",
                        headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                        json={
                            "idempotency_key": "kelly-order-301-api-001",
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
                    assert response.status_code == 200

                    callback_service = ExecutorCallbackService(db=executor_db_session, http_client=kelly_client)
                    deliveries = (
                        await executor_db_session.execute(
                            select(ExecutorCallbackDelivery).order_by(ExecutorCallbackDelivery.id.asc())
                        )
                    ).scalars().all()
                    for delivery in deliveries:
                        await callback_service.dispatch_delivery(delivery)
            finally:
                internal_api.AsyncSessionLocal = original_async_session_local
                internal_api.ExecutorPolymarketProvider = original_provider_cls

            events = (
                await executor_db_session.execute(
                    select(ExecutorEvent)
                    .where(ExecutorEvent.execution_task_id == task_payload.execution_task_id)
                    .order_by(ExecutorEvent.occurred_at.asc(), ExecutorEvent.id.asc())
                )
            ).scalars().all()
            assert [event.event_type for event in events] == [
                "copy_trade.queued",
                "copy_trade.submitted",
                "copy_trade.executed",
            ]
            assert kelly_callback_service.handle_callback.await_count == 3
        finally:
            kelly_settings.KELLY_UK_CALLBACK_API_KEY = previous_kelly_key
            get_executor_settings().KELLY_CALLBACK_API_KEY = previous_executor_key
            get_executor_settings().KELLY_BASE_URL = previous_executor_base


@pytest.mark.asyncio
async def test_real_internal_api_start_stop_decommission_flow_updates_summary_and_events():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        executor_app = create_executor_app()
        from executor.api import internal as internal_api

        original_async_session_local = internal_api.AsyncSessionLocal
        internal_api.AsyncSessionLocal = lambda: _FixedSessionContext(executor_db_session)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=executor_app),
                base_url="http://executor.test",
            ) as executor_client:
                start_response = await executor_client.post(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/commands/start",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                    json={"idempotency_key": "start-api-001", "user_id": 42, "kelly_task_id": 301},
                )
                stop_response = await executor_client.post(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/commands/stop",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                    json={"idempotency_key": "stop-api-001", "user_id": 42, "kelly_task_id": 301},
                )
                decommission_response = await executor_client.post(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/commands/decommission",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                    json={
                        "idempotency_key": "decommission-api-001",
                        "user_id": 42,
                        "kelly_task_id": 301,
                        "close_positions_requested": False,
                    },
                )
                summary_response = await executor_client.get(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                )
                events_response = await executor_client.get(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/events",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                )

            assert start_response.status_code == 200
            assert stop_response.status_code == 200
            assert decommission_response.status_code == 200
            assert summary_response.status_code == 200
            assert summary_response.json()["execution_status"] == "terminated"
            assert [item["event_type"] for item in events_response.json()["items"]] == [
                "execution_task.accepted",
                "execution_task.paused",
                "execution_task.terminated",
            ]
        finally:
            internal_api.AsyncSessionLocal = original_async_session_local


@pytest.mark.asyncio
async def test_real_internal_api_order_returns_409_after_decommission():
    async with executor_db_session_ctx() as executor_db_session:
        account_service = ExecutorAccountService(db=executor_db_session)
        account_payload = await account_service.sync_account(_account_sync_request())
        task_service = ExecutorTaskService(db=executor_db_session)
        task_payload = await task_service.sync_task(_task_sync_request(account_payload.execution_account_id))

        executor_app = create_executor_app()
        from executor.api import internal as internal_api

        original_async_session_local = internal_api.AsyncSessionLocal
        original_provider_cls = internal_api.ExecutorPolymarketProvider
        internal_api.AsyncSessionLocal = lambda: _FixedSessionContext(executor_db_session)
        internal_api.ExecutorPolymarketProvider = lambda: ExecutorPolymarketProvider(
            order_executor=AsyncMock(return_value={"orderID": "ord_001", "transaction_hash": "0xabc"})
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=executor_app),
                base_url="http://executor.test",
            ) as executor_client:
                decommission_response = await executor_client.post(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/commands/decommission",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                    json={
                        "idempotency_key": "decommission-before-conflict",
                        "user_id": 42,
                        "kelly_task_id": 301,
                        "close_positions_requested": False,
                    },
                )
                order_response = await executor_client.post(
                    f"/internal/execution/tasks/{task_payload.execution_task_id}/orders",
                    headers={"X-API-Key": get_executor_settings().EXECUTOR_INTERNAL_API_KEY},
                    json={
                        "idempotency_key": "order-after-decommission",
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

            assert decommission_response.status_code == 200
            assert order_response.status_code == 409
        finally:
            internal_api.AsyncSessionLocal = original_async_session_local
            internal_api.ExecutorPolymarketProvider = original_provider_cls


class _FixedSessionContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False
