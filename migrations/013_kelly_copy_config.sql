-- =====================================================
-- 013_kelly_copy_config.sql
-- Kelly copy config defaults and task snapshots
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_copy_configs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    copy_mode VARCHAR(50) NOT NULL DEFAULT 'fixed_amount',
    conviction_filter VARCHAR(50) NOT NULL DEFAULT 'standard',
    min_per_trade NUMERIC(20, 8) NOT NULL DEFAULT 0.1,
    max_per_trade NUMERIC(20, 8) NOT NULL DEFAULT 2.5,
    buy_cost_cap NUMERIC(20, 8) NOT NULL DEFAULT 15,
    max_price_deviation NUMERIC(10, 4) NOT NULL DEFAULT 5,
    price_range_min NUMERIC(10, 4) NOT NULL DEFAULT 0.01,
    price_range_max NUMERIC(10, 4) NOT NULL DEFAULT 1,
    copy_sell BOOLEAN NOT NULL DEFAULT TRUE,
    auto_tpsl BOOLEAN NOT NULL DEFAULT FALSE,
    no_auto_sell BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_copy_configs_user_id
    ON kelly_copy_configs(user_id);


CREATE TABLE IF NOT EXISTS kelly_copy_tasks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    target_type VARCHAR(50) NOT NULL,
    target_id VARCHAR(255) NOT NULL,
    task_status VARCHAR(50) NOT NULL DEFAULT 'draft',
    config_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_source VARCHAR(50) NOT NULL DEFAULT 'user_default',
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_tasks_user_id
    ON kelly_copy_tasks(user_id);
