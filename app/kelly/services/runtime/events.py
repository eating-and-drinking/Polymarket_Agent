"""Runtime event helpers for Kelly copy task execution."""

from __future__ import annotations

from typing import Any

from app.kelly.services.wallet.wallet import KellyWalletService


class KellyRuntimeEventService:
    """Thin helper that records runtime events onto Kelly copy tasks."""

    def __init__(self, wallet_service: KellyWalletService | None = None):
        self.wallet_service = wallet_service or KellyWalletService()

    async def record(
        self,
        task_id: int,
        *,
        event_type: str,
        event_status: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.wallet_service.record_copy_task_event(
            task_id,
            event_type=event_type,
            event_status=event_status,
            payload=payload,
        )
