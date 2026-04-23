"""Executor callback delivery service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import or_, select

from executor.core.settings import get_settings
from executor.models.callback import ExecutorCallbackDelivery


class ExecutorCallbackService:
    """Create and dispatch callback deliveries to Kelly."""

    def __init__(self, db: Any, http_client: Any):
        self.db = db
        self.http_client = http_client

    async def schedule_callback(self, *, event: Any) -> ExecutorCallbackDelivery:
        delivery = ExecutorCallbackDelivery(
            event_id=str(event.event_id),
            callback_target=self._callback_target(),
            delivery_status="pending",
            attempt_count=0,
            request_payload=self._build_callback_payload(event),
            dead_lettered=False,
        )
        self.db.add(delivery)
        if hasattr(self.db, "flush"):
            await self.db.flush()
        return delivery

    async def dispatch_delivery(self, delivery: Any) -> Any:
        delivery.attempt_count = int(getattr(delivery, "attempt_count", 0) or 0) + 1
        delivery.last_attempt_at = datetime.now(UTC)
        try:
            response = await self.http_client.post(
                delivery.callback_target,
                headers=self._headers(),
                json=delivery.request_payload,
            )
            delivery.last_http_status = response.status_code
            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"callback failed with status {response.status_code}",
                    request=getattr(response, "request", None),
                    response=response,
                )
            response_payload = response.json()
            delivery.delivery_status = "delivered"
            delivery.response_payload = response_payload if isinstance(response_payload, dict) else None
            delivery.delivered_at = datetime.now(UTC)
            delivery.last_error_code = None
            delivery.last_error_message = None
            delivery.next_attempt_at = None
        except Exception as exc:
            settings = get_settings()
            delivery.last_error_code = "callback_delivery_failed"
            delivery.last_error_message = str(exc)
            if delivery.attempt_count >= settings.EXECUTOR_CALLBACK_MAX_ATTEMPTS:
                delivery.delivery_status = "dead_letter"
                delivery.dead_lettered = True
                delivery.next_attempt_at = None
            else:
                delivery.delivery_status = "failed"
                delivery.next_attempt_at = datetime.now(UTC) + timedelta(seconds=30)
                delivery.dead_lettered = False
        await self.db.commit()
        return delivery

    async def dispatch_pending_deliveries(self, *, limit: int = 20) -> dict[str, int]:
        now = datetime.now(UTC)
        result = await self.db.execute(
            select(ExecutorCallbackDelivery)
            .where(
                or_(
                    ExecutorCallbackDelivery.delivery_status == "pending",
                    ExecutorCallbackDelivery.delivery_status == "failed",
                ),
                or_(
                    ExecutorCallbackDelivery.next_attempt_at.is_(None),
                    ExecutorCallbackDelivery.next_attempt_at <= now,
                ),
            )
            .order_by(ExecutorCallbackDelivery.created_at.asc(), ExecutorCallbackDelivery.id.asc())
            .limit(limit)
        )
        deliveries = list(result.scalars().all())
        for delivery in deliveries:
            await self.dispatch_delivery(delivery)
        return {"processed": len(deliveries)}

    async def cleanup_dead_letters(self, *, older_than_seconds: int = 3600) -> dict[str, int]:
        now = datetime.now(UTC)
        result = await self.db.execute(
            select(ExecutorCallbackDelivery).where(
                ExecutorCallbackDelivery.dead_lettered.is_(True),
                ExecutorCallbackDelivery.updated_at <= now - timedelta(seconds=older_than_seconds),
            )
        )
        deliveries = list(result.scalars().all())
        for delivery in deliveries:
            if hasattr(self.db, "delete"):
                await self.db.delete(delivery)
        if deliveries:
            await self.db.commit()
        return {"deleted": len(deliveries)}

    @staticmethod
    def _build_callback_payload(event: Any) -> dict[str, Any]:
        return {
            "event_id": str(event.event_id),
            "idempotency_key": str(event.idempotency_key),
            "source": "executor",
            "request_id": str(event.event_id),
            "occurred_at": event.occurred_at.isoformat() if hasattr(event.occurred_at, "isoformat") else str(event.occurred_at),
            "user_id": int(event.user_id),
            "kelly_task_id": None if getattr(event, "kelly_task_id", None) is None else int(event.kelly_task_id),
            "execution_account_id": getattr(event, "execution_account_id", None),
            "execution_task_id": getattr(event, "execution_task_id", None),
            "event_type": str(event.event_type),
            "event_status": str(event.event_status),
            "payload": event.payload if isinstance(event.payload, dict) else {},
            "error": event.error if isinstance(event.error, dict) else None,
        }

    @staticmethod
    def _headers() -> dict[str, str]:
        settings = get_settings()
        callback_api_key = settings.KELLY_CALLBACK_API_KEY.strip()
        if not callback_api_key:
            raise ValueError("executor callback api key is unconfigured")
        return {
            "X-API-Key": callback_api_key,
        }

    @staticmethod
    def _callback_target() -> str:
        settings = get_settings()
        return f"{settings.KELLY_BASE_URL.rstrip('/')}/api/v1/kelly/internal/execution/events"
