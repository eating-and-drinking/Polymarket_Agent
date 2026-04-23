"""Tests for executor internal API."""

import httpx
import pytest
from unittest.mock import AsyncMock

from executor.core.settings import get_settings
from executor.errors import ExecutorTaskConflictError, ExecutorTaskNotFoundError
from executor.api.internal import (
    get_account_service,
    get_command_service,
    get_event_service,
    get_task_service,
)
from executor.main import create_app


def _headers() -> dict[str, str]:
    settings = get_settings()
    return {"X-API-Key": settings.EXECUTOR_INTERNAL_API_KEY}


@pytest.mark.asyncio
async def test_internal_api_rejects_unconfigured_internal_api_key():
    app = create_app()
    settings = get_settings()
    previous_key = settings.EXECUTOR_INTERNAL_API_KEY
    settings.EXECUTOR_INTERNAL_API_KEY = ""
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.get(
                "/internal/execution/tasks/uk_task_real_001",
                headers={"X-API-Key": "anything"},
            )
    finally:
        settings.EXECUTOR_INTERNAL_API_KEY = previous_key

    assert response.status_code == 503
    assert response.json() == {"detail": "executor_internal_api_key_unconfigured"}


@pytest.mark.asyncio
async def test_sync_account_returns_persisted_executor_account_response():
    app = create_app()
    mock_service = type("MockAccountService", (), {})()
    mock_service.sync_account = AsyncMock(
        return_value={
            "request_id": "kelly-account-sync-42-77-v3",
            "execution_account_id": "uk_acc_real_001",
            "account_sync_status": "synced",
            "credentials_version": "clob-v3",
            "idempotent_replay": False,
        }
    )

    async def override_account_service():
        yield mock_service

    app.dependency_overrides[get_account_service] = override_account_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/accounts/sync",
            headers=_headers(),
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
                    "derived_at": "2026-04-22T10:00:00Z",
                    "last_verified_at": "2026-04-22T10:05:00Z",
                    "credentials_version": "clob-v3",
                },
            },
        )

    assert response.status_code == 200
    assert response.json()["account_sync_status"] == "synced"
    assert response.json()["execution_account_id"] == "uk_acc_real_001"


@pytest.mark.asyncio
async def test_sync_task_returns_persisted_executor_task_response():
    app = create_app()
    mock_service = type("MockTaskService", (), {})()
    mock_service.sync_task = AsyncMock(
        return_value={
            "request_id": "kelly-task-sync-42-301-v2",
            "execution_task_id": "uk_task_real_001",
            "execution_status": "synced",
            "idempotent_replay": False,
        }
    )

    async def override_task_service():
        yield mock_service

    app.dependency_overrides[get_task_service] = override_task_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/sync",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-task-sync-42-301-v2",
                "user_id": 42,
                "kelly_task_id": 301,
                "execution_account_id": "uk_acc_001",
                "target_type": "wallet",
                "target_id": "0xsource_wallet",
                "task_status": "draft",
                "config_snapshot": {"copy_mode": "fixed_amount"},
            },
        )

    assert response.status_code == 200
    assert response.json()["execution_status"] == "synced"
    assert response.json()["execution_task_id"] == "uk_task_real_001"


@pytest.mark.asyncio
async def test_start_task_returns_service_driven_command_response():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.start_task = AsyncMock(
        return_value={
            "request_id": "cmd-start-001",
            "execution_task_id": "uk_task_real_001",
            "execution_status": "accepted",
            "accepted": True,
            "idempotent_replay": False,
        }
    )

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_001/commands/start",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-task-start-301-v1",
                "user_id": 42,
                "kelly_task_id": 301,
            },
        )

    assert response.status_code == 200
    assert response.json()["execution_task_id"] == "uk_task_real_001"
    assert response.json()["execution_status"] == "accepted"


@pytest.mark.asyncio
async def test_stop_task_returns_service_driven_command_response():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.stop_task = AsyncMock(
        return_value={
            "request_id": "cmd-stop-001",
            "execution_task_id": "uk_task_real_001",
            "execution_status": "paused",
            "accepted": True,
            "idempotent_replay": False,
        }
    )

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_001/commands/stop",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-task-stop-301-v1",
                "user_id": 42,
                "kelly_task_id": 301,
            },
        )

    assert response.status_code == 200
    assert response.json()["execution_task_id"] == "uk_task_real_001"
    assert response.json()["execution_status"] == "paused"


@pytest.mark.asyncio
async def test_decommission_task_returns_service_driven_command_response():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.decommission_task = AsyncMock(
        return_value={
            "request_id": "cmd-decommission-001",
            "execution_task_id": "uk_task_real_001",
            "execution_status": "terminated",
            "accepted": True,
            "idempotent_replay": False,
        }
    )

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_001/commands/decommission",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-task-decommission-301-v1",
                "user_id": 42,
                "kelly_task_id": 301,
                "close_positions_requested": True,
            },
        )

    assert response.status_code == 200
    assert response.json()["execution_task_id"] == "uk_task_real_001"
    assert response.json()["execution_status"] == "terminated"


@pytest.mark.asyncio
async def test_submit_order_returns_service_driven_order_response():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.submit_order = AsyncMock(
        return_value={
            "request_id": "cmd-order-001",
            "execution_task_id": "uk_task_real_001",
            "accepted": True,
            "execution_status": "accepted",
            "idempotent_replay": False,
        }
    )

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_001/orders",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-order-301-btc-up-001",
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
    assert response.json()["execution_task_id"] == "uk_task_real_001"
    assert response.json()["execution_status"] == "accepted"


