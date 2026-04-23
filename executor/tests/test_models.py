"""Tests for executor persistence models."""

from sqlalchemy import Integer, String, inspect as sql_inspect

from executor.models.account import ExecutorAccount
from executor.models.callback import ExecutorCallbackDelivery
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask


def _index_map(model):
    return {index.name: index for index in model.__table__.indexes}


class TestExecutorAccountModel:
    def test_account_columns_and_indexes(self):
        mapper = sql_inspect(ExecutorAccount)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "polymarket_account_id",
            "wallet_binding_id",
            "execution_provider",
            "execution_region",
            "execution_account_id",
            "account_sync_status",
            "account_snapshot",
            "credentials_version",
            "last_synced_at",
            "last_error_code",
            "last_error_message",
            "created_at",
            "updated_at",
        }.issubset(column_names)
        assert isinstance(mapper.columns["id"].type, Integer)
        assert isinstance(mapper.columns["execution_provider"].type, String)
        assert mapper.columns["account_sync_status"].default.arg == "pending"

        indexes = _index_map(ExecutorAccount)
        assert "uq_executor_accounts_provider_account" in indexes
        assert indexes["uq_executor_accounts_provider_account"].unique is True
        assert "uq_executor_accounts_execution_account_id" in indexes
        assert indexes["uq_executor_accounts_execution_account_id"].unique is True


class TestExecutorTaskModel:
    def test_task_columns_and_indexes(self):
        mapper = sql_inspect(ExecutorTask)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "user_id",
            "kelly_task_id",
            "execution_account_id",
            "execution_task_id",
            "target_type",
            "target_id",
            "task_status",
            "execution_status",
            "config_snapshot",
            "last_event_id",
            "last_event_type",
            "last_event_at",
            "last_error_code",
            "last_error_message",
            "tombstoned_at",
            "created_at",
            "updated_at",
        }.issubset(column_names)
        assert mapper.columns["task_status"].default.arg == "draft"
        assert mapper.columns["execution_status"].default.arg == "pending"

        indexes = _index_map(ExecutorTask)
        assert "uq_executor_tasks_execution_task_id" in indexes
        assert indexes["uq_executor_tasks_execution_task_id"].unique is True
        assert "uq_executor_tasks_kelly_task_account" in indexes
        assert indexes["uq_executor_tasks_kelly_task_account"].unique is True


class TestExecutorEventModel:
    def test_event_columns_and_indexes(self):
        mapper = sql_inspect(ExecutorEvent)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "event_id",
            "idempotency_key",
            "user_id",
            "kelly_task_id",
            "execution_account_id",
            "execution_task_id",
            "event_type",
            "event_status",
            "occurred_at",
            "payload",
            "error",
            "created_at",
        }.issubset(column_names)

        indexes = _index_map(ExecutorEvent)
        assert "uq_executor_events_event_id" in indexes
        assert indexes["uq_executor_events_event_id"].unique is True
        assert "uq_executor_events_idempotency_key" in indexes
        assert indexes["uq_executor_events_idempotency_key"].unique is True


class TestExecutorCallbackDeliveryModel:
    def test_callback_delivery_columns_and_indexes(self):
        mapper = sql_inspect(ExecutorCallbackDelivery)
        column_names = {column.name for column in mapper.columns}

        assert {
            "id",
            "event_id",
            "callback_target",
            "delivery_status",
            "attempt_count",
            "last_attempt_at",
            "next_attempt_at",
            "last_http_status",
            "last_error_code",
            "last_error_message",
            "request_payload",
            "response_payload",
            "delivered_at",
            "dead_lettered",
            "created_at",
            "updated_at",
        }.issubset(column_names)
        assert mapper.columns["delivery_status"].default.arg == "pending"
        assert mapper.columns["attempt_count"].default.arg == 0

        indexes = _index_map(ExecutorCallbackDelivery)
        assert "uq_executor_callback_deliveries_event_target" in indexes
        assert indexes["uq_executor_callback_deliveries_event_target"].unique is True
