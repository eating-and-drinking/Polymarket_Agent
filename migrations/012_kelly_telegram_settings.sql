-- =====================================================
-- 012_kelly_telegram_settings.sql
-- Kelly Telegram binding and notification preferences
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_telegram_bindings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    telegram_chat_id VARCHAR(100) NOT NULL,
    telegram_user_id VARCHAR(100),
    telegram_username VARCHAR(100),
    binding_status VARCHAR(50) NOT NULL DEFAULT 'bound',
    bound_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_telegram_bindings_user_id
    ON kelly_telegram_bindings(user_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_telegram_bindings_chat_id
    ON kelly_telegram_bindings(telegram_chat_id);


CREATE TABLE IF NOT EXISTS kelly_telegram_bind_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    bind_token VARCHAR(255) NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_telegram_bind_tokens_token
    ON kelly_telegram_bind_tokens(bind_token);


CREATE TABLE IF NOT EXISTS kelly_notification_preferences (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    notify_deposit BOOLEAN NOT NULL DEFAULT TRUE,
    notify_trade_ready BOOLEAN NOT NULL DEFAULT TRUE,
    notify_order_placed BOOLEAN NOT NULL DEFAULT TRUE,
    notify_trade_matched BOOLEAN NOT NULL DEFAULT TRUE,
    notify_order_canceled BOOLEAN NOT NULL DEFAULT TRUE,
    notify_withdraw BOOLEAN NOT NULL DEFAULT TRUE,
    notify_errors BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_notification_preferences_user_id
    ON kelly_notification_preferences(user_id);
