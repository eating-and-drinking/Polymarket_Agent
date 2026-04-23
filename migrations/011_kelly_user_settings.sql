-- =====================================================
-- 011_kelly_user_settings.sql
-- Kelly settings page general preferences
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_user_settings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    language VARCHAR(20) NOT NULL DEFAULT 'en',
    theme VARCHAR(20) NOT NULL DEFAULT 'dark',
    slippage_tolerance VARCHAR(20) NOT NULL DEFAULT 'medium',
    amount_per_transaction NUMERIC(10, 4) NOT NULL DEFAULT 10,
    minimum_limit_usdc NUMERIC(20, 8) NOT NULL DEFAULT 1000,
    slippage_value NUMERIC(10, 4) NOT NULL DEFAULT 0.5,
    daily_trade_limit_usdc NUMERIC(20, 8) NOT NULL DEFAULT 5000,
    max_drawdown_percent NUMERIC(10, 4) NOT NULL DEFAULT 10,
    global_kill_switch BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_user_settings_user_id
    ON kelly_user_settings(user_id);
