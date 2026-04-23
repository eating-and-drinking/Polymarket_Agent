"""Tests for Kelly execution callback handling."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.execution.callbacks import KellyExecutionCallbackService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _task(**overrides):
    data = {
        "id": 77,
        "user_id": 42,
        "task_status": "running",
        "execution_task_id": "uk_task_001",
        "execution_account_id": "uk_acc_001",
        "execution_status": "active",
        "execution_last_event_id": None,
        "execution_last_event_type": None,
        "execution_last_event_at": None,
        "execution_last_error_code": None,
        "execution_last_error_message": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _envelope(**overrides):
    data = {
        "event_id": "uk_evt_10001",
        "idempotency_key": "uk:copy_trade.executed:fill_001",
        "source": "uk_execution_service",
        "request_id": "req_uk_001",
        "occurred_at": "2026-04-22T10:31:00Z",
        "user_id": 42,
        "kelly_task_id": 77,
        "execution_account_id": "uk_acc_001",
        "execution_task_id": "uk_task_001",
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.42, "size": 5, "market": "BTC 80k"},
        "error": None,
    }
    data.update(overrides)
    return data


@pytest.mark.asyncio
async def test_callback_service_persists_inbox_updates_task_and_appends_domain_event():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    task = _task()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(task),
            _scalar_result(None),
        ]
    )
    truth_service = MagicMock()
    truth_service.rebuild_portfolio_truth_for_user = AsyncMock(return_value={"ok": True})
    notification_wallet_service = MagicMock()
    notification_wallet_service._maybe_add_copy_task_notification = AsyncMock(return_value=None)
    service = KellyExecutionCallbackService(
        db=db,
        portfolio_truth_service=truth_service,
        notification_wallet_service=notification_wallet_service,
    )

    result = await service.handle_callback(envelope=_envelope(), api_key_valid=True)

    assert result["accepted"] is True
    assert task.execution_last_event_id == "uk_evt_10001"
    assert task.execution_last_event_type == "copy_trade.executed"
    assert db.add.call_count == 2
    notification_wallet_service._maybe_add_copy_task_notification.assert_awaited_once()
    truth_service.rebuild_portfolio_truth_for_user.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_callback_service_returns_duplicate_for_existing_inbox_record():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(SimpleNamespace(id=1)))
    service = KellyExecutionCallbackService(db=db)

    result = await service.handle_callback(envelope=_envelope(), api_key_valid=True)

    assert result["accepted"] is True
    assert result["duplicate"] is True
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_replay_task_events_reuses_callback_mapping_logic():
    db = AsyncMock()
    task = _task()
    uk_client = MagicMock()
    uk_client.get_task_events = AsyncMock(
        return_value={
            "items": [
                {
                    "event_id": "uk_evt_10002",
                    "idempotency_key": "uk:copy_trade.executed:fill_002",
                    "occurred_at": "2026-04-22T10:32:00Z",
                    "event_type": "copy_trade.executed",
                    "event_status": "completed",
                    "payload": {"token_id": "tok-1", "side": "BUY", "price": 0.43, "size": 2},
                    "error": None,
                }
            ],
            "next_cursor": None,
        }
    )
    service = KellyExecutionCallbackService(db=db, uk_client=uk_client)
    service.handle_callback = AsyncMock(return_value={"accepted": True, "duplicate": False})

    result = await service.replay_task_events(task=task, after_event_id="uk_evt_10001")

    assert result["replayed_count"] == 1
    service.handle_callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_callback_service_accepts_terminated_event_when_task_row_is_already_deleted():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(None),
            _scalar_result(None),
        ]
    )
    truth_service = MagicMock()
    truth_service.rebuild_portfolio_truth_for_user = AsyncMock()
    service = KellyExecutionCallbackService(db=db, portfolio_truth_service=truth_service)

    result = await service.handle_callback(
        envelope=_envelope(
            event_type="execution_task.terminated",
            event_status="terminated",
            execution_account_id=None,
            payload={"close_positions_requested": False},
        ),
        api_key_valid=True,
    )

    assert result["accepted"] is True
    assert result["duplicate"] is False
    db.commit.assert_awaited_once()
    truth_service.rebuild_portfolio_truth_for_user.assert_not_awaited()


@pytest.mark.asyncio
async def test_callback_service_acknowledges_callback_when_truth_rebuild_fails():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    task = _task()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(task),
            _scalar_result(None),
        ]
    )
    truth_service = MagicMock()
    truth_service.rebuild_portfolio_truth_for_user = AsyncMock(side_effect=RuntimeError("truth refresh failed"))
    notification_wallet_service = MagicMock()
    notification_wallet_service._maybe_add_copy_task_notification = AsyncMock(return_value=None)
    service = KellyExecutionCallbackService(
        db=db,
        portfolio_truth_service=truth_service,
        notification_wallet_service=notification_wallet_service,
    )
    service._schedule_truth_refresh_retry = MagicMock()

    result = await service.handle_callback(envelope=_envelope(), api_key_valid=True)

    assert result["accepted"] is True
    assert result["duplicate"] is False
    truth_service.rebuild_portfolio_truth_for_user.assert_awaited_once_with(42)
    assert db.commit.await_count == 2
    service._schedule_truth_refresh_retry.assert_called_once_with(user_id=42, event_id="uk_evt_10001")


@pytest.mark.asyncio
async def test_duplicate_callback_retries_truth_refresh_when_prior_refresh_failed():
    db = AsyncMock()
    duplicate = SimpleNamespace(
        id=1,
        event_id="uk_evt_10001",
        error_code="portfolio_truth_refresh_failed",
        error_message="truth refresh failed",
    )
    task = _task()
    db.commit = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(duplicate),
            _scalar_result(task),
        ]
    )
    truth_service = MagicMock()
    truth_service.rebuild_portfolio_truth_for_user = AsyncMock(return_value={"ok": True})
    service = KellyExecutionCallbackService(db=db, portfolio_truth_service=truth_service)

    result = await service.handle_callback(envelope=_envelope(), api_key_valid=True)

    assert result["accepted"] is True
    assert result["duplicate"] is True
    truth_service.rebuild_portfolio_truth_for_user.assert_awaited_once_with(42)
    assert duplicate.error_code is None
    assert duplicate.error_message is None
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_callback_service_rejects_mismatched_task_identity():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    task = _task(execution_task_id="uk_task_other")
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(task),
        ]
    )
    service = KellyExecutionCallbackService(db=db)

    with pytest.raises(ValueError, match="execution callback task identity mismatch"):
        await service.handle_callback(envelope=_envelope(), api_key_valid=True)

    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_callback_service_rejects_terminated_event_with_stale_task_id_but_live_execution_task():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    task = _task(id=99)
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(None),
            _scalar_result(task),
        ]
    )
    service = KellyExecutionCallbackService(db=db)

    with pytest.raises(ValueError, match="execution callback task identity mismatch"):
        await service.handle_callback(
            envelope=_envelope(
                event_type="execution_task.terminated",
                event_status="terminated",
                payload={"close_positions_requested": False},
            ),
            api_key_valid=True,
        )

    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_callback_service_rejects_mismatched_account_identity():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    account = SimpleNamespace(
        execution_account_id="uk_acc_001",
        user_id=99,
        account_sync_status="synced",
        last_error_code=None,
        last_error_message=None,
        last_synced_at=None,
    )
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(account),
        ]
    )
    service = KellyExecutionCallbackService(db=db)

    with pytest.raises(ValueError, match="execution callback account identity mismatch"):
        await service.handle_callback(
            envelope=_envelope(
                kelly_task_id=None,
                execution_task_id=None,
                event_type="execution_account.synced",
                event_status="completed",
            ),
            api_key_valid=True,
        )

    db.commit.assert_not_awaited()
