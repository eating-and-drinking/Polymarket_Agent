-- =====================================================
-- 019_kelly_notifications.sql
-- Kelly notification inbox and delivery tables
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_notifications (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    notification_type VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'info',
    title VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    source_type VARCHAR(64) NOT NULL,
    source_id VARCHAR(255),
    task_id INTEGER REFERENCES kelly_copy_tasks(id) ON DELETE SET NULL,
    entity_address VARCHAR(128),
    market_slug VARCHAR(255),
    amount_usdc NUMERIC(28, 10),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    dedupe_key VARCHAR(255),
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    read_at TIMESTAMP WITH TIME ZONE,
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_kelly_notifications_severity
        CHECK (severity IN ('info', 'success', 'warning', 'error')),
    CONSTRAINT ck_kelly_notifications_read_at
        CHECK (read_at IS NULL OR is_read = TRUE)
);

CREATE INDEX IF NOT EXISTS idx_kelly_notifications_user_occurred
    ON kelly_notifications(user_id, occurred_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_kelly_notifications_user_unread
    ON kelly_notifications(user_id, is_read, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_kelly_notifications_type
    ON kelly_notifications(notification_type);

CREATE INDEX IF NOT EXISTS idx_kelly_notifications_source
    ON kelly_notifications(source_type, source_id);

CREATE INDEX IF NOT EXISTS idx_kelly_notifications_task_id
    ON kelly_notifications(task_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_notifications_user_dedupe
    ON kelly_notifications(user_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL;


CREATE TABLE IF NOT EXISTS kelly_notification_deliveries (
    id BIGSERIAL PRIMARY KEY,
    notification_id BIGINT NOT NULL REFERENCES kelly_notifications(id) ON DELETE CASCADE,
    channel VARCHAR(32) NOT NULL,
    delivery_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    status_reason VARCHAR(64),
    target_snapshot VARCHAR(255),
    provider_message_id VARCHAR(255),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    payload_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_error_code VARCHAR(64),
    last_error_message TEXT,
    last_attempt_at TIMESTAMP WITH TIME ZONE,
    sent_at TIMESTAMP WITH TIME ZONE,
    delivered_at TIMESTAMP WITH TIME ZONE,
    next_retry_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_kelly_notification_deliveries_channel
        CHECK (channel IN ('in_app', 'telegram')),
    CONSTRAINT ck_kelly_notification_deliveries_status
        CHECK (delivery_status IN ('pending', 'delivered', 'failed', 'skipped')),
    CONSTRAINT uq_kelly_notification_deliveries_notification_channel
        UNIQUE (notification_id, channel)
);

CREATE INDEX IF NOT EXISTS idx_kelly_notification_deliveries_notification_id
    ON kelly_notification_deliveries(notification_id);

CREATE INDEX IF NOT EXISTS idx_kelly_notification_deliveries_channel_status
    ON kelly_notification_deliveries(channel, delivery_status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_kelly_notification_deliveries_retry
    ON kelly_notification_deliveries(delivery_status, next_retry_at)
    WHERE delivery_status = 'failed';
