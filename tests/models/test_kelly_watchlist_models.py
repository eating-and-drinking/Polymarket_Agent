"""Tests for Kelly watchlist models and migration contract."""

from pathlib import Path

from sqlalchemy import Boolean, Integer, String, inspect as sql_inspect

from app.kelly.models.watchlist import KellyWatchlistAlertRule, KellyWatchlistItem


def _index_map(model):
    return {index.name: index for index in model.__table__.indexes}


class TestKellyWatchlistItemModel:
    def test_watchlist_item_columns_indexes_and_defaults(self):
        mapper = sql_inspect(KellyWatchlistItem)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "proxy_wallet",
            "source",
            "note",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["user_id"].type, Integer)
        assert isinstance(mapper.columns["proxy_wallet"].type, String)
        assert isinstance(mapper.columns["source"].type, String)
        assert mapper.columns["source"].default.arg == "manual_search"

        indexes = _index_map(KellyWatchlistItem)
        assert "uq_watchlist_items_user_wallet" in indexes
        assert indexes["uq_watchlist_items_user_wallet"].unique is True
        assert "idx_watchlist_items_user_id" in indexes
        assert "idx_watchlist_items_proxy_wallet" in indexes
        assert "idx_watchlist_items_created_at" in indexes


class TestKellyWatchlistAlertRuleModel:
    def test_watchlist_alert_rule_columns_indexes_and_defaults(self):
        mapper = sql_inspect(KellyWatchlistAlertRule)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "watchlist_item_id",
            "alert_type",
            "enabled",
            "threshold_json",
            "channel_json",
            "created_at",
            "updated_at",
        }.issubset(column_names)

        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["watchlist_item_id"].type, Integer)
        assert isinstance(mapper.columns["alert_type"].type, String)
        assert isinstance(mapper.columns["enabled"].type, Boolean)
        assert mapper.columns["enabled"].default.arg is False

        indexes = _index_map(KellyWatchlistAlertRule)
        assert "uq_watchlist_alert_rules_item_type" in indexes
        assert indexes["uq_watchlist_alert_rules_item_type"].unique is True
        assert "idx_watchlist_alert_rules_watchlist_item_id" in indexes
        assert "idx_watchlist_alert_rules_enabled" in indexes


class TestKellyWatchlistMigration:
    def test_migration_contains_expected_tables_constraints_and_indexes(self):
        migration_sql = Path("migrations/017_kelly_watchlist.sql").read_text(encoding="utf-8")

        assert "CREATE TABLE IF NOT EXISTS watchlist_items" in migration_sql
        assert "CREATE TABLE IF NOT EXISTS watchlist_alert_rules" in migration_sql

        assert "user_id INTEGER NOT NULL REFERENCES hl_users(id) ON DELETE CASCADE" in migration_sql
        assert "proxy_wallet VARCHAR(128) NOT NULL" in migration_sql
        assert "source VARCHAR(32) NOT NULL DEFAULT 'manual_search'" in migration_sql
        assert "updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_watchlist_items_user_wallet" in migration_sql
        assert "ON watchlist_items(user_id, proxy_wallet);" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_watchlist_items_user_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_watchlist_items_proxy_wallet" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_watchlist_items_created_at" in migration_sql

        assert "watchlist_item_id INTEGER NOT NULL REFERENCES watchlist_items(id) ON DELETE CASCADE" in migration_sql
        assert "alert_type VARCHAR(64) NOT NULL" in migration_sql
        assert "enabled BOOLEAN NOT NULL DEFAULT FALSE" in migration_sql
        assert "threshold_json JSONB" in migration_sql
        assert "channel_json JSONB" in migration_sql

        assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_watchlist_alert_rules_item_type" in migration_sql
        assert "ON watchlist_alert_rules(watchlist_item_id, alert_type);" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_watchlist_alert_rules_watchlist_item_id" in migration_sql
        assert "CREATE INDEX IF NOT EXISTS idx_watchlist_alert_rules_enabled" in migration_sql
