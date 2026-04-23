"""Executor event read service."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask
from executor.schemas.event import ExecutorEventEnvelope, ExecutorEventListResponse
from executor.schemas.task import ExecutorTaskSummaryResponse


class ExecutorEventService:
    """Read executor task summary and event streams."""

    def __init__(self, db: AsyncSession, callback_service=None):
        self.db = db
        self.callback_service = callback_service

    async def append_event(self, payload: dict) -> ExecutorEvent:
        existing = await self._find_existing_event(payload)
        if existing is not None:
            return existing

        event = ExecutorEvent(
            event_id=str(payload["event_id"]),
            idempotency_key=str(payload["idempotency_key"]),
            user_id=int(payload["user_id"]),
            kelly_task_id=payload.get("kelly_task_id"),
            execution_account_id=payload.get("execution_account_id"),
            execution_task_id=str(payload["execution_task_id"]),
            event_type=str(payload["event_type"]),
            event_status=str(payload["event_status"]),
            occurred_at=self._coerce_datetime(payload["occurred_at"]),
            payload=payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
            error=payload.get("error") if isinstance(payload.get("error"), dict) else None,
        )
        self.db.add(event)

        task = await self._load_task(event.execution_task_id)
        if task is not None:
            task.last_event_id = event.event_id
            task.last_event_type = event.event_type
            task.last_event_at = event.occurred_at
            if event.error:
                task.last_error_code = event.error.get("error_code")
                task.last_error_message = event.error.get("error_message")

        await self.db.commit()
        await self.db.refresh(event)

        if self.callback_service is not None:
            await self.callback_service.schedule_callback(event=event)
            await self.db.commit()

        return event

    async def get_task_summary(self, execution_task_id: str) -> ExecutorTaskSummaryResponse:
        result = await self.db.execute(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
        )
        task = result.scalar_one_or_none()
        if task is None:
            return ExecutorTaskSummaryResponse(
                request_id=execution_task_id,
                execution_task_id=execution_task_id,
                execution_account_id="",
                execution_status="missing",
            )
        return ExecutorTaskSummaryResponse(
            request_id=execution_task_id,
            execution_task_id=task.execution_task_id,
            execution_account_id=task.execution_account_id,
            execution_status=task.execution_status,
            last_event_id=task.last_event_id,
            last_event_type=task.last_event_type,
            last_event_at=None if task.last_event_at is None else task.last_event_at.isoformat(),
            last_error_code=task.last_error_code,
            last_error_message=task.last_error_message,
        )

    async def get_task_events(
        self,
        execution_task_id: str,
        *,
        after_event_id: str | None = None,
        after_occurred_at: str | None = None,
        limit: int = 200,
        cursor: str | None = None,
    ) -> ExecutorEventListResponse:
        task = await self._load_task(execution_task_id)
        if task is None:
            return ExecutorEventListResponse(
                request_id=execution_task_id,
                execution_task_id=execution_task_id,
                items=[],
                next_cursor=None,
            )
        result = await self.db.execute(
            self._build_task_events_query(
                execution_task_id,
                after_event_id=after_event_id,
                after_occurred_at=after_occurred_at,
                limit=limit,
                cursor=cursor,
            )
        )
        events = list(result.scalars().all())

        next_cursor = None
        if len(events) > limit:
            next_cursor = events[limit - 1].event_id
        events = events[:limit]
        return ExecutorEventListResponse(
            request_id=execution_task_id,
            execution_task_id=execution_task_id,
            items=[
                ExecutorEventEnvelope(
                    event_id=event.event_id,
                    idempotency_key=event.idempotency_key,
                    occurred_at=event.occurred_at,
                    event_type=event.event_type,
                    event_status=event.event_status,
                    payload=event.payload if isinstance(event.payload, dict) else {},
                    error=event.error if isinstance(event.error, dict) else None,
                )
                for event in events
            ],
            next_cursor=next_cursor,
        )

    def _build_task_events_query(
        self,
        execution_task_id: str,
        *,
        after_event_id: str | None = None,
        after_occurred_at: str | None = None,
        limit: int,
        cursor: str | None = None,
    ):
        if cursor:
            after_event_id = cursor
            after_occurred_at = None

        stmt = (
            select(ExecutorEvent)
            .where(ExecutorEvent.execution_task_id == execution_task_id)
            .order_by(ExecutorEvent.occurred_at.asc(), ExecutorEvent.id.asc())
        )

        if after_event_id:
            return self._apply_after_event_id_filter(stmt, execution_task_id, after_event_id).limit(limit + 1)

        if after_occurred_at:
            threshold = self._coerce_datetime(after_occurred_at)
            stmt = stmt.where(ExecutorEvent.occurred_at > threshold)

        return stmt.limit(limit + 1)

    def _apply_after_event_id_filter(self, stmt, execution_task_id: str, after_event_id: str):
        # This helper is only used with a cursor row that already exists in the stream.
        return stmt.where(
            or_(
                ExecutorEvent.occurred_at > select(ExecutorEvent.occurred_at)
                .where(
                    ExecutorEvent.execution_task_id == execution_task_id,
                    ExecutorEvent.event_id == after_event_id,
                )
                .scalar_subquery(),
                and_(
                    ExecutorEvent.occurred_at
                    == select(ExecutorEvent.occurred_at)
                    .where(
                        ExecutorEvent.execution_task_id == execution_task_id,
                        ExecutorEvent.event_id == after_event_id,
                    )
                    .scalar_subquery(),
                    ExecutorEvent.id
                    > select(ExecutorEvent.id)
                    .where(
                        ExecutorEvent.execution_task_id == execution_task_id,
                        ExecutorEvent.event_id == after_event_id,
                    )
                    .scalar_subquery(),
                ),
            )
        )

    async def _find_existing_event(self, payload: dict) -> ExecutorEvent | None:
        result = await self.db.execute(
            select(ExecutorEvent).where(ExecutorEvent.event_id == str(payload["event_id"]))
        )
        return result.scalar_one_or_none()

    async def _load_task(self, execution_task_id: str) -> ExecutorTask | None:
        result = await self.db.execute(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _coerce_datetime(value) -> datetime:
        if isinstance(value, datetime):
            return value
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
