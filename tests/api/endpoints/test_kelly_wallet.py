"""Tests for Kelly read-only wallet and onboarding endpoints."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.kelly.api.router import router as kelly_router
from app.kelly.api import wallet as wallet_api
from app.kelly.errors import KellyCopyTaskTransitionError
from app.kelly.api.wallet import get_wallet_service
from app.kelly.api.strategies import get_copy_config_service
from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFrontendStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)

NORMALIZED_DEPOSIT_INTENT_SNAPSHOT = {
    "funder_address": "0xfunder42",
    "deposit_address": "0xdeposit",
    "deposit_network": "polygon",
    "deposit_chain_id": 137,
}

NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT = [
    {
        "asset_symbol": "USDC",
        "network": "polygon",
        "minimum_deposit_amount": "1",
    }
]


class TestKellyWalletAPI:
    """Covers the Task 2 read-only Kelly wallet routes."""

    def setup_method(self):
        self.app = FastAPI()
        self.app.include_router(kelly_router, prefix="/api/v1/kelly")
        self.mock_user = SimpleNamespace(id=42)
        self.mock_service = MagicMock()
        self.mock_service.get_wallet_view = AsyncMock(
            return_value={
                "frontend_status": KellyFrontendStatus.CREATING,
                "wallet_status": KellyWalletStatus.WALLET_CREATING,
                "wallet_address": None,
                "chain_id": None,
                "wallet_provider": "privy",
                "wallet_kind": "embedded_evm",
                "privy_wallet_id": None,
            }
        )
        self.mock_service.get_wallet_list_view = AsyncMock(
            return_value={
                "items": [
                    {
                        "binding_id": 11,
                        "is_active": True,
                        "created_at": "2026-04-16T00:00:00Z",
                        "updated_at": None,
                        "frontend_status": KellyFrontendStatus.AWAITING_DEPOSIT,
                        "wallet_status": KellyWalletStatus.WALLET_READY,
                        "wallet_address": "0xabc123",
                        "chain_id": 1,
                        "wallet_provider": "privy",
                        "wallet_kind": "embedded_evm",
                        "privy_wallet_id": "privy-wallet-42",
                        "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                        "funding_status": KellyFundingStatus.AWAITING_DEPOSIT,
                        "trade_ready_status": KellyTradeReadyStatus.NOT_READY,
                        "execution_auth_status": KellyExecutionAuthStatus.NOT_AUTHORIZED,
                        "available_balance": 12.5,
                        "total_value": 12.5,
                    }
                ]
            }
        )
        self.mock_service.activate_wallet_binding = AsyncMock(
            return_value={
                "active_wallet": {
                    "binding_id": 12,
                    "is_active": True,
                    "created_at": "2026-04-16T00:00:00Z",
                    "updated_at": None,
                    "frontend_status": KellyFrontendStatus.TRADE_READY,
                    "wallet_status": KellyWalletStatus.WALLET_READY,
                    "wallet_address": "0xdef456",
                    "chain_id": 1,
                    "wallet_provider": "privy",
                    "wallet_kind": "embedded_evm",
                    "privy_wallet_id": "privy-wallet-99",
                    "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                    "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                    "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                    "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                    "available_balance": 88.0,
                    "total_value": 88.0,
                },
                "wallets": [
                    {
                        "binding_id": 12,
                        "is_active": True,
                        "created_at": "2026-04-16T00:00:00Z",
                        "updated_at": None,
                        "frontend_status": KellyFrontendStatus.TRADE_READY,
                        "wallet_status": KellyWalletStatus.WALLET_READY,
                        "wallet_address": "0xdef456",
                        "chain_id": 1,
                        "wallet_provider": "privy",
                        "wallet_kind": "embedded_evm",
                        "privy_wallet_id": "privy-wallet-99",
                        "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                        "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                        "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                        "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                        "available_balance": 88.0,
                        "total_value": 88.0,
                    }
                ],
                "frontend_status": KellyFrontendStatus.TRADE_READY,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                "can_request_approval": False,
                "can_activate_funds": False,
                "can_preview_order": True,
                "available_balance": 88.0,
                "total_value": 88.0,
                "unrealized_pnl": 0.0,
                "active_positions_count": 0,
                "last_synced_at": "2026-04-16T00:05:00Z",
                "can_withdraw": True,
            }
        )
        self.mock_service.get_onboarding_view = AsyncMock(
            return_value={
                "frontend_status": KellyFrontendStatus.AWAITING_DEPOSIT,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.AWAITING_DEPOSIT,
                "trade_ready_status": KellyTradeReadyStatus.NOT_READY,
                "execution_auth_status": KellyExecutionAuthStatus.NOT_AUTHORIZED,
                "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                "can_request_approval": False,
                "can_activate_funds": False,
                "can_preview_order": False,
            }
        )
        self.mock_service.get_general_settings_view = AsyncMock(
            return_value={
                "language": "en",
                "theme": "dark",
                "slippage_tolerance": "medium",
                "amount_per_transaction": 10.0,
                "minimum_limit_usdc": 1000.0,
                "slippage_value": 0.5,
                "daily_trade_limit_usdc": 5000.0,
                "max_drawdown_percent": 10.0,
                "global_kill_switch": False,
            }
        )
        self.mock_service.update_general_settings = AsyncMock(
            return_value={
                "language": "zh",
                "theme": "light",
                "slippage_tolerance": "low",
                "amount_per_transaction": 5.0,
                "minimum_limit_usdc": 500.0,
                "slippage_value": 0.3,
                "daily_trade_limit_usdc": 3000.0,
                "max_drawdown_percent": 8.0,
                "global_kill_switch": True,
            }
        )
        self.mock_service.get_telegram_binding_view = AsyncMock(
            return_value={
                "is_bound": True,
                "telegram_chat_id": "123456",
                "telegram_user_id": "7890",
                "telegram_username": "kelly_user",
                "binding_status": "bound",
                "bound_at": "2026-04-18T00:10:00Z",
            }
        )
        self.mock_service.start_telegram_binding = AsyncMock(
            return_value={
                "bind_token": "bind-token-123",
                "bot_username": "kelly_agent_bot",
                "deep_link": "https://t.me/kelly_agent_bot?start=bind-token-123",
                "expires_at": "2026-04-18T00:20:00Z",
            }
        )
        self.mock_service.confirm_telegram_binding = AsyncMock(
            return_value={
                "is_bound": True,
                "telegram_chat_id": "123456",
                "telegram_user_id": "7890",
                "telegram_username": "kelly_user",
                "binding_status": "bound",
                "bound_at": "2026-04-18T00:10:00Z",
            }
        )
        self.mock_service.delete_telegram_binding = AsyncMock(
            return_value={
                "is_bound": False,
                "telegram_chat_id": None,
                "telegram_user_id": None,
                "telegram_username": None,
                "binding_status": None,
                "bound_at": None,
            }
        )
        self.mock_service.get_telegram_preferences_view = AsyncMock(
            return_value={
                "trade_alerts": True,
                "risk_alerts": True,
                "market_updates": False,
                "session_summaries": False,
                "quiet_hours_from": "22:00",
                "quiet_hours_to": "08:00",
                "rate_limit": "5/min",
            }
        )
        self.mock_service.update_telegram_preferences = AsyncMock(
            return_value={
                "trade_alerts": False,
                "risk_alerts": True,
                "market_updates": True,
                "session_summaries": True,
                "quiet_hours_from": "23:00",
                "quiet_hours_to": "07:00",
                "rate_limit": "10/min",
            }
        )
        self.mock_service.get_copy_config_view = AsyncMock(
            return_value={
                "copy_mode": "fixed_amount",
                "conviction_filter": "standard",
                "min_per_trade": 0.1,
                "max_per_trade": 2.5,
                "buy_cost_cap": 15.0,
                "max_price_deviation": 5.0,
                "price_range_min": 0.01,
                "price_range_max": 1.0,
                "copy_sell": True,
                "auto_tpsl": False,
                "no_auto_sell": False,
                "authorization_period_days": 30,
                "auto_renew_authorization": False,
                "remind_before_authorization_expire": True,
            }
        )
        self.mock_service.update_copy_config = AsyncMock(
            return_value={
                "copy_mode": "nav_adjusted",
                "conviction_filter": "strict",
                "min_per_trade": 0.2,
                "max_per_trade": 1.5,
                "buy_cost_cap": 10.0,
                "max_price_deviation": 3.0,
                "price_range_min": 0.05,
                "price_range_max": 0.95,
                "copy_sell": False,
                "auto_tpsl": True,
                "no_auto_sell": True,
                "authorization_period_days": 60,
                "auto_renew_authorization": True,
                "remind_before_authorization_expire": False,
            }
        )
        self.mock_service.get_copy_runtime_view = AsyncMock(
            return_value={
                "active_task_id": 77,
                "active_task_status": "running",
                "target_type": "wallet",
                "target_id": "0xabc123",
                "config_source": "user_default",
                "config_snapshot": {"copy_mode": "fixed_amount"},
                "last_event_type": "copy_task.created",
                "last_event_status": "completed",
                "last_event_payload": {"target_id": "0xabc123"},
                "updated_at": "2026-04-18T00:20:00Z",
            }
        )
        self.mock_service.get_copy_config_recommendation_view = AsyncMock(
            return_value={
                "recommended_config": {
                    "copy_mode": "fixed_amount",
                    "conviction_filter": "standard",
                    "min_per_trade": 0.1,
                    "max_per_trade": 2.5,
                    "buy_cost_cap": 15.0,
                    "max_price_deviation": 5.0,
                    "price_range_min": 0.01,
                    "price_range_max": 1.0,
                    "copy_sell": True,
                    "auto_tpsl": False,
                    "no_auto_sell": False,
                    "authorization_period_days": 30,
                    "auto_renew_authorization": False,
                    "remind_before_authorization_expire": True,
                },
                "rationale": [
                    "Recommendation starts from your saved default copy config.",
                ],
            }
        )
        self.mock_service.create_copy_task = AsyncMock(
            return_value={
                "task_id": 88,
                "task_status": "draft",
                "target_type": "wallet",
                "target_id": "0xabc123",
                "config_source": "user_default",
                "config_snapshot": {"copy_mode": "fixed_amount"},
            }
        )
        self.mock_service.get_copy_task_events_view = AsyncMock(
            return_value={
                "items": [
                    {
                        "id": 1,
                        "task_id": 77,
                        "event_type": "copy_task.created",
                        "event_status": "completed",
                        "payload": {"target_id": "0xabc123"},
                        "source_system": "uk",
                        "source_event_id": "uk_evt_10001",
                        "dedupe_key": "uk:copy_trade.executed:fill_001",
                        "occurred_at": "2026-04-22T10:31:00Z",
                        "created_at": "2026-04-18T00:20:00Z",
                    }
                ]
            }
        )
        self.mock_service.start_copy_task = AsyncMock(
            return_value={
                "task_id": 77,
                "task_status": "running",
                "last_event_type": "copy_task.started",
                "last_event_status": "running",
                "updated_at": "2026-04-18T00:25:00Z",
            }
        )
        self.mock_service.stop_copy_task = AsyncMock(
            return_value={
                "task_id": 77,
                "task_status": "stopped",
                "last_event_type": "copy_task.stopped",
                "last_event_status": "stopped",
                "updated_at": "2026-04-18T00:26:00Z",
            }
        )
        self.mock_service.submit_copy_task_order = AsyncMock(
            return_value={
                "task_id": 77,
                "accepted": True,
            }
        )
        self.mock_service.get_assets_view = AsyncMock(
            return_value={
                "active_wallet": {
                    "binding_id": 11,
                    "is_active": True,
                    "created_at": "2026-04-16T00:00:00Z",
                    "updated_at": None,
                    "frontend_status": KellyFrontendStatus.TRADE_READY,
                    "wallet_status": KellyWalletStatus.WALLET_READY,
                    "wallet_address": "0xabc123",
                    "chain_id": 1,
                    "wallet_provider": "privy",
                    "wallet_kind": "embedded_evm",
                    "privy_wallet_id": "privy-wallet-42",
                    "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                    "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                    "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                    "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                    "available_balance": 125.5,
                    "total_value": 150.0,
                },
                "wallets": [
                    {
                        "binding_id": 11,
                        "is_active": True,
                        "created_at": "2026-04-16T00:00:00Z",
                        "updated_at": None,
                        "frontend_status": KellyFrontendStatus.TRADE_READY,
                        "wallet_status": KellyWalletStatus.WALLET_READY,
                        "wallet_address": "0xabc123",
                        "chain_id": 1,
                        "wallet_provider": "privy",
                        "wallet_kind": "embedded_evm",
                        "privy_wallet_id": "privy-wallet-42",
                        "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                        "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                        "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                        "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                        "available_balance": 125.5,
                        "total_value": 150.0,
                    }
                ],
                "frontend_status": KellyFrontendStatus.TRADE_READY,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                "can_request_approval": False,
                "can_activate_funds": False,
                "can_preview_order": True,
                "available_balance": 125.5,
                "total_value": 150.0,
                "unrealized_pnl": 24.5,
                "active_positions_count": 2,
                "last_synced_at": "2026-04-16T00:05:00Z",
                "can_withdraw": True,
            }
        )
        self.mock_service.get_history_view = AsyncMock(
            return_value={
                "items": [
                    {
                        "id": 1,
                        "type": "TRANSFER",
                        "status": "Success",
                        "title": "Withdraw completed",
                        "description": "Withdraw completed to 0xdest42",
                        "occurred_at": "2026-04-16T00:10:00Z",
                        "market": None,
                        "outcome": None,
                        "wallet_binding_id": 11,
                        "transaction_hash": "0xhash123",
                        "tx_hash": "0xhash123",
                        "order_id": None,
                        "amount": 0.1,
                        "price": None,
                        "asset_symbol": "USDC",
                        "source": "TRANSFER",
                        "metadata": {"destination_address": "0xdest42"},
                    }
                ],
                "limit": 50,
                "has_more": False,
            }
        )
        self.mock_service.get_history_summary_view = AsyncMock(
            return_value={
                "total_volume_30d": 1250.5,
                "items_30d": 12,
            }
        )
        self.mock_service.export_history_csv = AsyncMock(
            return_value=(
                "time,type,market,outcome,amount,price,source,status,tx_hash\n"
                "2026-04-16T00:10:00+00:00,TRANSFER,,,0.1,,TRANSFER,Success,0xhash123\n"
            )
        )
        self.mock_service.request_approval_for_user = AsyncMock(
            return_value={
                "frontend_status": KellyFrontendStatus.PROCESSING,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                "trade_ready_status": KellyTradeReadyStatus.APPROVING,
                "execution_auth_status": KellyExecutionAuthStatus.NOT_AUTHORIZED,
                "deposit_intent_snapshot": {
                    "funder_address": "0xfunder42",
                    "deposit_address": "0xdeposit",
                    "deposit_network": "polygon",
                    "deposit_chain_id": 137,
                },
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": [
                    {
                        "asset_symbol": "USDC",
                        "network": "polygon",
                        "minimum_deposit_amount": "1",
                    }
                ],
                "can_request_approval": False,
                "can_activate_funds": True,
                "can_preview_order": False,
            }
        )
        self.mock_service.request_activate_funds_for_user = AsyncMock(
            return_value={
                "frontend_status": KellyFrontendStatus.PROCESSING,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                "trade_ready_status": KellyTradeReadyStatus.APPROVING,
                "execution_auth_status": KellyExecutionAuthStatus.NOT_AUTHORIZED,
                "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                "can_request_approval": False,
                "can_activate_funds": True,
                "can_preview_order": False,
            }
        )
        self.mock_service.request_withdrawal_for_user = AsyncMock(
            return_value={
                "destination_address": "0xdest42",
                "amount_usdc": 0.1,
                "transaction_id": "tx-123",
                "transaction_hash": "0xhash123",
                "retry_count": 1,
                "onboarding": {
                    "frontend_status": KellyFrontendStatus.PROCESSING,
                    "wallet_status": KellyWalletStatus.WALLET_READY,
                    "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                    "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                    "trade_ready_status": KellyTradeReadyStatus.APPROVING,
                    "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                    "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                    "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                    "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                    "can_request_approval": False,
                    "can_activate_funds": False,
                    "can_preview_order": False,
                },
            }
        )
        self.mock_service.refresh_execution_authorization_for_user = AsyncMock(
            return_value={
                "frontend_status": KellyFrontendStatus.PROCESSING,
                "wallet_status": KellyWalletStatus.WALLET_READY,
                "enabled_status": KellyPolymarketEnableStatus.ENABLED,
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED,
                "trade_ready_status": KellyTradeReadyStatus.TRADE_READY,
                "execution_auth_status": KellyExecutionAuthStatus.AUTHORIZED,
                "deposit_intent_snapshot": dict(NORMALIZED_DEPOSIT_INTENT_SNAPSHOT),
                "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
                "supported_assets_snapshot": list(NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT),
                "can_request_approval": False,
                "can_activate_funds": False,
                "can_preview_order": True,
            }
        )
        self.mock_service.get_session_signer_request_for_user = AsyncMock(
            return_value={
                "wallet_address": "0xabc123",
                "privy_wallet_id": "privy-wallet-42",
                "signer_id": "signer-123",
                "request_url": "https://auth.privy.io/api/v1/wallets/privy-wallet-42",
                "request_body": {"additional_signers": [{"signer_id": "signer-123"}]},
                "authorization_signature": "0xsigned",
            }
        )
        self.mock_service.preview_order_signature = AsyncMock(
            return_value={
                "token_id": "123",
                "price": 0.42,
                "size": 5.0,
                "side": "BUY",
                "order_type": "SignedOrder",
                "order_preview": "{...}",
            }
        )
        self.mock_service.preview_order_signature_for_user = AsyncMock(
            return_value={
                "token_id": "123",
                "price": 0.42,
                "size": 5.0,
                "side": "BUY",
                "order_type": "SignedOrder",
                "order_preview": "{...}",
            }
        )

        async def override_current_user():
            return self.mock_user

        async def override_wallet_service():
            return self.mock_service

        self.app.dependency_overrides[get_current_hl_user] = override_current_user
        self.app.dependency_overrides[get_wallet_service] = override_wallet_service
        self.app.dependency_overrides[get_copy_config_service] = override_wallet_service

    async def _get(self, path: str) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get(path)

    @pytest.mark.asyncio
    async def test_get_wallet_returns_read_only_wallet_view(self):
        response = await self._get("/api/v1/kelly/wallet")

        assert response.status_code == 200
        assert response.json() == {
            "frontend_status": "creating",
            "wallet_status": "wallet_creating",
            "wallet_address": None,
            "chain_id": None,
            "wallet_provider": "privy",
            "wallet_kind": "embedded_evm",
            "privy_wallet_id": None,
        }
        self.mock_service.get_wallet_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_wallets_returns_wallet_list_view(self):
        response = await self._get("/api/v1/kelly/wallets")

        assert response.status_code == 200
        assert response.json() == {
            "items": [
                {
                    "binding_id": 11,
                    "is_active": True,
                    "created_at": "2026-04-16T00:00:00Z",
                    "updated_at": None,
                    "frontend_status": "awaiting_deposit",
                    "wallet_status": "wallet_ready",
                    "wallet_address": "0xabc123",
                    "chain_id": 1,
                    "wallet_provider": "privy",
                    "wallet_kind": "embedded_evm",
                    "privy_wallet_id": "privy-wallet-42",
                    "enabled_status": "enabled",
                    "funding_status": "awaiting_deposit",
                    "trade_ready_status": "not_ready",
                    "execution_auth_status": "not_authorized",
                    "available_balance": 12.5,
                    "total_value": 12.5,
                }
            ]
        }

    @pytest.mark.asyncio
    async def test_post_activate_wallet_returns_refreshed_assets_view(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/wallets/12/activate")

        assert response.status_code == 200
        assert response.json()["active_wallet"]["binding_id"] == 12
        assert response.json()["available_balance"] == 88.0
        self.mock_service.activate_wallet_binding.assert_awaited_once_with(42, 12)

    @pytest.mark.asyncio
    async def test_get_onboarding_returns_read_only_onboarding_view(self):
        response = await self._get("/api/v1/kelly/onboarding")

        assert response.status_code == 200
        assert response.json() == {
            "frontend_status": "awaiting_deposit",
            "wallet_status": "wallet_ready",
            "enabled_status": "enabled",
            "funding_status": "awaiting_deposit",
            "trade_ready_status": "not_ready",
            "execution_auth_status": "not_authorized",
            "deposit_intent_snapshot": NORMALIZED_DEPOSIT_INTENT_SNAPSHOT,
            "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
            "supported_assets_snapshot": NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT,
            "can_request_approval": False,
            "can_activate_funds": False,
            "can_preview_order": False,
        }
        self.mock_service.get_onboarding_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_settings_assets_returns_frontend_status_and_balances(self):
        response = await self._get("/api/v1/kelly/settings/assets")

        assert response.status_code == 200
        assert response.json() == {
            "active_wallet": {
                "binding_id": 11,
                "is_active": True,
                "created_at": "2026-04-16T00:00:00Z",
                "updated_at": None,
                "frontend_status": "trade_ready",
                "wallet_status": "wallet_ready",
                "wallet_address": "0xabc123",
                "chain_id": 1,
                "wallet_provider": "privy",
                "wallet_kind": "embedded_evm",
                "privy_wallet_id": "privy-wallet-42",
                "enabled_status": "enabled",
                "funding_status": "deposit_confirmed",
                "trade_ready_status": "trade_ready",
                "execution_auth_status": "authorized",
                "available_balance": 125.5,
                "total_value": 150.0,
            },
            "wallets": [
                {
                    "binding_id": 11,
                    "is_active": True,
                    "created_at": "2026-04-16T00:00:00Z",
                    "updated_at": None,
                    "frontend_status": "trade_ready",
                    "wallet_status": "wallet_ready",
                    "wallet_address": "0xabc123",
                    "chain_id": 1,
                    "wallet_provider": "privy",
                    "wallet_kind": "embedded_evm",
                    "privy_wallet_id": "privy-wallet-42",
                    "enabled_status": "enabled",
                    "funding_status": "deposit_confirmed",
                    "trade_ready_status": "trade_ready",
                    "execution_auth_status": "authorized",
                    "available_balance": 125.5,
                    "total_value": 150.0,
                }
            ],
            "frontend_status": "trade_ready",
            "wallet_status": "wallet_ready",
            "enabled_status": "enabled",
            "funding_status": "deposit_confirmed",
            "trade_ready_status": "trade_ready",
            "execution_auth_status": "authorized",
            "deposit_intent_snapshot": NORMALIZED_DEPOSIT_INTENT_SNAPSHOT,
            "deposit_intent_generated_at": "2026-04-16T00:00:00Z",
            "supported_assets_snapshot": NORMALIZED_SUPPORTED_ASSETS_SNAPSHOT,
            "can_request_approval": False,
            "can_activate_funds": False,
            "can_preview_order": True,
            "available_balance": 125.5,
            "total_value": 150.0,
            "unrealized_pnl": 24.5,
            "active_positions_count": 2,
            "last_synced_at": "2026-04-16T00:05:00Z",
            "can_withdraw": True,
        }
        self.mock_service.get_assets_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_settings_general_returns_general_settings(self):
        response = await self._get("/api/v1/kelly/settings/general")

        assert response.status_code == 200
        assert response.json() == {
            "language": "en",
            "theme": "dark",
            "slippage_tolerance": "medium",
            "amount_per_transaction": 10.0,
            "minimum_limit_usdc": 1000.0,
            "slippage_value": 0.5,
            "daily_trade_limit_usdc": 5000.0,
            "max_drawdown_percent": 10.0,
            "global_kill_switch": False,
        }
        self.mock_service.get_general_settings_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_history_returns_history_feed(self):
        response = await self._get("/api/v1/kelly/history")

        assert response.status_code == 200
        assert response.json() == {
            "items": [
                {
                    "id": 1,
                    "type": "TRANSFER",
                    "status": "Success",
                    "title": "Withdraw completed",
                    "description": "Withdraw completed to 0xdest42",
                    "occurred_at": "2026-04-16T00:10:00Z",
                    "market": None,
                    "outcome": None,
                    "wallet_binding_id": 11,
                    "transaction_hash": "0xhash123",
                    "tx_hash": "0xhash123",
                    "order_id": None,
                    "amount": 0.1,
                    "price": None,
                    "asset_symbol": "USDC",
                    "source": "TRANSFER",
                    "metadata": {"destination_address": "0xdest42"},
                }
            ],
            "limit": 50,
            "has_more": False,
        }
        self.mock_service.get_history_view.assert_awaited_once_with(
            42,
            event_type=None,
            status=None,
            wallet_binding_id=None,
            date_range="all",
            limit=50,
        )

    @pytest.mark.asyncio
    async def test_get_history_summary_returns_metrics(self):
        response = await self._get("/api/v1/kelly/history/summary")

        assert response.status_code == 200
        assert response.json() == {
            "total_volume_30d": 1250.5,
            "items_30d": 12,
        }
        self.mock_service.get_history_summary_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_history_export_returns_csv_attachment(self):
        response = await self._get("/api/v1/kelly/history/export?date_range=30d")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment; filename=kelly-transaction-history.csv" == response.headers["content-disposition"]
        assert "time,type,market,outcome,amount,price,source,status,tx_hash" in response.text
        self.mock_service.export_history_csv.assert_awaited_once_with(
            42,
            event_type=None,
            status=None,
            wallet_binding_id=None,
            date_range="30d",
        )

    @pytest.mark.asyncio
    async def test_put_settings_general_updates_settings(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "language": "zh",
            "theme": "light",
            "slippage_tolerance": "low",
            "amount_per_transaction": 5.0,
            "minimum_limit_usdc": 500.0,
            "slippage_value": 0.3,
            "daily_trade_limit_usdc": 3000.0,
            "max_drawdown_percent": 8.0,
            "global_kill_switch": True,
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.put("/api/v1/kelly/settings/general", json=payload)

        assert response.status_code == 200
        assert response.json() == payload
        self.mock_service.update_general_settings.assert_awaited_once_with(42, payload)

    @pytest.mark.asyncio
    async def test_get_telegram_binding_returns_binding_state(self):
        response = await self._get("/api/v1/kelly/telegram")

        assert response.status_code == 200
        assert response.json()["is_bound"] is True
        assert response.json()["telegram_username"] == "kelly_user"
        self.mock_service.get_telegram_binding_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_post_telegram_bind_returns_deep_link(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/telegram/bind", json={})

        assert response.status_code == 200
        assert response.json()["bind_token"] == "bind-token-123"
        self.mock_service.start_telegram_binding.assert_awaited_once_with(42, {"redirect_url": None})

    @pytest.mark.asyncio
    async def test_post_telegram_confirm_binds_user(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "bind_token": "bind-token-123",
            "telegram_chat_id": "123456",
            "telegram_user_id": "7890",
            "telegram_username": "kelly_user",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/telegram/confirm", json=payload)

        assert response.status_code == 200
        assert response.json()["is_bound"] is True
        self.mock_service.confirm_telegram_binding.assert_awaited_once_with(42, payload)

    @pytest.mark.asyncio
    async def test_delete_telegram_binding_unbinds_user(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.delete("/api/v1/kelly/telegram/bind")

        assert response.status_code == 200
        assert response.json()["is_bound"] is False
        self.mock_service.delete_telegram_binding.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_telegram_preferences_returns_preferences(self):
        response = await self._get("/api/v1/kelly/telegram/preferences")

        assert response.status_code == 200
        assert response.json()["trade_alerts"] is True
        assert response.json()["quiet_hours_from"] == "22:00"
        self.mock_service.get_telegram_preferences_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_put_telegram_preferences_updates_preferences(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "trade_alerts": False,
            "risk_alerts": True,
            "market_updates": True,
            "session_summaries": True,
            "quiet_hours_from": "23:00",
            "quiet_hours_to": "07:00",
            "rate_limit": "10/min",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.put("/api/v1/kelly/telegram/preferences", json=payload)

        assert response.status_code == 200
        assert response.json() == payload
        self.mock_service.update_telegram_preferences.assert_awaited_once_with(42, payload)

    @pytest.mark.asyncio
    async def test_get_copy_config_returns_default_copy_config(self):
        response = await self._get("/api/v1/kelly/strategies/copy-config")

        assert response.status_code == 200
        assert response.json()["copy_mode"] == "fixed_amount"
        assert response.json()["authorization_period_days"] == 30
        self.mock_service.get_copy_config_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_put_copy_config_updates_default_copy_config(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "copy_mode": "nav_adjusted",
            "conviction_filter": "strict",
            "min_per_trade": 0.2,
            "max_per_trade": 1.5,
            "buy_cost_cap": 10.0,
            "max_price_deviation": 3.0,
            "price_range_min": 0.05,
            "price_range_max": 0.95,
            "copy_sell": False,
            "auto_tpsl": True,
            "no_auto_sell": True,
            "authorization_period_days": 60,
            "auto_renew_authorization": True,
            "remind_before_authorization_expire": False,
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.put("/api/v1/kelly/strategies/copy-config", json=payload)

        assert response.status_code == 200
        assert response.json() == payload
        self.mock_service.update_copy_config.assert_awaited_once_with(42, payload)

    @pytest.mark.asyncio
    async def test_get_copy_runtime_returns_runtime_summary(self):
        response = await self._get("/api/v1/kelly/strategies/copy-config/runtime")

        assert response.status_code == 200
        assert response.json()["active_task_id"] == 77
        assert response.json()["target_id"] == "0xabc123"
        assert response.json()["last_event_type"] == "copy_task.created"
        self.mock_service.get_copy_runtime_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_copy_recommendation_returns_recommended_config(self):
        response = await self._get("/api/v1/kelly/strategies/copy-config/recommendation")

        assert response.status_code == 200
        assert response.json()["recommended_config"]["copy_mode"] == "fixed_amount"
        self.mock_service.get_copy_config_recommendation_view.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_post_copy_task_creates_snapshot_from_default_config(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "target_type": "wallet",
            "target_id": "0xabc123",
            "config_source": "user_default",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks", json=payload)

        assert response.status_code == 200
        assert response.json()["task_id"] == 88
        assert response.json()["config_snapshot"] == {"copy_mode": "fixed_amount"}
        self.mock_service.create_copy_task.assert_awaited_once_with(42, payload)

    @pytest.mark.asyncio
    async def test_get_copy_task_events_returns_audit_items(self):
        response = await self._get("/api/v1/kelly/strategies/copy-tasks/77/events")

        assert response.status_code == 200
        assert response.json()["items"][0]["event_type"] == "copy_task.created"
        assert response.json()["items"][0]["source_system"] == "uk"
        assert response.json()["items"][0]["occurred_at"] == "2026-04-22T10:31:00Z"
        self.mock_service.get_copy_task_events_view.assert_awaited_once_with(42, 77)

    @pytest.mark.asyncio
    async def test_post_copy_task_start_transitions_status(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/start")

        assert response.status_code == 200
        assert response.json()["task_status"] == "running"
        self.mock_service.start_copy_task.assert_awaited_once_with(42, 77)

    @pytest.mark.asyncio
    async def test_post_copy_task_stop_transitions_status(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/stop")

        assert response.status_code == 200
        assert response.json()["task_status"] == "stopped"
        self.mock_service.stop_copy_task.assert_awaited_once_with(42, 77)

    @pytest.mark.asyncio
    async def test_post_copy_task_order_queues_runtime_execution(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
            "market": "Trump Election 2028",
            "outcome": "YES",
            "source": "COPY_TASK(TheOG)",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 200
        assert response.json() == {"task_id": 77, "accepted": True}
        self.mock_service.submit_copy_task_order.assert_awaited_once_with(42, 77, payload)

    @pytest.mark.asyncio
    async def test_post_copy_task_order_accepts_missing_optional_source_fields(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 200
        self.mock_service.submit_copy_task_order.assert_any_await(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.62,
                "size": 10.0,
                "side": "BUY",
                "market": None,
                "outcome": None,
                "source": None,
            },
        )

    @pytest.mark.asyncio
    async def test_post_copy_task_order_returns_conflict_for_invalid_task_state(self):
        self.mock_service.submit_copy_task_order.side_effect = KellyCopyTaskTransitionError(
            "task 77 cannot accept orders while stopped"
        )
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 409
        assert response.json() == {"detail": "task 77 cannot accept orders while stopped"}

    @pytest.mark.asyncio
    async def test_post_copy_task_order_returns_not_found_for_missing_task(self):
        self.mock_service.submit_copy_task_order.side_effect = ValueError("Kelly copy task 77 not found")
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 404
        assert response.json() == {"detail": "Kelly copy task 77 not found"}

    @pytest.mark.asyncio
    async def test_post_copy_task_order_returns_bad_request_for_invalid_payload(self):
        self.mock_service.submit_copy_task_order.side_effect = ValueError(
            "Order price 0.62 is above task maximum price range 0.5"
        )
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 400
        assert response.json() == {"detail": "Order price 0.62 is above task maximum price range 0.5"}

    @pytest.mark.asyncio
    async def test_post_copy_task_order_returns_bad_request_when_runtime_is_not_running(self):
        self.mock_service.submit_copy_task_order.side_effect = ValueError("Kelly copy task 77 is not running")
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.5,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 400
        assert response.json() == {"detail": "Kelly copy task 77 is not running"}

    @pytest.mark.asyncio
    async def test_post_copy_task_order_rejects_non_positive_price_at_schema_layer(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_copy_task_order_rejects_invalid_side_at_schema_layer(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.5,
            "size": 10,
            "side": "HOLD",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_copy_task_order_rejects_non_positive_account_id_at_schema_layer(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 0,
            "token_id": "123",
            "price": 0.5,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_copy_task_order_rejects_empty_token_id_at_schema_layer(self):
        transport = httpx.ASGITransport(app=self.app)
        payload = {
            "polymarket_account_id": 12,
            "token_id": "",
            "price": 0.5,
            "size": 10,
            "side": "BUY",
        }
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/orders", json=payload)

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_copy_task_start_returns_conflict_for_invalid_transition(self):
        self.mock_service.start_copy_task.side_effect = KellyCopyTaskTransitionError(
            "task 77 cannot transition from running to running"
        )

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/start")

        assert response.status_code == 409
        assert response.json() == {"detail": "task 77 cannot transition from running to running"}

    @pytest.mark.asyncio
    async def test_post_copy_task_stop_returns_not_found_for_missing_task(self):
        self.mock_service.stop_copy_task.side_effect = ValueError("Kelly copy task 77 not found")

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/strategies/copy-tasks/77/stop")

        assert response.status_code == 404
        assert response.json() == {"detail": "Kelly copy task 77 not found"}

    @pytest.mark.asyncio
    async def test_get_wallet_returns_503_when_service_dependency_is_unavailable(self, monkeypatch):
        self.app.dependency_overrides.pop(get_wallet_service)
        monkeypatch.setattr(wallet_api, "_ImportedKellyWalletService", None)

        response = await self._get("/api/v1/kelly/wallet")

        assert response.status_code == 503
        assert response.json() == {"detail": "kelly_wallet_service_unavailable"}

    @pytest.mark.asyncio
    async def test_get_wallet_translates_not_implemented_to_503(self):
        self.mock_service.get_wallet_view.side_effect = NotImplementedError

        response = await self._get("/api/v1/kelly/wallet")

        assert response.status_code == 503
        assert response.json() == {"detail": "kelly_wallet_service_unavailable"}

    @pytest.mark.asyncio
    async def test_get_onboarding_translates_generic_error_to_502(self):
        self.mock_service.get_onboarding_view.side_effect = RuntimeError("boom")

        response = await self._get("/api/v1/kelly/onboarding")

        assert response.status_code == 502
        assert response.json() == {"detail": "kelly_onboarding_api_error"}

    @pytest.mark.asyncio
    async def test_get_settings_assets_passthroughs_http_exception(self):
        self.mock_service.get_assets_view.side_effect = HTTPException(
            status_code=418,
            detail="teapot",
        )

        response = await self._get("/api/v1/kelly/settings/assets")

        assert response.status_code == 418
        assert response.json() == {"detail": "teapot"}

    @pytest.mark.asyncio
    async def test_post_onboarding_approval_returns_updated_onboarding_projection(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/onboarding/approval")

        assert response.status_code == 200
        assert response.json()["frontend_status"] == "processing"
        assert response.json()["trade_ready_status"] == "approving"
        assert response.json()["can_activate_funds"] is True
        self.mock_service.request_approval_for_user.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_post_onboarding_approval_translates_value_error_to_400(self):
        self.mock_service.request_approval_for_user.side_effect = ValueError(
            "Approval requires deposit_confirmed funding state"
        )

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/onboarding/approval")

        assert response.status_code == 400
        assert response.json() == {"detail": "Approval requires deposit_confirmed funding state"}

    @pytest.mark.asyncio
    async def test_post_activate_funds_returns_updated_onboarding_projection(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/onboarding/activate-funds")

        assert response.status_code == 200
        assert response.json()["can_activate_funds"] is True
        self.mock_service.request_activate_funds_for_user.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_post_activate_funds_translates_value_error_to_400(self):
        self.mock_service.request_activate_funds_for_user.side_effect = ValueError(
            "Activate funds is only available when needs_activation is present"
        )

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/onboarding/activate-funds")

        assert response.status_code == 400
        assert response.json() == {"detail": "Activate funds is only available when needs_activation is present"}

    @pytest.mark.asyncio
    async def test_post_withdraw_returns_transfer_payload(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/kelly/onboarding/withdraw",
                json={"destination_address": "0xdest42", "amount_usdc": 0.1},
            )

        assert response.status_code == 200
        assert response.json()["transaction_id"] == "tx-123"
        assert response.json()["transaction_hash"] == "0xhash123"
        assert response.json()["retry_count"] == 1
        self.mock_service.request_withdrawal_for_user.assert_awaited_once_with(
            42,
            destination_address="0xdest42",
            amount_usdc=0.1,
        )

    @pytest.mark.asyncio
    async def test_post_authorization_refresh_returns_updated_onboarding_projection(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/kelly/onboarding/authorization/refresh")

        assert response.status_code == 200
        assert response.json()["execution_auth_status"] == "authorized"
        assert response.json()["can_preview_order"] is True
        self.mock_service.refresh_execution_authorization_for_user.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_get_authorization_signature_returns_backend_payload(self):
        response = await self._get("/api/v1/kelly/onboarding/authorization/signature")

        assert response.status_code == 200
        assert response.json() == {
            "wallet_address": "0xabc123",
            "privy_wallet_id": "privy-wallet-42",
            "signer_id": "signer-123",
            "request_url": "https://auth.privy.io/api/v1/wallets/privy-wallet-42",
            "request_body": {"additional_signers": [{"signer_id": "signer-123"}]},
            "authorization_signature": "0xsigned",
        }
        self.mock_service.get_session_signer_request_for_user.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_post_order_preview_returns_local_preview(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/kelly/onboarding/77/order-preview",
                json={
                    "token_id": "123",
                    "price": 0.42,
                    "size": 5.0,
                    "side": "BUY",
                },
            )

        assert response.status_code == 200
        assert response.json() == {
            "token_id": "123",
            "price": 0.42,
            "size": 5.0,
            "side": "BUY",
            "order_type": "SignedOrder",
            "order_preview": "{...}",
        }
        self.mock_service.preview_order_signature.assert_awaited_once_with(
            77,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )

    @pytest.mark.asyncio
    async def test_post_order_preview_translates_value_error_to_400(self):
        self.mock_service.preview_order_signature.side_effect = ValueError(
            "Order preview requires trade_ready status"
        )

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/kelly/onboarding/77/order-preview",
                json={
                    "token_id": "123",
                    "price": 0.42,
                    "size": 5.0,
                    "side": "BUY",
                },
            )

        assert response.status_code == 400
        assert response.json() == {"detail": "Order preview requires trade_ready status"}

    @pytest.mark.asyncio
    async def test_post_user_order_preview_returns_local_preview(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/kelly/onboarding/order-preview",
                json={
                    "token_id": "123",
                    "price": 0.42,
                    "size": 5.0,
                    "side": "BUY",
                },
            )

        assert response.status_code == 200
        assert response.json()["order_type"] == "SignedOrder"
        self.mock_service.preview_order_signature_for_user.assert_awaited_once_with(
            42,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )
