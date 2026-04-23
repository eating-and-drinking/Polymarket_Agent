"""Migration contract tests for executor core persistence."""

from pathlib import Path


class TestExecutorCoreMigration:
    def test_migration_contains_executor_core_tables_and_indexes(self):
        migration_sql = Path("executor/migrations/001_executor_core.sql").read_text(encoding="utf-8")

        assert "CREATE TABLE IF NOT EXISTS executor_accounts" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS executor_tasks" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS executor_events" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS executor_callback_deliveries" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_accounts_provider_account" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_tasks_execution_task_id" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_events_event_id" in migration_sql
        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_executor_callback_deliveries_event_target" in migration_sql

        assert "account_sync_status VARCHAR(64) NOT NULL DEFAULT 'pending'" in migration_sql
        assert "execution_status VARCHAR(64) NOT NULL DEFAULT 'pending'" in migration_sql
        assert "payload JSONB NOT NULL DEFAULT '{}'::jsonb" in migration_sql
        assert "delivery_status VARCHAR(64) NOT NULL DEFAULT 'pending'" in migration_sql
