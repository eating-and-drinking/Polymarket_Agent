"""Migration contract tests for Kelly execution split persistence."""

from pathlib import Path

from sqlalchemy import String, inspect as sql_inspect

from app.kelly.models.task import KellyCopyTask, KellyCopyTaskEvent


def _index_map(model):
    return {index.name: index for index in model.__table__.indexes}


class TestKellyExecutionSplitModels:
    def test_copy_task_model_exposes_execution_columns(self):
        mapper = sql_inspect(KellyCopyTask)
        column_names = {column.name for column in mapper.columns}

        assert {
            "execution_provider",
            "execution_region",
            "execution_account_id",
            "execution_task_id",
            "execution_status",
            "execution_status_reason",
            "execution_last_event_id",
            "execution_last_event_type",
            "execution_last_event_at",
            "execution_last_synced_at",
            "execution_last_error_code",
            "execution_last_error_message",
        }.issubset(column_names)

        assert isinstance(mapper.columns["execution_provider"].type, String)
        assert mapper.columns["execution_provider"].default.arg == "local"

        indexes = _index_map(KellyCopyTask)
        assert "idx_kelly_copy_tasks_execution_task_id" in indexes
        assert "idx_kelly_copy_tasks_execution_status" in indexes
        assert "idx_kelly_copy_tasks_execution_account_id" in indexes

    def test_copy_task_event_model_exposes_external_event_columns(self):
        mapper = sql_inspect(KellyCopyTaskEvent)
        column_names = {column.name for column in mapper.columns}

        assert {
            "source_system",
            "source_event_id",
            "dedupe_key",
            "occurred_at",
        }.issubset(column_names)

        indexes = _index_map(KellyCopyTaskEvent)
        assert "idx_kelly_copy_task_events_source_event_id" in indexes
        assert "idx_kelly_copy_task_events_dedupe_key" in indexes
        assert "idx_kelly_copy_task_events_occurred_at" in indexes


class TestKellyExecutionSplitMigration:
    def test_migration_contains_execution_tables_and_task_event_columns(self):
        migration_sql = Path("migrations/021_kelly_execution_split.sql").read_text(encoding="utf-8")

        assert "CREATE TABLE IF NOT EXISTS kelly_execution_accounts" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS kelly_execution_callback_inbox" in migration_sql

        assert "ALTER TABLE kelly_copy_tasks" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS execution_provider VARCHAR(64) NOT NULL DEFAULT 'local'" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS execution_task_id VARCHAR(255)" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS execution_last_error_message TEXT" in migration_sql

        assert "ALTER TABLE kelly_copy_task_events" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS source_system VARCHAR(32)" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS source_event_id VARCHAR(255)" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(255)" in migration_sql
        assert "ADD COLUMN IF NOT EXISTS occurred_at TIMESTAMP WITH TIME ZONE" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_accounts_provider_account" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_callback_inbox_event_id" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_execution_callback_inbox_idempotency_key" in migration_sql
