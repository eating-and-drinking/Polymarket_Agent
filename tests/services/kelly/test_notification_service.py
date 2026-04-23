"""Tests for Kelly notification dispatch/retry service behavior."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.kelly.services.notification.notification import KellyNotificationService
from app.kelly.services.wallet.wallet import KellyWalletService


@pytest.mark.asyncio
async def test_dispatch_pending_telegram_deliveries_marks_delivery_delivered():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=101,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=501,
        notification_id=101,
        channel="telegram",
        delivery_status="pending",
        status_reason=None,
        target_snapshot="123456",
        provider_message_id=None,
        attempt_count=0,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code=None,
        last_error_message=None,
        last_attempt_at=None,
        sent_at=None,
        delivered_at=None,
        next_retry_at=None,
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock(
        return_value={"provider_message_id": "tg-msg-500", "provider_payload": {"ok": True}}
    )

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=SimpleNamespace(telegram_chat_id="123456"))

    result = await service.dispatch_pending_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 1, "failed": 0}
    assert delivery.delivery_status == "delivered"
    assert delivery.provider_message_id == "tg-msg-500"
    assert delivery.attempt_count == 1
    assert delivery.next_retry_at is None
    dispatch_service.send_notification.assert_awaited_once_with(notification, delivery)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_pending_telegram_deliveries_skips_when_binding_removed():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=105,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=505,
        notification_id=105,
        channel="telegram",
        delivery_status="pending",
        status_reason=None,
        target_snapshot="old-chat",
        provider_message_id=None,
        attempt_count=0,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code=None,
        last_error_message=None,
        last_attempt_at=None,
        sent_at=None,
        delivered_at=None,
        next_retry_at=None,
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock()

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)

    result = await service.dispatch_pending_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 0, "failed": 0}
    assert delivery.delivery_status == "skipped"
    assert delivery.status_reason == "telegram_unbound"
    assert delivery.target_snapshot is None
    dispatch_service.send_notification.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_pending_telegram_deliveries_refreshes_target_snapshot_before_send():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=106,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=506,
        notification_id=106,
        channel="telegram",
        delivery_status="pending",
        status_reason=None,
        target_snapshot="old-chat",
        provider_message_id=None,
        attempt_count=0,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code=None,
        last_error_message=None,
        last_attempt_at=None,
        sent_at=None,
        delivered_at=None,
        next_retry_at=None,
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock(
        return_value={"provider_message_id": "tg-msg-600", "provider_payload": {"ok": True}}
    )

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(
        return_value=SimpleNamespace(telegram_chat_id="new-chat")
    )

    result = await service.dispatch_pending_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 1, "failed": 0}
    assert delivery.target_snapshot == "new-chat"
    dispatch_service.send_notification.assert_awaited_once_with(notification, delivery)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_failed_telegram_deliveries_marks_delivery_delivered_after_success():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=102,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=502,
        notification_id=102,
        channel="telegram",
        delivery_status="failed",
        status_reason="provider_error",
        target_snapshot="123456",
        provider_message_id=None,
        attempt_count=1,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code="provider_error",
        last_error_message="telegram api down",
        last_attempt_at=datetime.now(UTC) - timedelta(minutes=5),
        sent_at=None,
        delivered_at=None,
        next_retry_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock(
        return_value={"provider_message_id": "tg-msg-501", "provider_payload": {"ok": True}}
    )

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=SimpleNamespace(telegram_chat_id="123456"))

    result = await service.retry_failed_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 1, "failed": 0}
    assert delivery.delivery_status == "delivered"
    assert delivery.provider_message_id == "tg-msg-501"
    assert delivery.attempt_count == 2
    assert delivery.status_reason is None
    assert delivery.last_error_code is None
    assert delivery.last_error_message is None
    assert delivery.next_retry_at is None
    dispatch_service.send_notification.assert_awaited_once_with(notification, delivery)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_failed_telegram_deliveries_skips_when_trade_alerts_disabled():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=107,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=507,
        notification_id=107,
        channel="telegram",
        delivery_status="failed",
        status_reason="provider_error",
        target_snapshot="123456",
        provider_message_id=None,
        attempt_count=2,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code="provider_error",
        last_error_message="telegram api down",
        last_attempt_at=datetime.now(UTC) - timedelta(minutes=5),
        sent_at=None,
        delivered_at=None,
        next_retry_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock()

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=False,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(
        return_value=SimpleNamespace(telegram_chat_id="123456")
    )

    result = await service.retry_failed_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 0, "failed": 0}
    assert delivery.delivery_status == "skipped"
    assert delivery.status_reason == "preference_disabled"
    assert delivery.next_retry_at is None
    dispatch_service.send_notification.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_failed_telegram_deliveries_keeps_failed_and_bumps_retry_on_error():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=103,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=503,
        notification_id=103,
        channel="telegram",
        delivery_status="failed",
        status_reason="provider_error",
        target_snapshot="123456",
        provider_message_id=None,
        attempt_count=2,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code="provider_error",
        last_error_message="telegram api down",
        last_attempt_at=datetime.now(UTC) - timedelta(minutes=5),
        sent_at=None,
        delivered_at=None,
        next_retry_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock(side_effect=RuntimeError("telegram api still down"))

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=SimpleNamespace(telegram_chat_id="123456"))

    result = await service.retry_failed_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 0, "failed": 1}
    assert delivery.delivery_status == "failed"
    assert delivery.attempt_count == 3
    assert delivery.status_reason == "provider_error"
    assert delivery.last_error_message == "telegram api still down"
    assert delivery.next_retry_at is not None
    dispatch_service.send_notification.assert_awaited_once_with(notification, delivery)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_failed_telegram_deliveries_sanitizes_request_error_message():
    db = AsyncMock()
    db.commit = AsyncMock()

    notification = SimpleNamespace(
        id=104,
        user_id=42,
        notification_type="portfolio.trade_executed",
        title="Copy trade executed",
        message="Copy task 0xabc123 executed BUY $250",
        source_type="copy_task_event",
        source_id="77:copy_trade.executed",
        task_id=77,
        entity_address="0xabc123",
        market_slug=None,
        amount_usdc=250.0,
        metadata_json={"side": "BUY"},
    )
    delivery = SimpleNamespace(
        id=504,
        notification_id=104,
        channel="telegram",
        delivery_status="failed",
        status_reason="provider_error",
        target_snapshot="123456",
        provider_message_id=None,
        attempt_count=2,
        payload_snapshot={"message": "Copy task 0xabc123 executed BUY $250"},
        last_error_code="provider_error",
        last_error_message="telegram api down",
        last_attempt_at=datetime.now(UTC) - timedelta(minutes=5),
        sent_at=None,
        delivered_at=None,
        next_retry_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    request = httpx.Request(
        "POST",
        "https://api.telegram.org/bot123456:secret-token/sendMessage",
    )
    exc = httpx.RequestError(
        "request failed for https://api.telegram.org/bot123456:secret-token/sendMessage",
        request=request,
    )

    dispatch_service = MagicMock()
    dispatch_service.send_notification = AsyncMock(side_effect=exc)

    service = KellyNotificationService(db=db, telegram_dispatch_service=dispatch_service)
    service._list_telegram_delivery_pairs = AsyncMock(return_value=[(notification, delivery)])
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="00:00",
            quiet_hours_to="00:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=SimpleNamespace(telegram_chat_id="123456"))

    result = await service.retry_failed_telegram_deliveries(limit=10)

    assert result == {"processed": 1, "delivered": 0, "failed": 1}
    assert delivery.delivery_status == "failed"
    assert delivery.attempt_count == 3
    assert "secret-token" not in delivery.last_error_message
    assert "/bot***" in delivery.last_error_message
    dispatch_service.send_notification.assert_awaited_once_with(notification, delivery)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_telegram_delivery_pairs_filters_failed_rows_by_next_retry_at():
    session = AsyncMock()
    service = KellyNotificationService(db=session)
    service._notifications_table_available = AsyncMock(return_value=True)
    execute_result = MagicMock()
    execute_result.all.return_value = []
    session.execute = AsyncMock(return_value=execute_result)

    await service._list_telegram_delivery_pairs(session, status="failed", limit=10)

    statement = session.execute.await_args.args[0]
    sql_text = str(statement)
    assert "next_retry_at" in sql_text
    assert "<=" in sql_text
    assert "OR" in sql_text.upper()


def test_delivery_error_message_is_sanitized_for_http_status_error():
    request = httpx.Request(
        "POST",
        "https://api.telegram.org/bot123456:secret-token/sendMessage",
    )
    response = httpx.Response(401, request=request)
    exc = httpx.HTTPStatusError("telegram unauthorized", request=request, response=response)

    sanitized = KellyWalletService._sanitize_delivery_error_message(exc)

    assert "secret-token" not in sanitized
    assert "/bot***" in sanitized
    assert "sendMessage" in sanitized


def test_delivery_error_message_is_sanitized_for_request_error():
    request = httpx.Request(
        "POST",
        "https://api.telegram.org/bot123456:secret-token/sendMessage",
    )
    exc = httpx.RequestError(
        "request failed for https://api.telegram.org/bot123456:secret-token/sendMessage",
        request=request,
    )

    sanitized = KellyWalletService._sanitize_delivery_error_message(exc)

    assert "secret-token" not in sanitized
    assert "/bot***" in sanitized
    assert "sendMessage" in sanitized
