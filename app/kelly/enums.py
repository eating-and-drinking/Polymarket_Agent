"""Kelly domain enums stored as string tokens in the database."""

from enum import Enum


class _StringEnum(str, Enum):
    """Enum base that preserves string values for DB-backed status fields."""


class KellyWalletStatus(_StringEnum):
    WALLET_MISSING = "wallet_missing"
    WALLET_CREATING = "wallet_creating"
    WALLET_READY = "wallet_ready"
    WALLET_FAILED = "wallet_failed"


class KellyPolymarketEnableStatus(_StringEnum):
    NOT_ENABLED = "not_enabled"
    ENABLING = "enabling"
    ENABLED = "enabled"
    ENABLE_FAILED = "enable_failed"


class KellyFundingStatus(_StringEnum):
    AWAITING_DEPOSIT = "awaiting_deposit"
    DEPOSIT_DETECTING = "deposit_detecting"
    DEPOSIT_CONFIRMED = "deposit_confirmed"
    FUNDING_FAILED = "funding_failed"


class KellyTradeReadyStatus(_StringEnum):
    NOT_READY = "not_ready"
    APPROVING = "approving"
    TRADE_READY = "trade_ready"
    READINESS_FAILED = "readiness_failed"


class KellyExecutionAuthStatus(_StringEnum):
    NOT_AUTHORIZED = "not_authorized"
    AUTHORIZING = "authorizing"
    AUTHORIZED = "authorized"
    EXPIRED = "expired"
    REVOKED = "revoked"
    AUTH_FAILED = "auth_failed"


class KellyFrontendStatus(_StringEnum):
    CREATING = "creating"
    AWAITING_DEPOSIT = "awaiting_deposit"
    PROCESSING = "processing"
    TRADE_READY = "trade_ready"
