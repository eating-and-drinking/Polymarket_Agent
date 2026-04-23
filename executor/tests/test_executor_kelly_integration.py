"""End-to-end integration tests between executor and Kelly callback ingress."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import settings as kelly_settings
from app.kelly.api.execution import get_execution_callback_service
from app.kelly.api.router import router as kelly_router
from executor.api.internal import get_command_service, get_event_service
from executor.core.settings import get_settings as get_executor_settings
from executor.main import create_app as create_executor_app
from executor.models.callback import ExecutorCallbackDelivery
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask
from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.runtime.manager import ExecutorRuntimeManager
from executor.schemas.order import ExecutorOrderSubmitRequest
from executor.services.callback_service import ExecutorCallbackService
from executor.services.command_service import ExecutorCommandService
from executor.services.event_service import ExecutorEventService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


class _FakeExecutorDB:
    def __init__(self, task, account_snapshot):
        self.task = task
        self.account = SimpleNamespace(
            execution_account_id=task.execution_account_id,
            account_snapshot=account_snapshot,
        )
        self.events: list[ExecutorEvent] = []
        self.deliveries: list[ExecutorCallbackDelivery] = []
        self.commits = 0

    def add(self, obj):
        if isinstance(obj, ExecutorEvent):
            self.events.append(obj)
        elif isinstance(obj, ExecutorCallbackDelivery):
            self.deliveries.append(obj)

    async def flush(self):
        return None

    async def commit(self):
        self.commits += 1

    async def refresh(self, obj):
        return None

    async def execute(self, stmt):
        entity = stmt.column_descriptions[0].get("entity")
        if entity is ExecutorEvent:
            criterion_text = " ".join(str(item) for item in getattr(stmt, "_where_criteria", ()))
            if "executor_events.event_id" in criterion_text:
                target = None
                for event in self.events:
                    if event.event_id in criterion_text:
                        target = event
                        break
                return _scalar_result(target)
            result = MagicMock()
            result.scalars.return_value.all.return_value = [
                event for event in self.events if event.execution_task_id == self.task.execution_task_id
            ]
            return result
        if entity is ExecutorTask:
            return _scalar_result(self.task)
        if getattr(entity, "__name__", "") == "ExecutorAccount":
            return _scalar_result(self.account)
        raise AssertionError(f"unexpected statement entity: {entity}")


@pytest.mark.asyncio
async def test_submit_order_end_to_end_reaches_kelly_callback_route():
    kelly_app = FastAPI()
    kelly_app.include_router(kelly_router, prefix="/api/v1/kelly")
    kelly_callback_service = MagicMock()
    kelly_callback_service.handle_callback = AsyncMock(
        return_value={"accepted": True, "duplicate": False, "request_id": "req_kelly_001"}
    )

    async def override_kelly_callback_service():
        return kelly_callback_service

    kelly_app.dependency_overrides[get_execution_callback_service] = override_kelly_callback_service

    previous_kelly_key = kelly_settings.KELLY_UK_CALLBACK_API_KEY
    executor_settings = get_executor_settings()
    previous_executor_key = executor_settings.KELLY_CALLBACK_API_KEY
    previous_executor_base_url = executor_settings.KELLY_BASE_URL
    kelly_settings.KELLY_UK_CALLBACK_API_KEY = "shared-callback-key"
    executor_settings.KELLY_CALLBACK_API_KEY = "shared-callback-key"
    executor_settings.KELLY_BASE_URL = "http://kelly.test"

    try:
        account_snapshot = {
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
                "credentials_version": "clob-v3",
            },
        }
        task = SimpleNamespace(
            id=1,
            user_id=42,
            kelly_task_id=301,
            execution_account_id="uk_acc_001",
            execution_task_id="uk_task_001",
            target_type="wallet",
            target_id="0xsource_wallet",
            task_status="running",
            execution_status="active",
            config_snapshot={"copy_mode": "fixed_amount"},
            last_event_id=None,
            last_event_type=None,
            last_event_at=None,
            last_error_code=None,
            last_error_message=None,
        )
        fake_db = _FakeExecutorDB(task, account_snapshot)
        transport = httpx.ASGITransport(app=kelly_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kelly.test") as kelly_client:
            callback_service = ExecutorCallbackService(db=fake_db, http_client=kelly_client)
            event_service = ExecutorEventService(db=fake_db, callback_service=callback_service)
            custody_service = MagicMock()
            custody_service.execute_order = AsyncMock(
                return_value={"orderID": "ord_001", "transaction_hash": "0xabc"}
            )
            provider = ExecutorPolymarketProvider(custody_service=custody_service)
            runtime_manager = ExecutorRuntimeManager()
            command_service = ExecutorCommandService(
                db=fake_db,
                event_service=event_service,
                runtime_manager=runtime_manager,
                provider=provider,
            )

            await command_service.submit_order(
                "uk_task_001",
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

            assert len(fake_db.events) == 3
            assert len(fake_db.deliveries) == 3

            for delivery in fake_db.deliveries:
                await callback_service.dispatch_delivery(delivery)
                assert delivery.delivery_status == "delivered"

        assert kelly_callback_service.handle_callback.await_count == 3
        first_envelope = kelly_callback_service.handle_callback.await_args_list[0].kwargs["envelope"]
        assert first_envelope["execution_task_id"] == "uk_task_001"
        assert first_envelope["user_id"] == 42
        assert first_envelope["event_type"] == "copy_trade.queued"
    finally:
        kelly_settings.KELLY_UK_CALLBACK_API_KEY = previous_kelly_key
        executor_settings.KELLY_CALLBACK_API_KEY = previous_executor_key
        executor_settings.KELLY_BASE_URL = previous_executor_base_url


@pytest.mark.asyncio
async def test_executor_internal_order_api_reaches_kelly_callback_route():
    kelly_app = FastAPI()
    kelly_app.include_router(kelly_router, prefix="/api/v1/kelly")
    kelly_callback_service = MagicMock()
    kelly_callback_service.handle_callback = AsyncMock(
        return_value={"accepted": True, "duplicate": False, "request_id": "req_kelly_001"}
    )

    async def override_kelly_callback_service():
        return kelly_callback_service

    kelly_app.dependency_overrides[get_execution_callback_service] = override_kelly_callback_service

    previous_kelly_key = kelly_settings.KELLY_UK_CALLBACK_API_KEY
    executor_settings = get_executor_settings()
    previous_executor_key = executor_settings.KELLY_CALLBACK_API_KEY
    previous_executor_base_url = executor_settings.KELLY_BASE_URL
    kelly_settings.KELLY_UK_CALLBACK_API_KEY = "shared-callback-key"
    executor_settings.KELLY_CALLBACK_API_KEY = "shared-callback-key"
    executor_settings.KELLY_BASE_URL = "http://kelly.test"

    try:
        account_snapshot = {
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
                "credentials_version": "clob-v3",
            },
        }
        task = SimpleNamespace(
            id=1,
            user_id=42,
            kelly_task_id=301,
            execution_account_id="uk_acc_001",
            execution_task_id="uk_task_001",
            target_type="wallet",
            target_id="0xsource_wallet",
            task_status="running",
            execution_status="active",
            config_snapshot={"copy_mode": "fixed_amount"},
            last_event_id=None,
            last_event_type=None,
            last_event_at=None,
            last_error_code=None,
            last_error_message=None,
        )
        fake_db = _FakeExecutorDB(task, account_snapshot)
        transport = httpx.ASGITransport(app=kelly_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kelly.test") as kelly_client:
            callback_service = ExecutorCallbackService(db=fake_db, http_client=kelly_client)
            event_service = ExecutorEventService(db=fake_db, callback_service=callback_service)
            custody_service = MagicMock()
            custody_service.execute_order = AsyncMock(
                return_value={"orderID": "ord_001", "transaction_hash": "0xabc"}
            )
            command_service = ExecutorCommandService(
                db=fake_db,
                event_service=event_service,
                runtime_manager=ExecutorRuntimeManager(),
                provider=ExecutorPolymarketProvider(custody_service=custody_service),
            )

            executor_app = create_executor_app()

            async def override_command_service():
                yield command_service

            executor_app.dependency_overrides[get_command_service] = override_command_service

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=executor_app),
                base_url="http://executor.test",
            ) as executor_client:
                response = await executor_client.post(
                    "/internal/execution/tasks/uk_task_001/orders",
                    headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
                    json={
                        "idempotency_key": "kelly-order-301-002",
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
            assert len(fake_db.deliveries) == 3

            for delivery in fake_db.deliveries:
                await callback_service.dispatch_delivery(delivery)
                assert delivery.delivery_status == "delivered"

        assert kelly_callback_service.handle_callback.await_count == 3
    finally:
        kelly_settings.KELLY_UK_CALLBACK_API_KEY = previous_kelly_key
        executor_settings.KELLY_CALLBACK_API_KEY = previous_executor_key
        executor_settings.KELLY_BASE_URL = previous_executor_base_url


@pytest.mark.asyncio
async def test_start_and_stop_end_to_end_update_summary_and_event_stream():
    executor_settings = get_executor_settings()
    task = SimpleNamespace(
        id=1,
        user_id=42,
        kelly_task_id=301,
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
        target_type="wallet",
        target_id="0xsource_wallet",
        task_status="draft",
        execution_status="synced",
        config_snapshot={"copy_mode": "fixed_amount"},
        last_event_id=None,
        last_event_type=None,
        last_event_at=None,
        last_error_code=None,
        last_error_message=None,
        tombstoned_at=None,
        updated_at=None,
    )
    fake_db = _FakeExecutorDB(task, {"account": {}, "clob_credentials": {}})
    executor_app = create_executor_app()

    async def override_command_service():
        yield ExecutorCommandService(
            db=fake_db,
            event_service=ExecutorEventService(
                db=fake_db,
                callback_service=ExecutorCallbackService(db=fake_db, http_client=MagicMock()),
            ),
            runtime_manager=ExecutorRuntimeManager(db=fake_db),
            provider=MagicMock(),
        )

    async def override_event_service():
        yield ExecutorEventService(db=fake_db)

    executor_app.dependency_overrides[get_command_service] = override_command_service
    executor_app.dependency_overrides[get_event_service] = override_event_service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=executor_app),
        base_url="http://executor.test",
    ) as client:
        start_response = await client.post(
            "/internal/execution/tasks/uk_task_001/commands/start",
            headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
            json={"idempotency_key": "start-001", "user_id": 42, "kelly_task_id": 301},
        )
        summary_after_start = await client.get(
            "/internal/execution/tasks/uk_task_001",
            headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
        )
        stop_response = await client.post(
            "/internal/execution/tasks/uk_task_001/commands/stop",
            headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
            json={"idempotency_key": "stop-001", "user_id": 42, "kelly_task_id": 301},
        )
        summary_after_stop = await client.get(
            "/internal/execution/tasks/uk_task_001",
            headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
        )
        events_response = await client.get(
            "/internal/execution/tasks/uk_task_001/events",
            headers={"X-API-Key": executor_settings.EXECUTOR_INTERNAL_API_KEY},
        )

    assert start_response.status_code == 200
    assert stop_response.status_code == 200
    assert summary_after_start.json()["execution_status"] == "active"
    assert summary_after_stop.json()["execution_status"] == "paused"
    assert [item["event_type"] for item in events_response.json()["items"]] == [
        "execution_task.accepted",
        "execution_task.paused",
    ]


@pytest.mark.asyncio
async def test_order_end_to_end_failed_callbacks_become_dead_letters_after_retries():
    executor_settings = get_executor_settings()
    previous_max_attempts = executor_settings.EXECUTOR_CALLBACK_MAX_ATTEMPTS
    executor_settings.EXECUTOR_CALLBACK_MAX_ATTEMPTS = 2
    try:
        account_snapshot = {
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
                "credentials_version": "clob-v3",
            },
        }
        task = SimpleNamespace(
            id=1,
            user_id=42,
            kelly_task_id=301,
            execution_account_id="uk_acc_001",
            execution_task_id="uk_task_001",
            target_type="wallet",
            target_id="0xsource_wallet",
            task_status="running",
            execution_status="active",
            config_snapshot={"copy_mode": "fixed_amount"},
            last_event_id=None,
            last_event_type=None,
            last_event_at=None,
            last_error_code=None,
            last_error_message=None,
            tombstoned_at=None,
            updated_at=None,
        )
        fake_db = _FakeExecutorDB(task, account_snapshot)
        failing_http = MagicMock()
        failing_http.post = AsyncMock(side_effect=httpx.HTTPError("kelly unavailable"))
        callback_service = ExecutorCallbackService(db=fake_db, http_client=failing_http)
        event_service = ExecutorEventService(db=fake_db, callback_service=callback_service)
        custody_service = MagicMock()
        custody_service.execute_order = AsyncMock(
            return_value={"orderID": "ord_001", "transaction_hash": "0xabc"}
        )
        command_service = ExecutorCommandService(
            db=fake_db,
            event_service=event_service,
            runtime_manager=ExecutorRuntimeManager(db=fake_db),
            provider=ExecutorPolymarketProvider(custody_service=custody_service),
        )

        await command_service.submit_order(
            "uk_task_001",
            ExecutorOrderSubmitRequest(
                idempotency_key="kelly-order-deadletter-001",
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

        assert len(fake_db.deliveries) == 3

        for _ in range(2):
            for delivery in fake_db.deliveries:
                await callback_service.dispatch_delivery(delivery)

        assert all(delivery.delivery_status == "dead_letter" for delivery in fake_db.deliveries)
        assert all(delivery.dead_lettered is True for delivery in fake_db.deliveries)
    finally:
        executor_settings.EXECUTOR_CALLBACK_MAX_ATTEMPTS = previous_max_attempts
