-- =====================================================
-- 014_kelly_copy_task_events.sql
-- Kelly copy task execution/audit events
-- =====================================================

CREATE TABLE IF NOT EXISTS kelly_copy_task_events (
    id SERIAL PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES kelly_copy_tasks(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE,
    event_type VARCHAR(100) NOT NULL,
    event_status VARCHAR(50) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_task_events_task_id
    ON kelly_copy_task_events(task_id);

CREATE INDEX IF NOT EXISTS idx_kelly_copy_task_events_user_id
    ON kelly_copy_task_events(user_id);
