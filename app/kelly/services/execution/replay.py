"""Replay helpers for Kelly copy task auditing."""

from __future__ import annotations

from typing import Any

from app.kelly.services.runtime.events import KellyRuntimeEventService


class KellyReplayAuditService:
    """Record replay events against a Kelly copy task."""

    def __init__(self, event_service: KellyRuntimeEventService | None = None):
        self.event_service = event_service or KellyRuntimeEventService()

    async def record_replay_completed(
        self,
        task_id: int,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.event_service.record(
            task_id,
            event_type="copy_trade.replayed",
            event_status="completed",
            payload=payload,
        )
