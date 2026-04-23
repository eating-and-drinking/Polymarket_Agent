-- =====================================================
-- 001_executor_core.sql
-- Executor core persistence tables
-- =====================================================

CREATE TABLE IF NOT EXISTS executor_accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    polymarket_account_id INTEGER NOT NULL,
    wallet_binding_id INTEGER NOT NULL,
    execution_provider VARCHAR(64) NOT NULL,
    execution_region VARCHAR(32) NOT NULL,
    execution_account_id VARCHAR(255) NOT NULL,
    account_sync_status VARCHAR(64) NOT NULL DEFAULT 'pending',
    account_snapshot JSONB,
    credentials_version VARCHAR(64),
    last_synced_at TIMESTAMP WITH TIME ZONE,
    last_error_code VARCHAR(64),
    last_error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_accounts_provider_account
    ON executor_accounts(polymarket_account_id, execution_provider);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_accounts_execution_account_id
    ON executor_accounts(execution_account_id);

CREATE INDEX IF NOT EXISTS idx_executor_accounts_user_id
    ON executor_accounts(user_id);

CREATE INDEX IF NOT EXISTS idx_executor_accounts_sync_status
    ON executor_accounts(account_sync_status);


CREATE TABLE IF NOT EXISTS executor_tasks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    kelly_task_id INTEGER NOT NULL,
    execution_account_id VARCHAR(255) NOT NULL,
    execution_task_id VARCHAR(255) NOT NULL,
    target_type VARCHAR(64) NOT NULL,
    target_id VARCHAR(255) NOT NULL,
    task_status VARCHAR(64) NOT NULL DEFAULT 'draft',
    execution_status VARCHAR(64) NOT NULL DEFAULT 'pending',
    config_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_event_id VARCHAR(255),
    last_event_type VARCHAR(100),
    last_event_at TIMESTAMP WITH TIME ZONE,
    last_error_code VARCHAR(64),
    last_error_message TEXT,
    tombstoned_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_tasks_execution_task_id
    ON executor_tasks(execution_task_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_tasks_kelly_task_account
    ON executor_tasks(kelly_task_id, execution_account_id);

CREATE INDEX IF NOT EXISTS idx_executor_tasks_user_id
    ON executor_tasks(user_id);

CREATE INDEX IF NOT EXISTS idx_executor_tasks_execution_status
    ON executor_tasks(execution_status);

CREATE INDEX IF NOT EXISTS idx_executor_tasks_execution_account_id
    ON executor_tasks(execution_account_id);


CREATE TABLE IF NOT EXISTS executor_events (
    id BIGSERIAL PRIMARY KEY,
    event_id VARCHAR(255) NOT NULL,
    idempotency_key VARCHAR(255) NOT NULL,
    user_id INTEGER NOT NULL,
    kelly_task_id INTEGER,
    execution_account_id VARCHAR(255),
    execution_task_id VARCHAR(255) NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    event_status VARCHAR(64) NOT NULL,
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    error JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_events_event_id
    ON executor_events(event_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_events_idempotency_key
    ON executor_events(idempotency_key);

CREATE INDEX IF NOT EXISTS idx_executor_events_execution_task_id
    ON executor_events(execution_task_id);

CREATE INDEX IF NOT EXISTS idx_executor_events_event_type
    ON executor_events(event_type);

CREATE INDEX IF NOT EXISTS idx_executor_events_occurred_at
    ON executor_events(occurred_at);


CREATE TABLE IF NOT EXISTS executor_callback_deliveries (
    id BIGSERIAL PRIMARY KEY,
    event_id VARCHAR(255) NOT NULL,
    callback_target VARCHAR(255) NOT NULL,
    delivery_status VARCHAR(64) NOT NULL DEFAULT 'pending',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TIMESTAMP WITH TIME ZONE,
    next_attempt_at TIMESTAMP WITH TIME ZONE,
    last_http_status INTEGER,
    last_error_code VARCHAR(64),
    last_error_message TEXT,
    request_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    response_payload JSONB,
    delivered_at TIMESTAMP WITH TIME ZONE,
    dead_lettered BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_callback_deliveries_event_target
    ON executor_callback_deliveries(event_id, callback_target);

CREATE INDEX IF NOT EXISTS idx_executor_callback_deliveries_status
    ON executor_callback_deliveries(delivery_status);

CREATE INDEX IF NOT EXISTS idx_executor_callback_deliveries_next_attempt_at
    ON executor_callback_deliveries(next_attempt_at);
