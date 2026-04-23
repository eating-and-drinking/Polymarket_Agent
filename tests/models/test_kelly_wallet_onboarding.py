"""Tests for Kelly onboarding enums, models, and migration contract."""

from pathlib import Path

from sqlalchemy import Integer, String, inspect as sql_inspect

from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFrontendStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)
from app.kelly.models.wallet import (
    KellyOnboardingEvent,
    KellyPolymarketAccount,
    KellyWalletBinding,
)
from app.kelly.models.execution import KellyExecutionAccount, KellyExecutionCallbackInbox


def _index_map(model):
    return {index.name: index for index in model.__table__.indexes}


class TestKellyEnums:
    def test_frontend_status_uses_internal_english_tokens_only(self):
        assert [status.value for status in KellyFrontendStatus] == [
            "creating",
            "awaiting_deposit",
            "processing",
            "trade_ready",
        ]

    def test_onboarding_status_enums_expose_expected_tokens(self):
        assert [status.value for status in KellyWalletStatus] == [
            "wallet_missing",
            "wallet_creating",
            "wallet_ready",
            "wallet_failed",
        ]
        assert [status.value for status in KellyPolymarketEnableStatus] == [
            "not_enabled",
            "enabling",
            "enabled",
            "enable_failed",
        ]
        assert [status.value for status in KellyFundingStatus] == [
            "awaiting_deposit",
            "deposit_detecting",
            "deposit_confirmed",
            "funding_failed",
        ]
        assert [status.value for status in KellyTradeReadyStatus] == [
            "not_ready",
            "approving",
            "trade_ready",
            "readiness_failed",
        ]
        assert [status.value for status in KellyExecutionAuthStatus] == [
            "not_authorized",
            "authorizing",
            "authorized",
            "expired",
            "revoked",
            "auth_failed",
        ]


class TestKellyWalletBindingModel:
    def test_wallet_binding_columns_indexes_and_identity_invariants(self):
        mapper = sql_inspect(KellyWalletBinding)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "domain",
            "purpose",
            "wallet_provider",
            "wallet_kind",
            "privy_wallet_id",
            "wallet_address",
            "chain_id",
            "wallet_status",
            "is_active",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["wallet_status"].type, String)
        assert mapper.columns["domain"].default.arg == "kelly"
        assert mapper.columns["purpose"].default.arg == "polymarket_trading"
        assert mapper.columns["wallet_provider"].default.arg == "privy"
        assert mapper.columns["wallet_kind"].default.arg == "embedded_evm"

        indexes = _index_map(KellyWalletBinding)
        assert "uq_kelly_wallet_binding_active" in indexes
        assert indexes["uq_kelly_wallet_binding_active"].unique is True
        where_clause = str(
            indexes["uq_kelly_wallet_binding_active"].dialect_options["postgresql"]["where"]
        )
        assert "is_active" in where_clause
        assert "true" in where_clause.lower()

        constraints = {
            constraint.name: str(constraint.sqltext)
            for constraint in KellyWalletBinding.__table__.constraints
            if getattr(constraint, "sqltext", None) is not None
        }
        assert constraints["ck_kelly_wallet_bindings_domain"] == "domain = 'kelly'"
        assert constraints["ck_kelly_wallet_bindings_purpose"] == "purpose = 'polymarket_trading'"
        assert constraints["ck_kelly_wallet_bindings_wallet_provider"] == "wallet_provider = 'privy'"
        assert constraints["ck_kelly_wallet_bindings_wallet_kind"] == "wallet_kind = 'embedded_evm'"


class TestKellyPolymarketAccountModel:
    def test_polymarket_account_columns_are_string_backed(self):
        mapper = sql_inspect(KellyPolymarketAccount)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "kelly_wallet_binding_id",
            "privy_wallet_id",
            "privy_wallet_address",
            "polymarket_signer_address",
            "polymarket_funder_address",
            "signature_type",
            "enabled_status",
            "funding_status",
            "trade_ready_status",
            "execution_auth_status",
            "deposit_entry_type",
            "deposit_intent_snapshot",
            "supported_assets_snapshot",
            "deposit_intent_generated_at",
            "deposit_last_checked_at",
            "deposit_detected_at",
            "collateral_symbol",
            "collateral_ready_amount",
            "authorization_scope",
            "authorization_expire_at",
            "last_error_code",
            "last_error_message",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["signature_type"].type, Integer)
        assert isinstance(mapper.columns["enabled_status"].type, String)
        assert isinstance(mapper.columns["funding_status"].type, String)
        assert isinstance(mapper.columns["trade_ready_status"].type, String)
        assert isinstance(mapper.columns["execution_auth_status"].type, String)
        assert mapper.columns["enabled_status"].default.arg == "not_enabled"
        assert mapper.columns["funding_status"].default.arg == "awaiting_deposit"
        assert mapper.columns["trade_ready_status"].default.arg == "not_ready"
        assert mapper.columns["execution_auth_status"].default.arg == "not_authorized"


