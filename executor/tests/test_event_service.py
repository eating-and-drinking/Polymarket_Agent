"""Tests for executor event service and callback linkage."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from executor.services.event_service import ExecutorEventService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _scalars_result(values):
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    return result


def _task(**overrides):
    data = {
        "id": 1,
        "user_id": 42,
        "kelly_task_id": 301,
        "execution_account_id": "uk_acc_001",
        "execution_task_id": "uk_task_001",
        "target_type": "wallet",
        "target_id": "0xsource_wallet",
        "task_status": "running",
        "execution_status": "active",
        "config_snapshot": {"copy_mode": "fixed_amount"},
        "last_event_id": None,
        "last_event_type": None,
        "last_event_at": None,
        "last_error_code": None,
        "last_error_message": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _event_payload(**overrides):
    data = {
        "event_id": "uk_evt_10001",
        "idempotency_key": "uk:copy_trade.executed:fill_001",
        "user_id": 42,
        "kelly_task_id": 301,
        "execution_account_id": "uk_acc_001",
        "execution_task_id": "uk_task_001",
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "occurred_at": datetime(2026, 4, 22, 10, 31, tzinfo=UTC),
        "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.42, "size": 5},
        "error": None,
    }
    data.update(overrides)
    return data


def _stored_event(**overrides):
    data = {
        "id": 1,
        "event_id": "uk_evt_10001",
        "idempotency_key": "uk:copy_trade.executed:fill_001",
        "occurred_at": datetime(2026, 4, 22, 10, 31, tzinfo=UTC),
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.42, "size": 5},
        "error": None,
        "execution_task_id": "uk_task_001",
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_append_event_persists_event_updates_task_and_schedules_callback():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    task = _task()
    db.execute = AsyncMock(side_effect=[_scalar_result(None), _scalar_result(task)])
    callback_service = MagicMock()
    callback_service.schedule_callback = AsyncMock()
    service = ExecutorEventService(db=db, callback_service=callback_service)

    event = await service.append_event(_event_payload())

    assert event.event_id == "uk_evt_10001"
    assert task.last_event_id == "uk_evt_10001"
    assert task.last_event_type == "copy_trade.executed"
    callback_service.schedule_callback.assert_awaited_once()
    assert db.commit.await_count == 2


@pytest.mark.asyncio
async def test_append_event_returns_existing_event_without_scheduling_duplicate_callback():
    existing_event = SimpleNamespace(
        event_id="uk_evt_10001",
        idempotency_key="uk:copy_trade.executed:fill_001",
        execution_task_id="uk_task_001",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(existing_event))
    callback_service = MagicMock()
    callback_service.schedule_callback = AsyncMock()
    service = ExecutorEventService(db=db, callback_service=callback_service)

    event = await service.append_event(_event_payload())

    assert event is existing_event
    db.add.assert_not_called()
    callback_service.schedule_callback.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_task_events_filters_by_after_event_id_and_after_occurred_at():
    task = _task()
    db = AsyncMock()
    events = [
        _stored_event(id=1, event_id="uk_evt_10001", occurred_at=datetime(2026, 4, 22, 10, 31, tzinfo=UTC)),
        _stored_event(id=2, event_id="uk_evt_10002", occurred_at=datetime(2026, 4, 22, 10, 32, tzinfo=UTC)),
        _stored_event(id=3, event_id="uk_evt_10003", occurred_at=datetime(2026, 4, 22, 10, 33, tzinfo=UTC)),
    ]
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalars_result(events[1:]),
            _scalar_result(task),
            _scalars_result(events[1:]),
        ]
    )
    service = ExecutorEventService(db=db)

    by_event_id = await service.get_task_events("uk_task_001", after_event_id="uk_evt_10001")
    by_occurred_at = await service.get_task_events("uk_task_001", after_occurred_at="2026-04-22T10:31:30Z")

    assert [item.event_id for item in by_event_id.items] == ["uk_evt_10002", "uk_evt_10003"]
    assert [item.event_id for item in by_occurred_at.items] == ["uk_evt_10002", "uk_evt_10003"]


@pytest.mark.asyncio
async def test_get_task_events_prefers_cursor_over_after_filters():
    task = _task()
    db = AsyncMock()
    events = [
        _stored_event(id=1, event_id="uk_evt_10001"),
        _stored_event(id=2, event_id="uk_evt_10002"),
        _stored_event(id=3, event_id="uk_evt_10003"),
    ]
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalars_result(events[2:]),
        ]
    )
    service = ExecutorEventService(db=db)

    payload = await service.get_task_events(
        "uk_task_001",
        after_event_id="uk_evt_10001",
        cursor="uk_evt_10002",
    )

    assert [item.event_id for item in payload.items] == ["uk_evt_10003"]


@pytest.mark.asyncio
async def test_get_task_events_returns_next_cursor_when_more_results_exist():
    task = _task()
    db = AsyncMock()
    events = [
        _stored_event(id=1, event_id="uk_evt_10001"),
        _stored_event(id=2, event_id="uk_evt_10002"),
        _stored_event(id=3, event_id="uk_evt_10003"),
    ]

    async def execute(statement):
        table_name = statement.get_final_froms()[0].name
        if table_name == "executor_tasks":
            return _scalar_result(task)

        result_rows = MagicMock()
        limit_value = statement._limit_clause.value
        result_rows.scalars.return_value.all.return_value = events[:limit_value]
        return result_rows

    db.execute = AsyncMock(side_effect=execute)
    service = ExecutorEventService(db=db)

    payload = await service.get_task_events("uk_task_001", limit=2)

    assert [item.event_id for item in payload.items] == ["uk_evt_10001", "uk_evt_10002"]
    assert payload.next_cursor == "uk_evt_10002"
