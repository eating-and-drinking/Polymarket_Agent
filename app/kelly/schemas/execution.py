"""Schemas for Kelly internal execution callbacks."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class KellyExecutionEventEnvelope(BaseModel):
    """Unified UK -> Kelly execution event envelope."""

    model_config = ConfigDict(extra="ignore")

    event_id: str
    idempotency_key: str
    source: str = "uk_execution_service"
    request_id: str | None = None
    occurred_at: datetime
    user_id: int
    kelly_task_id: int | None = None
    execution_account_id: str | None = None
    execution_task_id: str | None = None
    event_type: str
    event_status: str
    payload: dict[str, Any] = {}
    error: dict[str, Any] | None = None


class KellyExecutionEventAckResponse(BaseModel):
    """Ack payload for internal execution event ingestion."""

    accepted: bool
    duplicate: bool = False
    request_id: str | None = None
