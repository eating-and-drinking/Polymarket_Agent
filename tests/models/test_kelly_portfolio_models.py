"""Tests for Kelly portfolio truth-layer models."""

from sqlalchemy import Integer, Numeric, String, inspect as sql_inspect

from app.kelly.models.portfolio import KellyPortfolioSnapshot, KellyTaskPosition


def _index_map(model):
    return {index.name: index for index in model.__table__.indexes}


class TestKellyTaskPositionModel:
    def test_task_position_columns_indexes_and_defaults(self):
        mapper = sql_inspect(KellyTaskPosition)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "task_id",
            "user_id",
            "target_type",
            "target_id",
            "condition_id",
            "token_id",
            "position_size",
            "position_value_usdc",
            "unrealized_pnl_usdc",
            "position_status",
            "snapshot_payload",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["task_id"].type, Integer)
        assert isinstance(mapper.columns["user_id"].type, Integer)
        assert isinstance(mapper.columns["target_type"].type, String)
        assert isinstance(mapper.columns["target_id"].type, String)
        assert isinstance(mapper.columns["position_size"].type, Numeric)
        assert mapper.columns["position_status"].default.arg == "open"

        indexes = _index_map(KellyTaskPosition)
        assert "uq_kelly_task_positions_identity" in indexes
        assert indexes["uq_kelly_task_positions_identity"].unique is True
        assert "idx_kelly_task_positions_task_id" in indexes
        assert "idx_kelly_task_positions_user_id" in indexes
        assert "idx_kelly_task_positions_status" in indexes
        assert "idx_kelly_task_positions_condition_id" in indexes
        assert "idx_kelly_task_positions_last_trade_at" in indexes


class TestKellyPortfolioSnapshotModel:
    def test_portfolio_snapshot_columns_indexes(self):
        mapper = sql_inspect(KellyPortfolioSnapshot)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "active_tasks_count",
            "paused_tasks_count",
            "positions_count",
            "allocated_capital_usdc",
            "positions_value_usdc",
            "available_usdc_balance",
            "account_value_usdc",
            "unrealized_pnl_usdc",
            "realized_pnl_usdc",
            "total_pnl_usdc",
            "roi_pct",
            "snapshot_source",
            "snapshot_payload",
            "captured_at",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["user_id"].type, Integer)
        assert isinstance(mapper.columns["allocated_capital_usdc"].type, Numeric)

        indexes = _index_map(KellyPortfolioSnapshot)
        assert "uq_kelly_portfolio_snapshots_user_captured_at" in indexes
        assert indexes["uq_kelly_portfolio_snapshots_user_captured_at"].unique is True
        assert "idx_kelly_portfolio_snapshots_user_id" in indexes
        assert "idx_kelly_portfolio_snapshots_captured_at" in indexes
