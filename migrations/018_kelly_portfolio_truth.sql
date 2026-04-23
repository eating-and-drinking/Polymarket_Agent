-- =====================================================
-- 018_kelly_portfolio_truth.sql
-- Kelly portfolio truth-layer tables
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_task_positions (
    id SERIAL PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES kelly_copy_tasks(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    target_type VARCHAR(50) NOT NULL,
    target_id VARCHAR(255) NOT NULL,
    market_id VARCHAR(100),
    condition_id VARCHAR(255),
    token_id VARCHAR(255),
    market_title TEXT,
    market_slug TEXT,
    event_slug TEXT,
    category VARCHAR(100),
    outcome VARCHAR(100),
    side VARCHAR(10),
    position_size NUMERIC(28, 10) NOT NULL DEFAULT 0,
    avg_entry_price NUMERIC(20, 10),
    last_trade_price NUMERIC(20, 10),
    mark_price NUMERIC(20, 10),
    cost_basis_usdc NUMERIC(28, 10),
    position_value_usdc NUMERIC(28, 10),
    unrealized_pnl_usdc NUMERIC(28, 10),
    realized_pnl_usdc NUMERIC(28, 10),
    opened_at TIMESTAMP WITH TIME ZONE,
    last_trade_at TIMESTAMP WITH TIME ZONE,
    closed_at TIMESTAMP WITH TIME ZONE,
    position_status VARCHAR(32) NOT NULL DEFAULT 'open',
    valuation_source VARCHAR(32),
    snapshot_payload JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_task_positions_identity
    ON kelly_task_positions(task_id, condition_id, token_id, position_status);

CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_task_id
    ON kelly_task_positions(task_id);

CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_user_id
    ON kelly_task_positions(user_id);

CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_status
    ON kelly_task_positions(position_status);

CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_condition_id
    ON kelly_task_positions(condition_id);

CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_last_trade_at
    ON kelly_task_positions(last_trade_at);


CREATE TABLE IF NOT EXISTS kelly_portfolio_snapshots (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    active_tasks_count INTEGER NOT NULL DEFAULT 0,
    paused_tasks_count INTEGER NOT NULL DEFAULT 0,
    stopped_tasks_count INTEGER,
    positions_count INTEGER,
    allocated_capital_usdc NUMERIC(28, 10),
    positions_value_usdc NUMERIC(28, 10),
    available_usdc_balance NUMERIC(28, 10),
    account_value_usdc NUMERIC(28, 10),
    unrealized_pnl_usdc NUMERIC(28, 10),
    realized_pnl_usdc NUMERIC(28, 10),
    total_pnl_usdc NUMERIC(28, 10),
    roi_pct NUMERIC(20, 10),
    snapshot_source VARCHAR(32),
    snapshot_payload JSONB,
    captured_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_portfolio_snapshots_user_captured_at
    ON kelly_portfolio_snapshots(user_id, captured_at);

CREATE INDEX IF NOT EXISTS idx_kelly_portfolio_snapshots_user_id
    ON kelly_portfolio_snapshots(user_id);

CREATE INDEX IF NOT EXISTS idx_kelly_portfolio_snapshots_captured_at
    ON kelly_portfolio_snapshots(captured_at);
