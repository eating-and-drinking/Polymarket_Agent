"""Task 4 tests for the Kelly Polymarket custody adapter and projections."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)
from app.kelly.models.notification import KellyNotification
from app.kelly.services.wallet.custody import PolymarketCustodyService
from app.kelly.services.wallet.worker import KellyOnboardingWorkerService
from app.kelly.services.wallet.wallet import KellyWalletService


def _binding(**overrides):
    data = {
        "id": 11,
        "user_id": 42,
        "domain": "kelly",
        "purpose": "polymarket_trading",
        "wallet_provider": "privy",
        "wallet_kind": "embedded_evm",
        "privy_wallet_id": "privy-wallet-42",
        "wallet_address": "0xabc123",
        "chain_id": 1,
        "wallet_status": KellyWalletStatus.WALLET_READY.value,
        "is_active": True,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _account(**overrides):
    data = {
        "id": 51,
        "user_id": 42,
        "kelly_wallet_binding_id": 11,
        "privy_wallet_id": "privy-wallet-42",
        "privy_wallet_address": "0xabc123",
        "polymarket_signer_address": "0xabc123",
        "polymarket_funder_address": "0xfunder42",
        "signature_type": 2,
        "enabled_status": KellyPolymarketEnableStatus.ENABLED.value,
        "funding_status": KellyFundingStatus.AWAITING_DEPOSIT.value,
        "trade_ready_status": KellyTradeReadyStatus.NOT_READY.value,
        "execution_auth_status": KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
        "deposit_entry_type": "bridge_intent",
        "deposit_intent_snapshot": {
            "funder_address": "0xfunder42",
            "deposit_address": "0xdeposit",
            "deposit_network": "polygon",
            "deposit_chain_id": 137,
            "deposit_addresses": None,
            "note": None,
        },
        "supported_assets_snapshot": [
            {
                "asset_symbol": "USDC",
                "network": "polygon",
                "minimum_deposit_amount": "1",
                "asset_address": None,
                "asset_name": None,
                "asset_decimals": None,
                "chain_id": None,
            }
        ],
        "deposit_intent_generated_at": datetime(2026, 4, 16, tzinfo=UTC),
        "deposit_last_checked_at": None,
        "deposit_detected_at": None,
        "collateral_symbol": None,
        "collateral_ready_amount": None,
        "authorization_scope": None,
        "authorization_expire_at": None,
        "last_error_code": None,
        "last_error_message": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


class StubPolymarketCustodyService(PolymarketCustodyService):
    def __init__(self, now: datetime):
        super().__init__(clock=lambda: now)
        self._supported_assets: list[dict[str, object]] = [
            {"symbol": "USDC", "chain": "polygon", "min_amount": "1"}
        ]
        self._deposit_intent = {
            "depositAddress": "0xdeposit",
            "chainId": 137,
        }
        self._balance_result = {
            "amount": Decimal("0"),
            "symbol": "USDC.e",
            "needs_activation": False,
            "last_error_message": None,
        }
        self._readiness_result = {
            "trade_ready": False,
            "needs_approval": False,
            "needs_activation": False,
            "last_error_message": None,
        }

    async def _ensure_funder(self, privy_wallet_id: str, wallet_address: str) -> str:
        assert privy_wallet_id == "privy-wallet-42"
        assert wallet_address == "0xabc123"
        return "0xfunder42"

    async def _generate_deposit_intent(self, funder_address: str) -> dict[str, object]:
        assert funder_address == "0xfunder42"
        return dict(self._deposit_intent)

    async def _load_supported_assets(self) -> list[dict[str, object]]:
        return list(self._supported_assets)

    async def _load_collateral_balance(self, funder_address: str) -> dict[str, object]:
        assert funder_address == "0xfunder42"
        return dict(self._balance_result)

    async def _ensure_allowance_and_readiness(self, account) -> dict[str, object]:
        assert account.polymarket_funder_address == "0xfunder42"
        return dict(self._readiness_result)


@pytest.mark.asyncio
async def test_enable_polymarket_normalizes_signature_type_and_snapshots():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 8, 0, tzinfo=UTC))

    payload = await custody.enable_polymarket(
        privy_wallet_id="privy-wallet-42",
        wallet_address="0xAbC123",
    )

    assert payload == {
        "polymarket_signer_address": "0xabc123",
        "polymarket_funder_address": "0xfunder42",
        "signature_type": 2,
        "enabled_status": "enabled",
        "funding_status": "awaiting_deposit",
        "trade_ready_status": "not_ready",
        "deposit_entry_type": "bridge_intent",
        "deposit_intent_snapshot": {
            "funder_address": "0xfunder42",
            "deposit_address": "0xdeposit",
            "deposit_network": "polygon",
            "deposit_chain_id": 137,
            "deposit_addresses": None,
            "note": None,
        },
        "supported_assets_snapshot": [
            {
                "asset_symbol": "USDC",
                "network": "polygon",
                "minimum_deposit_amount": "1",
                "asset_address": None,
                "asset_name": None,
                "asset_decimals": None,
                "chain_id": None,
            }
        ],
        "deposit_intent_generated_at": datetime(2026, 4, 16, 8, 0, tzinfo=UTC),
    }


@pytest.mark.asyncio
async def test_ensure_funder_prefers_derived_safe_over_stale_configured_funder():
    custody = PolymarketCustodyService(funder_address="0xstale")
    called = {}

    def _derive(privy_wallet_id: str, wallet_address: str) -> str | None:
        called["args"] = (privy_wallet_id, wallet_address)
        return "0xderivedsafe"

    custody._derive_expected_funder_address = _derive  # type: ignore[method-assign]

    funder = await custody._ensure_funder("privy-wallet-42", "0xAbC123")

    assert funder == "0xderivedsafe"
    assert called["args"] == ("privy-wallet-42", "0xabc123")


@pytest.mark.asyncio
async def test_ensure_funder_falls_back_to_configured_funder_when_derivation_unavailable():
    custody = PolymarketCustodyService(funder_address="0xconfigured")
    custody._derive_expected_funder_address = (  # type: ignore[method-assign]
        lambda _privy_wallet_id, _wallet_address: None
    )

    funder = await custody._ensure_funder("privy-wallet-42", "0xAbC123")

    assert funder == "0xconfigured"


@pytest.mark.asyncio
async def test_refresh_deposit_status_marks_confirmed_and_flags_activation_risk():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 9, 0, tzinfo=UTC))
    custody._load_bridge_deposit_status = AsyncMock(return_value=None)
    custody._balance_result = {
        "amount": Decimal("25.50000000"),
        "symbol": "USDC",
        "needs_activation": True,
        "last_error_message": "Deposit detected but native funds still need activate funds.",
    }

    payload = await custody.refresh_deposit_status(_account())

    assert payload["funding_status"] == KellyFundingStatus.DEPOSIT_CONFIRMED.value
    assert payload["collateral_symbol"] == "USDC"
    assert payload["collateral_ready_amount"] == Decimal("25.50000000")
    assert payload["deposit_last_checked_at"] == datetime(2026, 4, 16, 9, 0, tzinfo=UTC)
    assert payload["deposit_detected_at"] == datetime(2026, 4, 16, 9, 0, tzinfo=UTC)
    assert payload["last_error_code"] == "needs_activation"
    assert "activate funds" in payload["last_error_message"]


@pytest.mark.asyncio
async def test_refresh_trade_readiness_distinguishes_activation_risk_from_trade_ready():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 10, 0, tzinfo=UTC))
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC",
        collateral_ready_amount=Decimal("10"),
    )

    custody._readiness_result = {
        "trade_ready": False,
        "needs_approval": False,
        "needs_activation": True,
        "last_error_message": "Deposit detected but native funds still need activate funds.",
    }
    risk_payload = await custody.refresh_trade_readiness(account)

    assert risk_payload["trade_ready_status"] == KellyTradeReadyStatus.APPROVING.value
    assert risk_payload["last_error_code"] == "needs_activation"
    assert "activate funds" in risk_payload["last_error_message"]

    custody._readiness_result = {
        "trade_ready": True,
        "available_balance": Decimal("10"),
        "needs_approval": False,
        "needs_activation": False,
        "last_error_message": None,
    }
    ready_payload = await custody.refresh_trade_readiness(account)

    assert ready_payload["trade_ready_status"] == KellyTradeReadyStatus.TRADE_READY.value
    assert ready_payload["last_error_code"] is None
    assert ready_payload["last_error_message"] is None
    assert ready_payload["collateral_ready_amount"] == Decimal("10")


@pytest.mark.asyncio
async def test_refresh_trade_readiness_keeps_placeholder_state_not_ready_until_real_work_starts():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 10, 5, tzinfo=UTC))
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC",
        collateral_ready_amount=Decimal("10"),
    )

    idle_payload = await custody.refresh_trade_readiness(account)

    assert idle_payload["trade_ready_status"] == KellyTradeReadyStatus.NOT_READY.value
    assert idle_payload["last_error_code"] is None
    assert idle_payload["last_error_message"] is None


@pytest.mark.asyncio
async def test_refresh_deposit_status_does_not_regress_confirmed_deposit_when_placeholder_reads_zero():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 9, 30, tzinfo=UTC))
    custody._load_bridge_deposit_status = AsyncMock(return_value=None)
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        deposit_detected_at=datetime(2026, 4, 16, 9, 0, tzinfo=UTC),
        collateral_symbol="USDC.e",
        collateral_ready_amount=Decimal("12"),
    )

    payload = await custody.refresh_deposit_status(account)

    assert payload["funding_status"] == KellyFundingStatus.DEPOSIT_CONFIRMED.value
    assert payload["deposit_detected_at"] == datetime(2026, 4, 16, 9, 0, tzinfo=UTC)
    assert "collateral_ready_amount" not in payload
    assert "last_error_code" not in payload
    assert "last_error_message" not in payload


@pytest.mark.asyncio
async def test_refresh_deposit_status_uses_bridge_completed_status_when_available():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 9, 45, tzinfo=UTC))
    custody._load_bridge_deposit_status = AsyncMock(
        return_value={
            "transactions": [
                {
                    "status": "COMPLETED",
                    "createdTimeMs": "1776320000000",
                }
            ]
        }
    )

    payload = await custody.refresh_deposit_status(_account())

    assert payload["funding_status"] == KellyFundingStatus.DEPOSIT_CONFIRMED.value
    assert payload["deposit_last_checked_at"] == datetime(2026, 4, 16, 9, 45, tzinfo=UTC)
    assert payload["deposit_detected_at"] == datetime.fromtimestamp(1776320000000 / 1000, tz=UTC)


@pytest.mark.asyncio
async def test_refresh_deposit_status_marks_bridge_failure_when_status_reports_failed():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 9, 50, tzinfo=UTC))
    custody._load_bridge_deposit_status = AsyncMock(
        return_value={
            "transactions": [
                {
                    "status": "FAILED",
                    "createdTimeMs": "1776320000000",
                }
            ]
        }
    )

    payload = await custody.refresh_deposit_status(_account())

    assert payload["funding_status"] == KellyFundingStatus.FUNDING_FAILED.value
    assert payload["last_error_code"] == "bridge_failed"


def test_normalize_deposit_intent_snapshot_handles_live_bridge_shape():
    custody = PolymarketCustodyService()
    payload = custody._normalize_deposit_intent_snapshot(
        "0xfunder42",
        {
            "address": {
                "evm": "0xevm",
                "svm": "svm-address",
                "tron": "tron-address",
            },
            "note": "Only certain chains and tokens are supported.",
        },
    )

    assert payload == {
        "funder_address": "0xfunder42",
        "deposit_address": "0xevm",
        "deposit_network": None,
        "deposit_chain_id": None,
        "deposit_addresses": {
            "evm": "0xevm",
            "svm": "svm-address",
            "tron": "tron-address",
        },
        "note": "Only certain chains and tokens are supported.",
    }


def test_normalize_supported_assets_snapshot_handles_live_supported_assets_shape():
    custody = PolymarketCustodyService()
    payload = custody._normalize_supported_assets_snapshot(
        [
            {
                "chainId": "1",
                "chainName": "Ethereum",
                "token": {
                    "name": "USD Coin",
                    "symbol": "USDC",
                    "address": "0xa0b8",
                    "decimals": 6,
                },
                "minCheckoutUsd": 7,
            }
        ]
    )

    assert payload == [
        {
            "asset_symbol": "USDC",
            "network": "ethereum",
            "minimum_deposit_amount": "7",
            "asset_address": "0xa0b8",
            "asset_name": "USD Coin",
            "asset_decimals": 6,
            "chain_id": 1,
        }
    ]


@pytest.mark.asyncio
async def test_refresh_trade_readiness_does_not_regress_existing_trade_ready_account():
    custody = StubPolymarketCustodyService(now=datetime(2026, 4, 16, 10, 30, tzinfo=UTC))
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        collateral_symbol="USDC.e",
        collateral_ready_amount=Decimal("10"),
    )

    payload = await custody.refresh_trade_readiness(account)

    assert payload["trade_ready_status"] == KellyTradeReadyStatus.TRADE_READY.value
    assert payload["last_error_code"] is None
    assert payload["last_error_message"] is None


@pytest.mark.asyncio
async def test_load_collateral_balance_reads_polygon_collateral_when_configured(monkeypatch):
    custody = PolymarketCustodyService()

    monkeypatch.setenv("POLYGON_RPC_URL", "https://polygon-rpc.example")
    monkeypatch.setenv(
        "POLYMARKET_COLLATERAL_ADDRESS",
        "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",
    )
    monkeypatch.setattr(
        custody,
        "_read_polygon_collateral_state",
        lambda funder_address, collateral_address, spender_address: {
            "funder_address": funder_address,
            "collateral_address": collateral_address,
            "spender_address": spender_address,
            "symbol": "USDC.e",
            "decimals": 6,
            "balance_raw": 25_500_000,
            "allowance_raw": None,
        },
    )

    payload = await custody._load_collateral_balance("0xfunder42")

    assert payload == {
        "amount": Decimal("25.5"),
        "symbol": "USDC.e",
        "needs_activation": False,
        "last_error_message": None,
    }


@pytest.mark.asyncio
async def test_refresh_trade_readiness_uses_clob_allowance_snapshot_when_available(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC.e",
    )

    monkeypatch.setenv("POLYMARKET_API_KEY", "pm-key")
    monkeypatch.setenv("POLYMARKET_API_SECRET", "pm-secret")
    monkeypatch.setenv("POLYMARKET_API_PASSPHRASE", "pm-passphrase")
    monkeypatch.setattr(
        custody,
        "_load_clob_balance_allowance",
        AsyncMock(
            return_value={
                "balance": "12.25",
                "allowances": {
                    "order": "1",
                },
            }
        ),
    )

    payload = await custody.refresh_trade_readiness(account)

    assert payload["trade_ready_status"] == KellyTradeReadyStatus.TRADE_READY.value
    assert payload["collateral_ready_amount"] == Decimal("12.25")
    assert payload["last_error_code"] is None
    assert payload["last_error_message"] is None
    custody._load_clob_balance_allowance.assert_awaited_once_with(account)


@pytest.mark.asyncio
async def test_refresh_trade_readiness_reports_needs_approval_from_chain_allowance(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC.e",
    )

    monkeypatch.setenv("POLYGON_RPC_URL", "https://polygon-rpc.example")
    monkeypatch.setenv(
        "POLYMARKET_COLLATERAL_ADDRESS",
        "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",
    )
    monkeypatch.setenv("POLYMARKET_ALLOWANCE_SPENDER", "0x1111111111111111111111111111111111111111")
    monkeypatch.setattr(custody, "_load_clob_balance_allowance", AsyncMock(return_value=None))
    monkeypatch.setattr(
        custody,
        "_read_polygon_collateral_state",
        lambda funder_address, collateral_address, spender_address: {
            "symbol": "USDC.e",
            "decimals": 6,
            "balance_raw": 8_000_000,
            "allowance_raw": 0,
        },
    )

    payload = await custody.refresh_trade_readiness(account)

    assert payload["trade_ready_status"] == KellyTradeReadyStatus.APPROVING.value
    assert payload["collateral_ready_amount"] == Decimal("8")
    assert payload["last_error_code"] is None
    assert "allowance" in payload["last_error_message"]


@pytest.mark.asyncio
async def test_refresh_trade_readiness_stays_conservative_when_read_config_is_missing(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC.e",
    )

    monkeypatch.delenv("POLYMARKET_API_KEY", raising=False)
    monkeypatch.delenv("POLYMARKET_API_SECRET", raising=False)
    monkeypatch.delenv("POLYMARKET_API_PASSPHRASE", raising=False)
    monkeypatch.delenv("POLYGON_RPC_URL", raising=False)
    monkeypatch.delenv("POLYMARKET_ALLOWANCE_SPENDER", raising=False)
    monkeypatch.setattr(custody, "_load_clob_balance_allowance", AsyncMock(return_value=None))

    payload = await custody.refresh_trade_readiness(account)

    assert payload["trade_ready_status"] == KellyTradeReadyStatus.NOT_READY.value
    assert payload["last_error_code"] is None
    assert payload["last_error_message"] is None
    custody._load_clob_balance_allowance.assert_awaited_once_with(account)


@pytest.mark.asyncio
async def test_request_approval_blocks_until_deposit_is_confirmed():
    custody = PolymarketCustodyService()
    account = _account(funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value)

    with pytest.raises(ValueError, match="deposit_confirmed"):
        await custody.request_approval(account)


@pytest.mark.asyncio
async def test_request_approval_refuses_when_activation_is_required():
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        last_error_code="needs_activation",
    )

    with pytest.raises(ValueError, match="activate funds"):
        await custody.request_approval(account)


@pytest.mark.asyncio
async def test_ensure_clob_credentials_derives_and_encrypts_values():
    custody = PolymarketCustodyService(clock=lambda: datetime(2026, 4, 17, 8, 0, tzinfo=UTC))
    account = _account(
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
        polymarket_signer_address="0xabc123",
        polymarket_funder_address="0xfunder42",
    )
    custody._derive_clob_credentials = MagicMock(
        return_value={
            "api_key": "pm-key",
            "api_secret": "pm-secret",
            "api_passphrase": "pm-passphrase",
        }
    )

    payload = await custody.ensure_clob_credentials(account, force_refresh=True)

    assert payload is not None
    assert payload["clob_api_key"] != "pm-key"
    assert payload["clob_api_secret"] != "pm-secret"
    assert payload["clob_api_passphrase"] != "pm-passphrase"
    assert payload["clob_api_derived_at"] == datetime(2026, 4, 17, 8, 0, tzinfo=UTC)
    assert payload["clob_api_last_verified_at"] == datetime(2026, 4, 17, 8, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_has_clob_readiness_config_accepts_account_scoped_credentials(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        clob_api_key="pm-key",
        clob_api_secret="pm-secret",
        clob_api_passphrase="pm-passphrase",
    )
    monkeypatch.delenv("POLYMARKET_API_KEY", raising=False)
    monkeypatch.delenv("POLYMARKET_API_SECRET", raising=False)
    monkeypatch.delenv("POLYMARKET_API_PASSPHRASE", raising=False)

    assert custody._has_clob_readiness_config(account) is True


@pytest.mark.asyncio
async def test_request_approval_uses_clob_write_path_and_rechecks_allowance(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC.e",
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
        clob_api_key="pm-key",
        clob_api_secret="pm-secret",
        clob_api_passphrase="pm-passphrase",
    )

    custody._load_clob_balance_allowance = AsyncMock(
        side_effect=[
            {"balance": "12", "allowances": {"order": "0"}},
            {"balance": "12", "allowances": {"order": "1"}},
        ]
    )
    update_mock = MagicMock(return_value={"tx": "ok"})
    monkeypatch.setattr(custody, "_update_clob_balance_allowance", update_mock)

    payload = await custody.request_approval(account)

    assert payload["approval_attempted"] is True
    assert payload["already_authorized"] is False
    assert payload["trade_ready"] is True
    assert payload["needs_approval"] is False
    assert payload["available_balance"] == Decimal("12")
    update_mock.assert_called_once_with(account)


@pytest.mark.asyncio
async def test_request_approval_returns_already_authorized_without_write(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        collateral_symbol="USDC.e",
        clob_api_key="pm-key",
        clob_api_secret="pm-secret",
        clob_api_passphrase="pm-passphrase",
    )

    custody._load_clob_balance_allowance = AsyncMock(
        return_value={"balance": "5", "allowances": {"order": "1"}}
    )
    update_mock = MagicMock()
    monkeypatch.setattr(custody, "_update_clob_balance_allowance", update_mock)

    payload = await custody.request_approval(account)

    assert payload["approval_attempted"] is False
    assert payload["already_authorized"] is True
    assert payload["trade_ready"] is True
    update_mock.assert_not_called()


@pytest.mark.asyncio
async def test_preview_order_signature_requires_trade_ready_and_returns_local_preview(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.AUTHORIZED.value,
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
        clob_api_key="pm-key",
        clob_api_secret="pm-secret",
        clob_api_passphrase="pm-passphrase",
    )
    preview_builder = MagicMock(
        return_value={
            "token_id": "123",
            "price": 0.42,
            "size": 5.0,
            "side": "BUY",
            "order_type": "SignedOrder",
            "order_preview": "{...}",
        }
    )
    monkeypatch.setattr(custody, "_build_order_preview", preview_builder)

    payload = await custody.preview_order_signature(
        account,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )

    assert payload["order_type"] == "SignedOrder"
    assert payload["token_id"] == "123"
    preview_builder.assert_called_once()


@pytest.mark.asyncio
async def test_preview_order_signature_blocks_when_trade_ready_is_missing():
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.AUTHORIZED.value,
    )

    with pytest.raises(ValueError, match="trade_ready"):
        await custody.preview_order_signature(
            account,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_execute_order_requires_trade_ready_and_returns_posted_order(monkeypatch):
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.AUTHORIZED.value,
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
        clob_api_key="pm-key",
        clob_api_secret="pm-secret",
        clob_api_passphrase="pm-passphrase",
    )
    execute_mock = MagicMock(
        return_value={
            "orderID": "ord-1",
            "transaction_hash": "0xposted",
            "price": 0.42,
            "size": 5.0,
        }
    )
    monkeypatch.setattr(custody, "_create_and_post_order", execute_mock)

    payload = await custody.execute_order(
        account,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )

    assert payload["orderID"] == "ord-1"
    assert payload["transaction_hash"] == "0xposted"
    execute_mock.assert_called_once()


@pytest.mark.asyncio
async def test_execute_order_blocks_when_trade_ready_is_missing():
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.AUTHORIZED.value,
    )

    with pytest.raises(ValueError, match="trade_ready"):
        await custody.execute_order(
            account,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_execute_order_blocks_when_execution_authorization_is_missing():
    custody = PolymarketCustodyService()
    account = _account(
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
    )

    with pytest.raises(ValueError, match="authorized execution status"):
        await custody.execute_order(
            account,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_wallet_service_initializes_polymarket_account_and_projects_frontend_states():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda account: setattr(account, "id", 88))

    custody_service = MagicMock()
    custody_service.enable_polymarket = AsyncMock(
        return_value={
            "polymarket_signer_address": "0xabc123",
            "polymarket_funder_address": "0xfunder42",
            "signature_type": 2,
            "enabled_status": KellyPolymarketEnableStatus.ENABLED.value,
            "funding_status": KellyFundingStatus.AWAITING_DEPOSIT.value,
            "trade_ready_status": KellyTradeReadyStatus.NOT_READY.value,
            "deposit_entry_type": "bridge_intent",
            "deposit_intent_snapshot": {
                "funder_address": "0xfunder42",
                "deposit_address": "0xdeposit",
                "deposit_network": "polygon",
                "deposit_chain_id": 137,
                "deposit_addresses": None,
                "note": None,
            },
            "supported_assets_snapshot": [
                {
                    "asset_symbol": "USDC",
                    "network": "polygon",
                    "minimum_deposit_amount": "1",
                    "asset_address": None,
                    "asset_name": None,
                    "asset_decimals": None,
                    "chain_id": None,
                }
            ],
            "deposit_intent_generated_at": datetime(2026, 4, 16, 8, 0, tzinfo=UTC),
        }
    )

    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        custody_service=custody_service,
    )
    binding = _binding()
    service._ensure_wallet_binding = AsyncMock(return_value=binding)
    service._get_polymarket_account = AsyncMock(return_value=None)
    service._get_active_binding = AsyncMock(return_value=binding)

    account = await service.initialize_polymarket_account(42)

    assert account.id == 88
    assert account.kelly_wallet_binding_id == 11
    assert account.signature_type == 2
    assert account.deposit_intent_snapshot["deposit_address"] == "0xdeposit"
    custody_service.enable_polymarket.assert_awaited_once_with("privy-wallet-42", "0xabc123")

    service._get_polymarket_account = AsyncMock(return_value=account)
    onboarding = await service.get_onboarding_view(42)
    assets = await service.get_assets_view(42)

    assert onboarding["frontend_status"] == "awaiting_deposit"
    assert onboarding["supported_assets_snapshot"] == [
        {
            "asset_symbol": "USDC",
            "network": "polygon",
            "minimum_deposit_amount": "1",
            "asset_address": None,
            "asset_name": None,
            "asset_decimals": None,
            "chain_id": None,
        }
    ]
    assert assets["frontend_status"] == "awaiting_deposit"
    assert assets["available_balance"] is None
    assert assets["total_value"] is None
    assert assets["unrealized_pnl"] is None
    assert assets["active_positions_count"] is None
    assert assets["last_synced_at"] == datetime(2026, 4, 16, 8, 0, tzinfo=UTC)

    account.funding_status = KellyFundingStatus.DEPOSIT_CONFIRMED.value
    processing_view = service._build_onboarding_view(binding, account)
    assert processing_view["frontend_status"] == "processing"

    account.trade_ready_status = KellyTradeReadyStatus.TRADE_READY.value
    account.execution_auth_status = KellyExecutionAuthStatus.AUTHORIZED.value
    trade_ready_view = service._build_assets_view(binding, account)
    assert trade_ready_view["frontend_status"] == "trade_ready"
    assert trade_ready_view["unrealized_pnl"] is None
    assert trade_ready_view["active_positions_count"] is None


@pytest.mark.asyncio
async def test_wallet_service_refresh_readiness_advances_once_and_keeps_events_idempotent():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: None)
    )

    custody_service = MagicMock()
    custody_service.refresh_deposit_status = AsyncMock(
        return_value={
            "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED.value,
            "deposit_detected_at": datetime(2026, 4, 16, 11, 0, tzinfo=UTC),
            "deposit_last_checked_at": datetime(2026, 4, 16, 11, 0, tzinfo=UTC),
            "collateral_symbol": "USDC",
            "collateral_ready_amount": Decimal("25"),
            "last_error_code": None,
            "last_error_message": None,
        }
    )

    async def _refresh_trade_readiness(account):
        assert account.funding_status == KellyFundingStatus.DEPOSIT_CONFIRMED.value
        assert account.collateral_ready_amount == Decimal("25")
        return {
            "trade_ready_status": KellyTradeReadyStatus.TRADE_READY.value,
            "collateral_ready_amount": Decimal("25"),
            "last_error_code": None,
            "last_error_message": None,
        }

    custody_service.refresh_trade_readiness = AsyncMock(side_effect=_refresh_trade_readiness)

    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        custody_service=custody_service,
    )
    account = _account(id=77)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)

    refreshed_account = await service.refresh_readiness(77)

    assert refreshed_account is account
    assert account.funding_status == KellyFundingStatus.DEPOSIT_CONFIRMED.value
    assert account.trade_ready_status == KellyTradeReadyStatus.TRADE_READY.value
    assert account.deposit_detected_at == datetime(2026, 4, 16, 11, 0, tzinfo=UTC)
    assert account.collateral_ready_amount == Decimal("25")
    assert account.last_error_code is None
    assert account.last_error_message is None

    event_types = [
        item.event_type
        for item in (call.args[0] for call in db.add.call_args_list)
        if hasattr(item, "event_type")
    ]
    assert event_types == ["deposit.detected", "trade.ready"]

    await service.refresh_readiness(77)

    event_types_after_rerun = [
        item.event_type
        for item in (call.args[0] for call in db.add.call_args_list)
        if hasattr(item, "event_type")
    ]
    assert event_types_after_rerun == ["deposit.detected", "trade.ready"]


@pytest.mark.asyncio
async def test_wallet_service_uses_stable_deposit_detected_idempotency_key_across_fresh_refreshes():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: None)
    )

    custody_service = MagicMock()
    custody_service.refresh_deposit_status = AsyncMock(
        return_value={
            "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED.value,
            "deposit_detected_at": datetime(2026, 4, 16, 11, 30, tzinfo=UTC),
            "deposit_last_checked_at": datetime(2026, 4, 16, 11, 30, tzinfo=UTC),
            "collateral_symbol": "USDC",
            "collateral_ready_amount": Decimal("25"),
            "last_error_code": None,
            "last_error_message": None,
        }
    )
    custody_service.refresh_trade_readiness = AsyncMock(
        return_value={"trade_ready_status": KellyTradeReadyStatus.NOT_READY.value}
    )

    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        custody_service=custody_service,
    )
    service._get_polymarket_account_by_id = AsyncMock(
        side_effect=[
            _account(id=77, funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value),
            _account(id=77, funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value),
        ]
    )

    await service.refresh_readiness(77)
    await service.refresh_readiness(77)

    idempotency_keys = [
        item.idempotency_key
        for item in (call.args[0] for call in db.add.call_args_list)
        if getattr(item, "event_type", None) == "deposit.detected"
    ]
    assert idempotency_keys == [
        "kelly-onboarding:77:deposit.detected",
        "kelly-onboarding:77:deposit.detected",
    ]
    assert len(set(idempotency_keys)) == 1


@pytest.mark.asyncio
async def test_record_transition_events_skips_existing_idempotency_keys():
    db = AsyncMock()
    db.add = MagicMock()
    existing = iter([SimpleNamespace(id=1), None])
    db.execute = AsyncMock(
        side_effect=lambda *_args, **_kwargs: SimpleNamespace(
            scalar_one_or_none=lambda: next(existing)
        )
    )

    account = _account(
        id=77,
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        deposit_detected_at=datetime(2026, 4, 16, 11, 0, tzinfo=UTC),
        collateral_ready_amount=Decimal("25"),
        collateral_symbol="USDC",
    )

    await KellyWalletService._record_transition_events(
        db,
        account,
        previous_funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value,
        previous_trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
    )

    event_types = [item.event_type for item in (call.args[0] for call in db.add.call_args_list)]
    assert event_types == ["trade.ready"]


@pytest.mark.asyncio
async def test_record_transition_events_also_creates_readiness_notifications():
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: None)
    )

    account = _account(
        id=77,
        funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        deposit_detected_at=datetime(2026, 4, 16, 11, 0, tzinfo=UTC),
        collateral_ready_amount=Decimal("25"),
        collateral_symbol="USDC",
        user_id=42,
        kelly_wallet_binding_id=11,
        last_error_code=None,
        last_error_message=None,
    )

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=True,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)

    await service._record_transition_events(
        db,
        account,
        previous_funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value,
        previous_trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
    )

    notification_types = [
        item.notification_type
        for item in (call.args[0] for call in db.add.call_args_list)
        if isinstance(item, KellyNotification)
    ]
    assert "system.deposit_detected" in notification_types
    assert "system.trade_ready" in notification_types


@pytest.mark.asyncio
async def test_worker_polls_until_trade_ready_then_stops(monkeypatch):
    service = MagicMock()
    service.initialize_polymarket_account = AsyncMock(
        return_value=_account(
            id=77,
            funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
            trade_ready_status=KellyTradeReadyStatus.APPROVING.value,
        )
    )
    service.refresh_readiness = AsyncMock(
        side_effect=[
            _account(
                id=77,
                funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
                trade_ready_status=KellyTradeReadyStatus.APPROVING.value,
            ),
            _account(
                id=77,
                funding_status=KellyFundingStatus.DEPOSIT_CONFIRMED.value,
                trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
            ),
        ]
    )

    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(
        "app.kelly.services.wallet.worker.asyncio.sleep",
        _no_sleep,
    )
    monkeypatch.setattr(
        "app.kelly.services.wallet.worker.settings.KELLY_ONBOARDING_POLL_INTERVAL_SECONDS",
        0,
    )

    worker = KellyOnboardingWorkerService(wallet_service_factory=lambda: service)
    await worker.start()
    await worker._run_user(42)

    service.initialize_polymarket_account.assert_awaited_once_with(42)
    assert service.refresh_readiness.await_args_list == [((77,), {}), ((77,), {})]


@pytest.mark.asyncio
async def test_worker_cleanup_does_not_remove_newer_task_for_same_user():
    worker = KellyOnboardingWorkerService()

    old_task = AsyncMock(spec=asyncio.Task)
    new_task = AsyncMock(spec=asyncio.Task)
    worker._user_tasks[42] = new_task

    worker._cleanup_task(42, old_task)
    assert worker._user_tasks[42] is new_task

    worker._cleanup_task(42, new_task)
    assert 42 not in worker._user_tasks
