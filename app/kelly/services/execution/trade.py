"""Trade execution helpers for Kelly copy task auditing."""

from __future__ import annotations

from typing import Any

from app.kelly.services.runtime.events import KellyRuntimeEventService


class KellyTradeExecutionAuditService:
    """Record trade execution events against a Kelly copy task."""

    def __init__(self, event_service: KellyRuntimeEventService | None = None):
        self.event_service = event_service or KellyRuntimeEventService()

    async def record_trade_executed(
        self,
        task_id: int,
        *,
        order_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_payload = dict(payload or {})
        if order_id is not None:
            merged_payload["order_id"] = order_id
        return await self.event_service.record(
            task_id,
            event_type="copy_trade.executed",
            event_status="completed",
            payload=merged_payload,
        )

    async def record_trade_failed(
        self,
        task_id: int,
        *,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_payload = dict(payload or {})
        merged_payload["reason"] = reason
        return await self.event_service.record(
            task_id,
            event_type="copy_trade.failed",
            event_status="failed",
            payload=merged_payload,
        )
