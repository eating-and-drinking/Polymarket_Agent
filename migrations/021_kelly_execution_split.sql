-- =====================================================
-- 021_kelly_execution_split.sql
-- Kelly Phase 1 execution split persistence seam
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_execution_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    polymarket_account_id INTEGER NOT NULL REFERENCES kelly_polymarket_accounts(id) ON DELETE CASCADE,
    wallet_binding_id INTEGER NOT NULL REFERENCES kelly_wallet_bindings(id) ON DELETE CASCADE,
    execution_provider VARCHAR(64) NOT NULL,
    execution_region VARCHAR(32) NOT NULL,
    execution_account_id VARCHAR(255),
    account_sync_status VARCHAR(64) NOT NULL DEFAULT 'pending',
    account_snapshot JSONB,
    credentials_version VARCHAR(64),
    last_synced_at TIMESTAMP WITH TIME ZONE,
    last_error_code VARCHAR(64),
    last_error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_accounts_provider_account
    ON kelly_execution_accounts(polymarket_account_id, execution_provider);

CREATE INDEX IF NOT EXISTS idx_kelly_execution_accounts_user_id
    ON kelly_execution_accounts(user_id);

CREATE INDEX IF NOT EXISTS idx_kelly_execution_accounts_execution_account_id
    ON kelly_execution_accounts(execution_account_id);

CREATE TABLE IF NOT EXISTS kelly_execution_callback_inbox (
    id BIGSERIAL PRIMARY KEY,
    event_id VARCHAR(255) NOT NULL,
    idempotency_key VARCHAR(255) NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    kelly_task_id INTEGER REFERENCES kelly_copy_tasks(id) ON DELETE CASCADE,
    execution_task_id VARCHAR(255),
    execution_account_id VARCHAR(255),
    auth_valid BOOLEAN NOT NULL DEFAULT FALSE,
    processed BOOLEAN NOT NULL DEFAULT FALSE,
    raw_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code VARCHAR(64),
    error_message TEXT,
    received_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_callback_inbox_event_id
    ON kelly_execution_callback_inbox(event_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_callback_inbox_idempotency_key
    ON kelly_execution_callback_inbox(idempotency_key);

CREATE INDEX IF NOT EXISTS idx_kelly_execution_callback_inbox_event_type
    ON kelly_execution_callback_inbox(event_type);

CREATE INDEX IF NOT EXISTS idx_kelly_execution_callback_inbox_execution_task_id
    ON kelly_execution_callback_inbox(execution_task_id);

ALTER TABLE kelly_copy_tasks
    ADD COLUMN IF NOT EXISTS execution_provider VARCHAR(64) NOT NULL DEFAULT 'local',
    ADD COLUMN IF NOT EXISTS execution_region VARCHAR(32),
    ADD COLUMN IF NOT EXISTS execution_account_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS execution_task_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS execution_status VARCHAR(64),
    ADD COLUMN IF NOT EXISTS execution_status_reason VARCHAR(64),
    ADD COLUMN IF NOT EXISTS execution_last_event_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS execution_last_event_type VARCHAR(100),
    ADD COLUMN IF NOT EXISTS execution_last_event_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN IF NOT EXISTS execution_last_synced_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN IF NOT EXISTS execution_last_error_code VARCHAR(64),
    ADD COLUMN IF NOT EXISTS execution_last_error_message TEXT;

CREATE INDEX IF NOT EXISTS idx_kelly_copy_tasks_execution_task_id
    ON kelly_copy_tasks(execution_task_id);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_tasks_execution_status
    ON kelly_copy_tasks(execution_status);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_tasks_execution_account_id
    ON kelly_copy_tasks(execution_account_id);

ALTER TABLE kelly_copy_task_events
    ADD COLUMN IF NOT EXISTS source_system VARCHAR(32),
    ADD COLUMN IF NOT EXISTS source_event_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(255),
    ADD COLUMN IF NOT EXISTS occurred_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS idx_kelly_copy_task_events_source_event_id
    ON kelly_copy_task_events(source_event_id);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_task_events_dedupe_key
    ON kelly_copy_task_events(dedupe_key);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_task_events_occurred_at
    ON kelly_copy_task_events(occurred_at);
