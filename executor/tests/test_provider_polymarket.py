"""Tests for executor Polymarket provider implementation."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.provider.order_executor import ExecutorPolymarketOrderExecutor


def _account_snapshot():
    return {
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


def test_executor_provider_modules_do_not_import_kelly_custody():
    provider_source = Path("executor/provider/polymarket.py").read_text(encoding="utf-8")
    order_executor_source = Path("executor/provider/order_executor.py").read_text(encoding="utf-8")

    assert "app.kelly.services.wallet.custody" not in provider_source
    assert "app.kelly.services.wallet.custody" not in order_executor_source


@pytest.mark.asyncio
async def test_submit_order_uses_polymarket_custody_service_with_account_snapshot():
    local_execute_order = AsyncMock(
        return_value={"orderID": "ord_001", "transaction_hash": "0xabc"}
    )
    provider = ExecutorPolymarketProvider(order_executor=local_execute_order)

    result = await provider.submit_order(
        "uk_task_001",
        {
            "order": {
                "token_id": "123456",
                "side": "SELL",
                "price": 0.41,
                "size": 12.5,
            }
        },
        account_snapshot=_account_snapshot(),
    )

    assert result["order_id"] == "ord_001"
    assert result["tx_hash"] == "0xabc"
    local_execute_order.assert_awaited_once()

    account_arg = local_execute_order.await_args.args[0]
    assert account_arg.privy_wallet_id == "privy-wallet-42"
    assert account_arg.privy_wallet_address == "0xabc123"
    assert account_arg.execution_auth_status == "authorized"
    assert account_arg.clob_api_key == "enc-key"


@pytest.mark.asyncio
async def test_submit_order_supports_local_order_executor_without_kelly_custody_dependency():
    order_executor = AsyncMock(
        return_value={"orderID": "ord_002", "transaction_hash": "0xdef"}
    )
    provider = ExecutorPolymarketProvider(order_executor=order_executor)

    result = await provider.submit_order(
        "uk_task_001",
        {
            "order": {
                "token_id": "123456",
                "side": "BUY",
                "price": 0.55,
                "size": 4.0,
            }
        },
        account_snapshot=_account_snapshot(),
    )

    assert result["order_id"] == "ord_002"
    assert result["tx_hash"] == "0xdef"
    order_executor.assert_awaited_once()


@pytest.mark.asyncio
async def test_submit_order_prefers_executor_local_order_executor_over_kelly_custody():
    local_order_executor = AsyncMock(
        return_value={"orderID": "ord_003", "transaction_hash": "0xghi"}
    )
    provider = ExecutorPolymarketProvider(
        order_executor=local_order_executor,
    )

    result = await provider.submit_order(
        "uk_task_001",
        {
            "order": {
                "token_id": "123456",
                "side": "BUY",
                "price": 0.55,
                "size": 4.0,
            }
        },
        account_snapshot=_account_snapshot(),
    )

    assert result["order_id"] == "ord_003"
    local_order_executor.assert_awaited_once()


@pytest.mark.asyncio
async def test_submit_order_rejects_missing_account_snapshot():
    provider = ExecutorPolymarketProvider(order_executor=AsyncMock())

    with pytest.raises(ValueError, match="account snapshot"):
        await provider.submit_order(
            "uk_task_001",
            {"order": {"token_id": "123456", "side": "SELL", "price": 0.41, "size": 12.5}},
            account_snapshot=None,
        )


@pytest.mark.asyncio
async def test_get_order_uses_executor_order_inspection_path():
    order_executor = AsyncMock()
    provider = ExecutorPolymarketProvider(order_executor=order_executor)
    provider.order_executor.__self__ = type(
        "OrderExecutorStub",
        (),
        {"get_order": AsyncMock(return_value={"id": "ord_001", "status": "MATCHED"})},
    )()

    payload = await provider.get_order(
        "uk_task_001",
        order_id="ord_001",
        account_snapshot=_account_snapshot(),
    )

    assert payload["status"] == "MATCHED"


@pytest.mark.asyncio
async def test_local_order_executor_normalizes_non_dict_result_to_mapping():
    async def _execute_order(*args, **kwargs):
        del args, kwargs
        return "raw-provider-result"

    executor = ExecutorPolymarketOrderExecutor(execute_order=_execute_order)

    result = await executor.execute(
        type("Account", (), {"privy_wallet_id": "wallet-1"})(),
        token_id="123456",
        price=0.41,
        size=12.5,
        side="SELL",
    )

    assert result == {"result": "raw-provider-result"}


@pytest.mark.asyncio
async def test_local_order_executor_maps_execution_errors_to_provider_runtime_error():
    async def _execute_order(*args, **kwargs):
        del args, kwargs
        raise ValueError("provider rejected order")

    executor = ExecutorPolymarketOrderExecutor(execute_order=_execute_order)

    with pytest.raises(RuntimeError, match="provider rejected order"):
        await executor.execute(
            type("Account", (), {"privy_wallet_id": "wallet-1"})(),
            token_id="123456",
            price=0.41,
            size=12.5,
            side="SELL",
        )
