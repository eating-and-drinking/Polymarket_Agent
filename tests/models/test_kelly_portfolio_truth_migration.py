"""Migration contract tests for Kelly portfolio truth-layer tables."""

from pathlib import Path


class TestKellyPortfolioTruthMigration:
    def test_migration_contains_expected_tables_constraints_and_indexes(self):
        migration_sql = Path("migrations/018_kelly_portfolio_truth.sql").read_text(encoding="utf-8")

        assert "CREATE TABLE IF NOT EXISTS kelly_task_positions" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS kelly_portfolio_snapshots" in migration_sql

        assert "task_id INTEGER NOT NULL REFERENCES kelly_copy_tasks(id) ON DELETE CASCADE" in migration_sql
        assert "user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE" in migration_sql
        assert "position_status VARCHAR(32) NOT NULL DEFAULT 'open'" in migration_sql
        assert "snapshot_payload JSONB" in migration_sql
        assert "updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_task_positions_identity" in migration_sql
        assert "ON kelly_task_positions(task_id, condition_id, token_id, position_status);" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_task_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_user_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_status" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_condition_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_task_positions_last_trade_at" in migration_sql

        assert "allocated_capital_usdc NUMERIC(28, 10)" in migration_sql
        assert "positions_value_usdc NUMERIC(28, 10)" in migration_sql
        assert "available_usdc_balance NUMERIC(28, 10)" in migration_sql
        assert "account_value_usdc NUMERIC(28, 10)" in migration_sql
        assert "unrealized_pnl_usdc NUMERIC(28, 10)" in migration_sql
        assert "total_pnl_usdc NUMERIC(28, 10)" in migration_sql
        assert "captured_at TIMESTAMP WITH TIME ZONE NOT NULL" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_kelly_portfolio_snapshots_user_captured_at" in migration_sql
        assert "ON kelly_portfolio_snapshots(user_id, captured_at);" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_portfolio_snapshots_user_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_kelly_portfolio_snapshots_captured_at" in migration_sql