class TestKellyOnboardingEventModel:
    def test_event_model_tracks_user_wallet_and_account_context(self):
        mapper = sql_inspect(KellyOnboardingEvent)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "kelly_wallet_binding_id",
            "polymarket_account_id",
            "event_type",
            "event_status",
            "idempotency_key",
            "payload",
            "error_code",
            "error_message",
            "occurred_at",
            "created_at",
        }.issubset(column_names)


class TestKellyExecutionSplitModels:
    def test_execution_account_model_columns_and_indexes(self):
        mapper = sql_inspect(KellyExecutionAccount)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "polymarket_account_id",
            "wallet_binding_id",
            "execution_provider",
            "execution_region",
            "execution_account_id",
            "account_sync_status",
            "account_snapshot",
            "credentials_version",
            "last_synced_at",
            "last_error_code",
            "last_error_message",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["execution_provider"].type, String)
        assert mapper.columns["account_sync_status"].default.arg == "pending"

        indexes = _index_map(KellyExecutionAccount)
        assert "uq_kelly_execution_accounts_provider_account" in indexes
        assert indexes["uq_kelly_execution_accounts_provider_account"].unique is True
        assert "idx_kelly_execution_accounts_user_id" in indexes
        assert "idx_kelly_execution_accounts_execution_account_id" in indexes

    def test_execution_callback_inbox_model_columns_and_indexes(self):
        mapper = sql_inspect(KellyExecutionCallbackInbox)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "event_id",
            "idempotency_key",
            "event_type",
            "user_id",
            "kelly_task_id",
            "execution_task_id",
            "execution_account_id",
            "auth_valid",
            "processed",
            "raw_payload",
            "error_code",
            "error_message",
            "received_at",
            "processed_at",
        }.issubset(column_names)

        indexes = _index_map(KellyExecutionCallbackInbox)
        assert "uq_kelly_execution_callback_inbox_event_id" in indexes
        assert indexes["uq_kelly_execution_callback_inbox_event_id"].unique is True
        assert "uq_kelly_execution_callback_inbox_idempotency_key" in indexes
        assert indexes["uq_kelly_execution_callback_inbox_idempotency_key"].unique is True
        assert "idx_kelly_execution_callback_inbox_event_type" in indexes
        assert "idx_kelly_execution_callback_inbox_execution_task_id" in indexes


class TestKellyOnboardingMigration:
    def test_migration_uses_string_columns_and_required_indexes(self):
        migration_sql = Path("migrations/009_kelly_onboarding.sql").read_text(encoding="utf-8")

        assert "CREATE TABLE IF NOT EXISTS kelly_wallet_bindings" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS kelly_polymarket_accounts" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS kelly_onboarding_events" in migration_sql
        assert "CREATE TYPE" not in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_wallet_bindings_privy_wallet_id" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_wallet_binding_active" in migration_sql
        assert "WHERE is_active = TRUE" in migration_sql
        assert "wallet_status VARCHAR(50) NOT NULL DEFAULT 'wallet_missing'" in migration_sql
        assert "domain VARCHAR(50) NOT NULL DEFAULT 'kelly'" in migration_sql
        assert "purpose VARCHAR(100) NOT NULL DEFAULT 'polymarket_trading'" in migration_sql
        assert "wallet_provider VARCHAR(50) NOT NULL DEFAULT 'privy'" in migration_sql
        assert "wallet_kind VARCHAR(50) NOT NULL DEFAULT 'embedded_evm'" in migration_sql
        assert "CONSTRAINT ck_kelly_wallet_bindings_domain CHECK (domain = 'kelly')" in migration_sql
        assert (
            "CONSTRAINT ck_kelly_wallet_bindings_purpose CHECK (purpose = 'polymarket_trading')"
            in migration_sql
        )
        assert (
            "CONSTRAINT ck_kelly_wallet_bindings_wallet_provider CHECK (wallet_provider = 'privy')"
            in migration_sql
        )
        assert (
            "CONSTRAINT ck_kelly_wallet_bindings_wallet_kind CHECK (wallet_kind = 'embedded_evm')"
            in migration_sql
        )

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_polymarket_accounts_binding_id" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_onboarding_events_idempotency_key" in migration_sql
        assert "enabled_status VARCHAR(50) NOT NULL DEFAULT 'not_enabled'" in migration_sql
        assert "funding_status VARCHAR(50) NOT NULL DEFAULT 'awaiting_deposit'" in migration_sql
        assert "trade_ready_status VARCHAR(50) NOT NULL DEFAULT 'not_ready'" in migration_sql
        assert "execution_auth_status VARCHAR(50) NOT NULL DEFAULT 'not_authorized'" in migration_sql

        assert "CREATE INDEX IF NOT EXISTS idx_kelly_wallet_bindings_user_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_polymarket_accounts_user_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_onboarding_events_user_id" in migration_sql
