"""Executor event and replay schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ExecutorEventEnvelope(BaseModel):
    event_id: str
    idempotency_key: str
    occurred_at: datetime
    event_type: str
    event_status: str
    payload: dict[str, Any]
    error: dict[str, Any] | None = None


class ExecutorEventListResponse(BaseModel):
    request_id: str
    execution_task_id: str
    items: list[ExecutorEventEnvelope]
    next_cursor: str | None = None