@pytest.mark.asyncio
async def test_start_task_returns_404_when_command_service_reports_missing_task():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.start_task = AsyncMock(side_effect=ExecutorTaskNotFoundError("execution_task_not_found"))

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_missing/commands/start",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-task-start-missing",
                "user_id": 42,
                "kelly_task_id": 301,
            },
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_submit_order_returns_409_when_command_service_reports_conflict():
    app = create_app()
    mock_service = type("MockCommandService", (), {})()
    mock_service.submit_order = AsyncMock(side_effect=ExecutorTaskConflictError("execution_task_conflict"))

    async def override_command_service():
        yield mock_service

    app.dependency_overrides[get_command_service] = override_command_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/internal/execution/tasks/uk_task_001/orders",
            headers=_headers(),
            json={
                "idempotency_key": "kelly-order-conflict",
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

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_get_task_returns_service_driven_summary_response():
    app = create_app()
    mock_service = type("MockEventService", (), {})()
    mock_service.get_task_summary = AsyncMock(
        return_value={
            "request_id": "evt-summary-001",
            "execution_task_id": "uk_task_real_001",
            "execution_account_id": "uk_acc_real_001",
            "execution_status": "active",
            "last_event_id": "evt_001",
            "last_event_type": "copy_trade.submitted",
            "last_event_at": "2026-04-22T10:30:00+00:00",
            "last_error_code": None,
            "last_error_message": None,
        }
    )

    async def override_event_service():
        yield mock_service

    app.dependency_overrides[get_event_service] = override_event_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/internal/execution/tasks/uk_task_001",
            headers=_headers(),
        )

    assert response.status_code == 200
    assert response.json()["execution_account_id"] == "uk_acc_real_001"
    assert response.json()["last_event_id"] == "evt_001"


@pytest.mark.asyncio
async def test_get_task_returns_404_when_service_reports_missing_task():
    app = create_app()
    mock_service = type("MockEventService", (), {})()
    mock_service.get_task_summary = AsyncMock(
        return_value={
            "request_id": "evt-summary-missing",
            "execution_task_id": "uk_task_missing",
            "execution_account_id": "",
            "execution_status": "missing",
            "last_event_id": None,
            "last_event_type": None,
            "last_event_at": None,
            "last_error_code": None,
            "last_error_message": None,
        }
    )

    async def override_event_service():
        yield mock_service

    app.dependency_overrides[get_event_service] = override_event_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/internal/execution/tasks/uk_task_missing",
            headers=_headers(),
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_task_events_returns_service_driven_event_stream():
    app = create_app()
    mock_service = type("MockEventService", (), {})()
    mock_service.get_task_summary = AsyncMock(
        return_value={
            "request_id": "evt-summary-001",
            "execution_task_id": "uk_task_real_001",
            "execution_account_id": "uk_acc_real_001",
            "execution_status": "active",
            "last_event_id": "evt_001",
            "last_event_type": "copy_trade.submitted",
            "last_event_at": "2026-04-22T10:30:00+00:00",
            "last_error_code": None,
            "last_error_message": None,
        }
    )
    mock_service.get_task_events = AsyncMock(
        return_value={
            "request_id": "evt-list-001",
            "execution_task_id": "uk_task_real_001",
            "items": [
                {
                    "event_id": "uk_evt_10001",
                    "idempotency_key": "uk:copy_trade.executed:fill_001",
                    "occurred_at": "2026-04-22T10:31:00+00:00",
                    "event_type": "copy_trade.executed",
                    "event_status": "completed",
                    "payload": {"token_id": "123456", "side": "BUY", "price": 0.42, "size": 5},
                    "error": None,
                }
            ],
            "next_cursor": None,
        }
    )

    async def override_event_service():
        yield mock_service

    app.dependency_overrides[get_event_service] = override_event_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/internal/execution/tasks/uk_task_001/events",
            headers=_headers(),
        )

    assert response.status_code == 200
    assert response.json()["execution_task_id"] == "uk_task_real_001"
    assert response.json()["items"][0]["event_id"] == "uk_evt_10001"


@pytest.mark.asyncio
async def test_get_task_events_returns_404_when_service_reports_missing_task():
    app = create_app()
    mock_service = type("MockEventService", (), {})()
    mock_service.get_task_summary = AsyncMock(
        return_value={
            "request_id": "evt-summary-missing",
            "execution_task_id": "uk_task_missing",
            "execution_account_id": "",
            "execution_status": "missing",
            "last_event_id": None,
            "last_event_type": None,
            "last_event_at": None,
            "last_error_code": None,
            "last_error_message": None,
        }
    )
    mock_service.get_task_events = AsyncMock(
        return_value={
            "request_id": "evt-list-missing",
            "execution_task_id": "uk_task_missing",
            "items": [],
            "next_cursor": None,
        }
    )

    async def override_event_service():
        yield mock_service

    app.dependency_overrides[get_event_service] = override_event_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/internal/execution/tasks/uk_task_missing/events",
            headers=_headers(),
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_internal_api_rejects_invalid_api_key():
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/internal/execution/tasks/uk_task_invalid",
            headers={"X-API-Key": "wrong-key"},
        )

    assert response.status_code == 401
