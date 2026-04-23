"""Tests for executor callback delivery service."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from executor.core.settings import get_settings
from executor.services.callback_service import ExecutorCallbackService


def _event(**overrides):
    data = {
        "id": 1,
        "event_id": "uk_evt_10001",
        "idempotency_key": "uk:copy_trade.executed:fill_001",
        "user_id": 42,
        "kelly_task_id": 77,
        "execution_account_id": "uk_acc_001",
        "execution_task_id": "uk_task_001",
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "occurred_at": datetime(2026, 4, 22, 10, 31, tzinfo=UTC),
        "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.42, "size": 5},
        "error": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_schedule_callback_creates_pending_delivery_record():
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    service = ExecutorCallbackService(db=db, http_client=AsyncMock())

    delivery = await service.schedule_callback(event=_event())

    assert delivery.delivery_status == "pending"
    assert delivery.callback_target.endswith("/api/v1/kelly/internal/execution/events")
    assert delivery.request_payload["event_id"] == "uk_evt_10001"
    db.add.assert_called_once()


@pytest.mark.asyncio
async def test_dispatch_delivery_marks_successful_callback_as_delivered():
    db = AsyncMock()
    db.commit = AsyncMock()
    http_client = MagicMock()
    http_client.post = AsyncMock(return_value=httpx.Response(200, json={"accepted": True, "request_id": "req_kelly_001"}))
    service = ExecutorCallbackService(db=db, http_client=http_client)

    delivery = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="pending",
        attempt_count=0,
        last_attempt_at=None,
        next_attempt_at=None,
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )

    result = await service.dispatch_delivery(delivery)

    assert result.delivery_status == "delivered"
    assert result.attempt_count == 1
    assert result.last_http_status == 200
    assert result.response_payload == {"accepted": True, "request_id": "req_kelly_001"}
    assert result.delivered_at is not None
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_delivery_marks_failed_callback_for_retry():
    db = AsyncMock()
    db.commit = AsyncMock()
    http_client = MagicMock()
    http_client.post = AsyncMock(side_effect=httpx.HTTPError("kelly unavailable"))
    service = ExecutorCallbackService(db=db, http_client=http_client)

    delivery = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="pending",
        attempt_count=0,
        last_attempt_at=None,
        next_attempt_at=None,
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )

    result = await service.dispatch_delivery(delivery)

    assert result.delivery_status == "failed"
    assert result.attempt_count == 1
    assert result.last_error_code == "callback_delivery_failed"
    assert result.last_error_message == "kelly unavailable"
    assert result.next_attempt_at is not None
    assert result.dead_lettered is False
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_delivery_fails_closed_when_callback_api_key_is_unconfigured():
    db = AsyncMock()
    db.commit = AsyncMock()
    http_client = MagicMock()
    http_client.post = AsyncMock()
    service = ExecutorCallbackService(db=db, http_client=http_client)
    settings = get_settings()
    previous_key = settings.KELLY_CALLBACK_API_KEY
    settings.KELLY_CALLBACK_API_KEY = ""
    delivery = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="pending",
        attempt_count=0,
        last_attempt_at=None,
        next_attempt_at=None,
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )

    try:
        result = await service.dispatch_delivery(delivery)
    finally:
        settings.KELLY_CALLBACK_API_KEY = previous_key

    assert result.delivery_status == "failed"
    assert "unconfigured" in result.last_error_message
    http_client.post.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_pending_deliveries_processes_only_due_pending_items():
    due_pending = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="pending",
        attempt_count=0,
        last_attempt_at=None,
        next_attempt_at=None,
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )
    future_pending = SimpleNamespace(
        event_id="uk_evt_10002",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="pending",
        attempt_count=0,
        last_attempt_at=None,
        next_attempt_at=datetime(2099, 1, 1, tzinfo=UTC),
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10002"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )
    result_rows = MagicMock()
    result_rows.scalars.return_value.all.return_value = [due_pending]
    db = AsyncMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=result_rows)
    http_client = MagicMock()
    http_client.post = AsyncMock(return_value=httpx.Response(200, json={"accepted": True}))
    service = ExecutorCallbackService(db=db, http_client=http_client)

    result = await service.dispatch_pending_deliveries(limit=10)

    assert result["processed"] == 1
    assert due_pending.delivery_status == "delivered"
    assert future_pending.delivery_status == "pending"


@pytest.mark.asyncio
async def test_dispatch_delivery_dead_letters_after_max_attempts():
    db = AsyncMock()
    db.commit = AsyncMock()
    http_client = MagicMock()
    http_client.post = AsyncMock(side_effect=httpx.HTTPError("kelly unavailable"))
    service = ExecutorCallbackService(db=db, http_client=http_client)

    delivery = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="failed",
        attempt_count=2,
        last_attempt_at=None,
        next_attempt_at=None,
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )

    result = await service.dispatch_delivery(delivery)

    assert result.delivery_status == "dead_letter"
    assert result.dead_lettered is True
    assert result.next_attempt_at is None


@pytest.mark.asyncio
async def test_dispatch_pending_deliveries_retries_due_failed_items():
    due_failed = SimpleNamespace(
        event_id="uk_evt_10001",
        callback_target="http://kelly.test/api/v1/kelly/internal/execution/events",
        delivery_status="failed",
        attempt_count=1,
        last_attempt_at=None,
        next_attempt_at=datetime(2026, 4, 22, 10, 0, tzinfo=UTC),
        last_http_status=None,
        last_error_code=None,
        last_error_message=None,
        request_payload={"event_id": "uk_evt_10001"},
        response_payload=None,
        delivered_at=None,
        dead_lettered=False,
    )
    result_rows = MagicMock()
    result_rows.scalars.return_value.all.return_value = [due_failed]
    db = AsyncMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=result_rows)
    http_client = MagicMock()
    http_client.post = AsyncMock(return_value=httpx.Response(200, json={"accepted": True}))
    service = ExecutorCallbackService(db=db, http_client=http_client)

    result = await service.dispatch_pending_deliveries(limit=10)

    assert result["processed"] == 1
    assert due_failed.delivery_status == "delivered"
