"""Reconcile submitted orders against real Polymarket order status."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from executor.models.account import ExecutorAccount
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask
from executor.provider.polymarket import ExecutorPolymarketProvider


class ExecutorOrderReconcileService:
    """Poll submitted orders and append execution events only after fill confirmation."""

    def __init__(self, db: AsyncSession, event_service, provider: ExecutorPolymarketProvider | None = None):
        self.db = db
        self.event_service = event_service
        self.provider = provider or ExecutorPolymarketProvider()

    async def reconcile_submitted_orders(self, *, limit: int = 20) -> dict[str, int]:
        reconciled = 0
        last_seen_occurred_at = None
        last_seen_id = None

        while True:
            submitted_events = await self._load_submitted_events_page(
                limit=limit,
                after_occurred_at=last_seen_occurred_at,
                after_id=last_seen_id,
            )
            if not submitted_events:
                break

            for submitted in submitted_events:
                payload = submitted.payload if isinstance(submitted.payload, dict) else {}
                order_id = str(payload.get("order_id") or "").strip()
                if not order_id:
                    continue
                if await self._has_confirmed_execution(submitted.execution_task_id, order_id):
                    continue
                task, account = await self._load_task_and_account(submitted.execution_task_id)
                if task is None or account is None:
                    continue
                detail = await self.provider.get_order(
                    submitted.execution_task_id,
                    order_id=order_id,
                    account_snapshot=account.account_snapshot,
                )
                if str(detail.get("status", "")).upper() != "MATCHED":
                    continue

                await self.event_service.append_event(
                    {
                        "event_id": f"{submitted.event_id}:matched",
                        "idempotency_key": f"{submitted.idempotency_key}:matched",
                        "user_id": submitted.user_id,
                        "kelly_task_id": submitted.kelly_task_id,
                        "execution_account_id": submitted.execution_account_id,
                        "execution_task_id": submitted.execution_task_id,
                        "event_type": "copy_trade.executed",
                        "event_status": "completed",
                        "occurred_at": datetime.now(UTC),
                        "payload": {
                            **payload,
                            "order_id": order_id,
                            "size_matched": detail.get("size_matched"),
                            "order_status": detail.get("status"),
                            "market": detail.get("market"),
                            "outcome": detail.get("outcome"),
                        },
                        "error": None,
                    }
                )
                reconciled += 1

            last_event = submitted_events[-1]
            last_seen_occurred_at = last_event.occurred_at
            last_seen_id = last_event.id

        return {"reconciled": reconciled}

    async def _load_submitted_events_page(
        self,
        *,
        limit: int,
        after_occurred_at: datetime | None,
        after_id: int | None,
    ) -> list[ExecutorEvent]:
        stmt = (
            select(ExecutorEvent)
            .where(ExecutorEvent.event_type == "copy_trade.submitted")
            .order_by(ExecutorEvent.occurred_at.asc(), ExecutorEvent.id.asc())
            .limit(limit)
        )
        if after_occurred_at is not None and after_id is not None:
            stmt = stmt.where(
                or_(
                    ExecutorEvent.occurred_at > after_occurred_at,
                    and_(
                        ExecutorEvent.occurred_at == after_occurred_at,
                        ExecutorEvent.id > after_id,
                    ),
                )
            )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def _has_confirmed_execution(self, execution_task_id: str, order_id: str) -> bool:
        result = await self.db.execute(
            select(ExecutorEvent).where(
                ExecutorEvent.execution_task_id == execution_task_id,
                ExecutorEvent.event_type == "copy_trade.executed",
            )
        )
        for event in result.scalars().all():
            payload = event.payload if isinstance(event.payload, dict) else {}
            if str(payload.get("order_id") or "") == order_id:
                return True
        return False

    async def _load_task_and_account(self, execution_task_id: str) -> tuple[ExecutorTask | None, ExecutorAccount | None]:
        task_result = await self.db.execute(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            return None, None
        account_result = await self.db.execute(
            select(ExecutorAccount).where(ExecutorAccount.execution_account_id == task.execution_account_id)
        )
        return task, account_result.scalar_one_or_none()
