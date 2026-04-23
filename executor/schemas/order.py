"""Executor order submit schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ExecutorOrderPayload(BaseModel):
    token_id: str
    side: str
    price: float
    size: float
    market_id: str | None = None
    condition_id: str | None = None
    outcome: str | None = None
    source: str | None = None
    market: str | None = None
    metadata: dict[str, Any] | None = None


class ExecutorOrderSubmitRequest(BaseModel):
    idempotency_key: str
    user_id: int
    kelly_task_id: int
    source: str
    order: ExecutorOrderPayload


class ExecutorOrderSubmitResponse(BaseModel):
    request_id: str
    execution_task_id: str
    accepted: bool
    execution_status: str
    idempotent_replay: bool = False
