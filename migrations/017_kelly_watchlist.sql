-- =====================================================
-- 017_kelly_watchlist.sql
-- Kelly watchlist items and alert rules
-- =====================================================

CREATE TABLE IF NOT EXISTS watchlist_items (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    proxy_wallet VARCHAR(128) NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'manual_search',
    note TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_watchlist_items_user_wallet
    ON watchlist_items(user_id, proxy_wallet);

CREATE INDEX IF NOT EXISTS idx_watchlist_items_user_id
    ON watchlist_items(user_id);

CREATE INDEX IF NOT EXISTS idx_watchlist_items_proxy_wallet
    ON watchlist_items(proxy_wallet);

CREATE INDEX IF NOT EXISTS idx_watchlist_items_created_at
    ON watchlist_items(created_at DESC);


CREATE TABLE IF NOT EXISTS watchlist_alert_rules (
    id SERIAL PRIMARY KEY,
    watchlist_item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE,
    alert_type VARCHAR(64) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    threshold_json JSONB,
    channel_json JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_watchlist_alert_rules_item_type
    ON watchlist_alert_rules(watchlist_item_id, alert_type);

CREATE INDEX IF NOT EXISTS idx_watchlist_alert_rules_watchlist_item_id
    ON watchlist_alert_rules(watchlist_item_id);

CREATE INDEX IF NOT EXISTS idx_watchlist_alert_rules_enabled
    ON watchlist_alert_rules(enabled);
