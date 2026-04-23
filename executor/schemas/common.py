"""Common executor API schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ExecutorErrorResponse(BaseModel):
    error_code: str
    error_message: str
    retryable: bool
    request_id: str | None = None


class ExecutorAckResponse(BaseModel):
    request_id: str
    accepted: bool
    idempotent_replay: bool = False


class ExecutorCursorResponse(BaseModel):
    request_id: str
    next_cursor: str | None = None
    items: list[dict[str, Any]]
