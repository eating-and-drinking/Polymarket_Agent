-- =====================================================
-- 009_kelly_onboarding.sql
-- Kelly onboarding wallet, Polymarket account, and event persistence
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_wallet_bindings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    domain VARCHAR(50) NOT NULL DEFAULT 'kelly',
    purpose VARCHAR(100) NOT NULL DEFAULT 'polymarket_trading',
    wallet_provider VARCHAR(50) NOT NULL DEFAULT 'privy',
    wallet_kind VARCHAR(50) NOT NULL DEFAULT 'embedded_evm',
    privy_wallet_id VARCHAR(100) NOT NULL,
    wallet_address VARCHAR(100) NOT NULL,
    chain_id INTEGER NOT NULL,
    wallet_status VARCHAR(50) NOT NULL DEFAULT 'wallet_missing',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_kelly_wallet_bindings_domain CHECK (domain = 'kelly'),
    CONSTRAINT ck_kelly_wallet_bindings_purpose CHECK (purpose = 'polymarket_trading'),
    CONSTRAINT ck_kelly_wallet_bindings_wallet_provider CHECK (wallet_provider = 'privy'),
    CONSTRAINT ck_kelly_wallet_bindings_wallet_kind CHECK (wallet_kind = 'embedded_evm')
);

CREATE INDEX IF NOT EXISTS idx_kelly_wallet_bindings_user_id
    ON kelly_wallet_bindings(user_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_wallet_bindings_privy_wallet_id
    ON kelly_wallet_bindings(privy_wallet_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_wallet_binding_active
    ON kelly_wallet_bindings(user_id, domain, purpose)
    WHERE is_active = TRUE;


CREATE TABLE IF NOT EXISTS kelly_polymarket_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    kelly_wallet_binding_id INTEGER NOT NULL REFERENCES kelly_wallet_bindings(id) ON DELETE CASCADE,
    privy_wallet_id VARCHAR(100) NOT NULL,
    privy_wallet_address VARCHAR(100) NOT NULL,
    polymarket_signer_address VARCHAR(100),
    polymarket_funder_address VARCHAR(100),
    signature_type INTEGER NOT NULL DEFAULT 2,
    enabled_status VARCHAR(50) NOT NULL DEFAULT 'not_enabled',
    funding_status VARCHAR(50) NOT NULL DEFAULT 'awaiting_deposit',
    trade_ready_status VARCHAR(50) NOT NULL DEFAULT 'not_ready',
    execution_auth_status VARCHAR(50) NOT NULL DEFAULT 'not_authorized',
    deposit_entry_type VARCHAR(50),
    deposit_intent_snapshot JSONB,
    supported_assets_snapshot JSONB,
    deposit_intent_generated_at TIMESTAMP WITH TIME ZONE,
    deposit_last_checked_at TIMESTAMP WITH TIME ZONE,
    deposit_detected_at TIMESTAMP WITH TIME ZONE,
    collateral_symbol VARCHAR(20),
    collateral_ready_amount NUMERIC(20, 8),
    authorization_scope JSONB,
    authorization_expire_at TIMESTAMP WITH TIME ZONE,
    last_error_code VARCHAR(50),
    last_error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_kelly_polymarket_accounts_user_id
    ON kelly_polymarket_accounts(user_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_polymarket_accounts_binding_id
    ON kelly_polymarket_accounts(kelly_wallet_binding_id);


CREATE TABLE IF NOT EXISTS kelly_onboarding_events (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    kelly_wallet_binding_id INTEGER NOT NULL REFERENCES kelly_wallet_bindings(id) ON DELETE CASCADE,
    polymarket_account_id INTEGER REFERENCES kelly_polymarket_accounts(id) ON DELETE CASCADE,
    event_type VARCHAR(100) NOT NULL,
    event_status VARCHAR(50) NOT NULL,
    idempotency_key VARCHAR(255) NOT NULL,
    payload JSONB,
    error_code VARCHAR(50),
    error_message TEXT,
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kelly_onboarding_events_user_id
    ON kelly_onboarding_events(user_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_onboarding_events_idempotency_key
    ON kelly_onboarding_events(idempotency_key);
