"""Tests for Kelly UK sync services and client."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.kelly.services.execution.account_sync import (
    KellyExecutionAccountResolver,
    KellyExecutionAccountSyncService,
)
from app.kelly.services.execution.task_sync import KellyExecutionTaskSyncService
from app.kelly.services.execution.uk_client import KellyUKExecutionClient


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _binding(**overrides):
    data = {
        "id": 11,
        "user_id": 42,
        "privy_wallet_id": "privy-wallet-42",
        "wallet_address": "0xabc123",
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _account(**overrides):
    data = {
        "id": 301,
        "user_id": 42,
        "privy_wallet_address": "0xabc123",
        "polymarket_signer_address": "0xsigner",
        "polymarket_funder_address": "0xfunder",
        "signature_type": 2,
        "enabled_status": "enabled",
        "funding_status": "deposit_confirmed",
        "trade_ready_status": "trade_ready",
        "execution_auth_status": "authorized",
        "clob_api_key": "enc-key",
        "clob_api_secret": "enc-secret",
        "clob_api_passphrase": "enc-passphrase",
        "clob_api_derived_at": datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        "clob_api_last_verified_at": datetime(2026, 4, 22, 10, 5, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _task(**overrides):
    data = {
        "id": 77,
        "user_id": 42,
        "task_status": "draft",
        "execution_task_id": "uk_task_001",
        "execution_account_id": "uk_acc_001",
        "target_type": "wallet",
        "target_id": "0xabc123",
        "config_snapshot": {"copy_mode": "fixed_amount"},
        "updated_at": datetime(2026, 4, 22, 10, 10, tzinfo=UTC),
        "created_at": datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_uk_client_posts_json_with_internal_api_key():
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("X-API-Key")
        captured["request_id"] = request.headers.get("X-Kelly-Request-Id")
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200, json={"accepted": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://uk.test") as client:
        uk_client = KellyUKExecutionClient(
            base_url="http://uk.test",
            api_key="uk-internal-key",
            client=client,
        )
        payload = await uk_client.sync_task({"kelly_task_id": 77})

    assert payload == {"accepted": True}
    assert captured["url"] == "http://uk.test/internal/execution/tasks/sync"
    assert captured["api_key"] == "uk-internal-key"
    assert captured["request_id"]
    assert '"kelly_task_id":77' in str(captured["body"])


@pytest.mark.asyncio
async def test_uk_client_serializes_datetime_payloads():
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200, json={"accepted": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://uk.test") as client:
        uk_client = KellyUKExecutionClient(
            base_url="http://uk.test",
            api_key="uk-internal-key",
            client=client,
        )
        await uk_client.sync_account(
            {
                "user_id": 42,
                "clob_credentials": {
                    "derived_at": datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
                    "last_verified_at": datetime(2026, 4, 22, 10, 5, tzinfo=UTC),
                },
            }
        )

    assert "2026-04-22T10:00:00+00:00" in str(captured["body"])


@pytest.mark.asyncio
async def test_account_sync_service_builds_uk_payload_from_binding_and_account():
    uk_client = MagicMock()
    uk_client.sync_account = AsyncMock(
        return_value={
            "request_id": "req_001",
            "execution_account_id": "uk_acc_001",
            "account_sync_status": "synced",
            "credentials_version": "clob-v3",
            "idempotent_replay": False,
        }
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    service = KellyExecutionAccountSyncService(uk_client=uk_client, db=db)

    payload = await service.sync_account(
        user_id=42,
        wallet_binding=_binding(),
        polymarket_account=_account(),
    )

    assert payload["execution_account_id"] == "uk_acc_001"
    uk_client.sync_account.assert_awaited_once()
    request_payload = uk_client.sync_account.await_args.args[0]
    assert request_payload["user_id"] == 42
    assert request_payload["wallet_binding_id"] == 11
    assert request_payload["account"]["trade_ready_status"] == "trade_ready"
    assert request_payload["clob_credentials"]["api_key"] == "enc-key"
    assert request_payload["clob_credentials"]["credentials_version"]
    db.add.assert_called_once()
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_task_sync_service_sends_frozen_config_snapshot():
    uk_client = MagicMock()
    uk_client.sync_task = AsyncMock(
        return_value={
            "request_id": "req_002",
            "execution_task_id": "uk_task_001",
            "execution_status": "synced",
            "idempotent_replay": False,
        }
    )
    service = KellyExecutionTaskSyncService(uk_client=uk_client)

    result = await service.sync_task(task=_task(), execution_account_id="uk_acc_001")

    assert result["execution_task_id"] == "uk_task_001"
    uk_client.sync_task.assert_awaited_once()
    request_payload = uk_client.sync_task.await_args.args[0]
    assert request_payload["execution_account_id"] == "uk_acc_001"
    assert request_payload["target_type"] == "wallet"
    assert request_payload["config_snapshot"] == {"copy_mode": "fixed_amount"}


@pytest.mark.asyncio
async def test_execution_account_resolver_returns_latest_synced_mapping():
    synced_mapping = SimpleNamespace(
        id=3,
        user_id=42,
        execution_provider="uk_polymarket",
        execution_account_id="uk_acc_001",
        account_sync_status="synced",
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(synced_mapping))

    resolver = KellyExecutionAccountResolver(db=db)

    payload = await resolver.resolve_active_execution_account(user_id=42)

    assert payload is synced_mapping
