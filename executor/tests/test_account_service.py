"""Tests for executor account sync service."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.schemas.account import (
    ExecutorAccountIdentity,
    ExecutorAccountSyncRequest,
    ExecutorClobCredentials,
)
from executor.services.account_service import ExecutorAccountService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _request(**overrides):
    data = {
        "idempotency_key": "kelly-account-sync-42-77-v3",
        "user_id": 42,
        "polymarket_account_id": 77,
        "wallet_binding_id": 11,
        "execution_provider": "uk_polymarket",
        "execution_region": "uk",
        "account": ExecutorAccountIdentity(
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
        "clob_credentials": ExecutorClobCredentials(
            api_key="enc-key",
            api_secret="enc-secret",
            api_passphrase="enc-passphrase",
            derived_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
            last_verified_at=datetime(2026, 4, 22, 10, 5, tzinfo=UTC),
            credentials_version="clob-v3",
        ),
    }
    data.update(overrides)
    return ExecutorAccountSyncRequest(**data)


@pytest.mark.asyncio
async def test_sync_account_creates_new_executor_account_mapping():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    service = ExecutorAccountService(db=db)

    payload = await service.sync_account(_request())

    assert payload.account_sync_status == "synced"
    assert payload.execution_account_id.startswith("uk_acc_")
    db.add.assert_called_once()
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_account_updates_existing_executor_account_mapping():
    existing = SimpleNamespace(
        id=1,
        user_id=42,
        polymarket_account_id=77,
        wallet_binding_id=11,
        execution_provider="uk_polymarket",
        execution_region="uk",
        execution_account_id="uk_acc_existing",
        account_sync_status="pending",
        account_snapshot=None,
        credentials_version="clob-v2",
        last_synced_at=None,
        last_error_code="old_error",
        last_error_message="old message",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(existing))
    service = ExecutorAccountService(db=db)

    payload = await service.sync_account(_request())

    assert payload.execution_account_id == "uk_acc_existing"
    assert payload.credentials_version == "clob-v3"
    assert existing.account_sync_status == "synced"
    assert existing.last_error_code is None
    db.add.assert_not_called()
