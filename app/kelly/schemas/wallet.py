"""Schemas for Kelly wallet and onboarding read-only APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFrontendStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)


class KellyWalletResponse(BaseModel):
    """Read-only projection of the user's Kelly wallet binding."""

    model_config = ConfigDict(extra="ignore")

    frontend_status: KellyFrontendStatus
    wallet_status: KellyWalletStatus
    wallet_address: str | None = None
    chain_id: int | None = None
    wallet_provider: str | None = None
    wallet_kind: str | None = None
    privy_wallet_id: str | None = None


class KellyWalletListItemResponse(KellyWalletResponse):
    """List item projection for one Kelly wallet binding."""

    binding_id: int
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None
    enabled_status: KellyPolymarketEnableStatus | None = None
    funding_status: KellyFundingStatus | None = None
    trade_ready_status: KellyTradeReadyStatus | None = None
    execution_auth_status: KellyExecutionAuthStatus | None = None
    available_balance: float | None = None
    total_value: float | None = None


class KellyWalletListResponse(BaseModel):
    """Response payload for the current user's Kelly wallet list."""

    items: list[KellyWalletListItemResponse]


class KellyGeneralSettingsResponse(BaseModel):
    """General settings shown in the Kelly settings page."""

    language: str
    theme: str
    slippage_tolerance: str
    amount_per_transaction: float
    minimum_limit_usdc: float
    slippage_value: float
    daily_trade_limit_usdc: float
    max_drawdown_percent: float
    global_kill_switch: bool


class KellyGeneralSettingsUpdateRequest(BaseModel):
    """Mutable fields for the Kelly general settings page."""

    language: str
    theme: str
    slippage_tolerance: str
    amount_per_transaction: float
    minimum_limit_usdc: float
    slippage_value: float
    daily_trade_limit_usdc: float
    max_drawdown_percent: float
    global_kill_switch: bool


class KellyTelegramBindingResponse(BaseModel):
    """Telegram binding state for the current Kelly user."""

    is_bound: bool
    telegram_chat_id: str | None = None
    telegram_user_id: str | None = None
    telegram_username: str | None = None
    binding_status: str | None = None
    bound_at: datetime | None = None


class KellyTelegramBindRequest(BaseModel):
    """Request a Telegram bind token and deep link."""

    redirect_url: str | None = None


class KellyTelegramBindStartResponse(BaseModel):
    """Deep link payload for starting Telegram binding."""

    bind_token: str
    bot_username: str
    deep_link: str
    expires_at: datetime


class KellyTelegramConfirmRequest(BaseModel):
    """Confirm Telegram binding using a previously issued bind token."""

    bind_token: str
    telegram_chat_id: str
    telegram_user_id: str | None = None
    telegram_username: str | None = None


class KellyTelegramPreferencesResponse(BaseModel):
    """Notification preferences for Kelly Telegram pushes."""

    trade_alerts: bool
    risk_alerts: bool
    market_updates: bool
    session_summaries: bool
    quiet_hours_from: str
    quiet_hours_to: str
    rate_limit: str


class KellyTelegramPreferencesUpdateRequest(BaseModel):
    """Mutable notification preferences for Kelly Telegram pushes."""

    trade_alerts: bool
    risk_alerts: bool
    market_updates: bool
    session_summaries: bool
    quiet_hours_from: str
    quiet_hours_to: str
    rate_limit: str


class KellyHistoryItemResponse(BaseModel):
    """One unified history item for the Kelly settings page."""

    id: int
    type: str
    status: str
    title: str
    description: str
    occurred_at: datetime
    market: str | None = None
    outcome: str | None = None
    wallet_binding_id: int | None = None
    transaction_hash: str | None = None
    tx_hash: str | None = None
    order_id: str | None = None
    amount: float | None = None
    price: float | None = None
    asset_symbol: str | None = None
    source: str | None = None
    metadata: dict[str, Any] | None = None


class KellyHistoryResponse(BaseModel):
    """Unified paginated history feed for Kelly settings."""

    items: list[KellyHistoryItemResponse]
    limit: int
    has_more: bool = False


class KellyHistorySummaryResponse(BaseModel):
    """Summary metrics for the Kelly transaction history section."""

    total_volume_30d: float
    items_30d: int


class KellyOnboardingResponse(BaseModel):
    """Read-only projection of the Kelly onboarding state machine."""

    model_config = ConfigDict(extra="ignore")

    frontend_status: KellyFrontendStatus
    wallet_status: KellyWalletStatus | None = None
    enabled_status: KellyPolymarketEnableStatus | None = None
    funding_status: KellyFundingStatus | None = None
    trade_ready_status: KellyTradeReadyStatus | None = None
    execution_auth_status: KellyExecutionAuthStatus | None = None
    deposit_intent_snapshot: dict[str, Any] | None = None
    deposit_intent_generated_at: datetime | None = None
    supported_assets_snapshot: list[dict[str, Any]] | None = None
    can_request_approval: bool = False
    can_activate_funds: bool = False
    can_preview_order: bool = False


class KellyAssetsResponse(KellyOnboardingResponse):
    """Assets overview used by the Kelly settings page."""

    active_wallet: KellyWalletListItemResponse | None = None
    wallets: list[KellyWalletListItemResponse] = []
    available_balance: float | None = None
    total_value: float | None = None
    unrealized_pnl: float | None = None
    active_positions_count: int | None = None
    last_synced_at: datetime | None = None
    can_withdraw: bool = False


class KellyOrderPreviewRequest(BaseModel):
    """Request payload for a local order-sign preview."""

    token_id: str
    price: float
    size: float
    side: str = "BUY"


class KellyOrderPreviewResponse(BaseModel):
    """Response payload for a local order-sign preview."""

    token_id: str
    price: float
    size: float
    side: str
    order_type: str
    order_preview: str


class KellyWithdrawRequest(BaseModel):
    """Request payload for a Kelly safe withdrawal / transfer-out."""

    destination_address: str
    amount_usdc: float


class KellyWithdrawResponse(BaseModel):
    """Response payload for a Kelly safe withdrawal / transfer-out."""

    destination_address: str
    amount_usdc: float
    transaction_id: str
    transaction_hash: str
    retry_count: int = 0
    onboarding: KellyOnboardingResponse


class KellySessionSignerSignatureResponse(BaseModel):
    """Backend-generated Privy addSessionSigners payload for Kelly wallet authorization."""

    wallet_address: str
    privy_wallet_id: str
    signer_id: str
    request_url: str
    request_body: dict[str, Any]
    authorization_signature: str
