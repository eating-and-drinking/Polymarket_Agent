"""HyperliquidFundingActionService 单元测试"""

import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, ".")

from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService


def _make_wallet(**overrides) -> MagicMock:
    wallet = MagicMock()
    wallet.wallet_address = overrides.get("wallet_address", "0x6c6dc53d4ef537ec4d84c578765018cce03457cf")
    wallet.privy_wallet_id = overrides.get("privy_wallet_id", "privy-wallet-id")
    return wallet


@pytest.mark.asyncio
async def test_set_referrer_waits_for_account_ready_after_account_not_ready(monkeypatch):
    api_client = AsyncMock()
    api_client.get_clearinghouse_state.return_value = {"assetPositions": []}
    api_client.post_exchange_action.side_effect = [
        Exception("Hyperliquid Exchange Business Error: User or API Wallet 0xabc does not exist."),
        {"status": "ok"},
    ]

    privy_wallet_service = AsyncMock()
    privy_wallet_service.sign_typed_data.return_value = f"0x{'11' * 65}"

    service = HyperliquidFundingActionService(
        privy_wallet_service=privy_wallet_service,
        api_client=api_client,
    )
    monkeypatch.setattr(service, "_split_signature", lambda _: {"r": "0x1", "s": "0x2", "v": 27})
    nonce_values = iter([1775966401377, 1775966404388])
    monkeypatch.setattr(service, "_get_timestamp_ms", lambda: next(nonce_values))
    sleep_mock = AsyncMock()
    monkeypatch.setattr("app.services.hyperliquid.funding.action_service.asyncio.sleep", sleep_mock)

    wallet = _make_wallet()
    receipt = await service.set_referrer(wallet=wallet, referral_code="ABC123")

    assert receipt.payload["exchange_response"] == {"status": "ok"}
    assert receipt.payload["nonce"] == 1775966404388
    assert api_client.get_clearinghouse_state.await_count == 1
    assert api_client.post_exchange_action.await_count == 2
    sleep_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_referrer_retries_with_new_nonce_after_account_not_ready(monkeypatch):
    api_client = AsyncMock()
    api_client.get_clearinghouse_state.return_value = {"assetPositions": []}
    api_client.post_exchange_action.side_effect = [
        Exception(
            "Hyperliquid Exchange Business Error: "
            "User or API Wallet 0x6c6dc53d4ef537ec4d84c578765018cce03457cf does not exist."
        ),
        {"status": "ok"},
    ]

    privy_wallet_service = AsyncMock()
    privy_wallet_service.sign_typed_data.return_value = f"0x{'11' * 65}"

    service = HyperliquidFundingActionService(
        privy_wallet_service=privy_wallet_service,
        api_client=api_client,
    )
    nonce_values = iter([1775966401377, 1775966404388])
    monkeypatch.setattr(service, "_get_timestamp_ms", lambda: next(nonce_values))
    monkeypatch.setattr(service, "_split_signature", lambda _: {"r": "0x1", "s": "0x2", "v": 27})
    sleep_mock = AsyncMock()
    monkeypatch.setattr("app.services.hyperliquid.funding.action_service.asyncio.sleep", sleep_mock)

    wallet = _make_wallet()
    receipt = await service.set_referrer(wallet=wallet, referral_code="ABC123")

    assert receipt.payload["nonce"] == 1775966404388
    assert privy_wallet_service.sign_typed_data.await_count == 2
    assert api_client.post_exchange_action.await_count == 2
    assert api_client.get_clearinghouse_state.await_count == 1
    first_call = api_client.post_exchange_action.await_args_list[0].kwargs
    second_call = api_client.post_exchange_action.await_args_list[1].kwargs
    assert first_call["nonce"] == 1775966401377
    assert second_call["nonce"] == 1775966404388
    sleep_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_referrer_treats_referrer_already_set_as_success(monkeypatch):
    api_client = AsyncMock()
    api_client.post_exchange_action.side_effect = Exception(
        "Hyperliquid Exchange Business Error: Referrer already set"
    )

    privy_wallet_service = AsyncMock()
    privy_wallet_service.sign_typed_data.return_value = f"0x{'11' * 65}"

    service = HyperliquidFundingActionService(
        privy_wallet_service=privy_wallet_service,
        api_client=api_client,
    )
    monkeypatch.setattr(service, "_get_timestamp_ms", lambda: 1775966401377)
    monkeypatch.setattr(service, "_split_signature", lambda _: {"r": "0x1", "s": "0x2", "v": 27})

    wallet = _make_wallet()
    receipt = await service.set_referrer(wallet=wallet, referral_code="FOLIUS")

    assert receipt.payload["nonce"] == 1775966401377
    assert receipt.payload["exchange_response"] == {
        "status": "ok",
        "response": "Referrer already set",
    }
    api_client.post_exchange_action.assert_awaited_once()
    api_client.get_clearinghouse_state.assert_not_awaited()
