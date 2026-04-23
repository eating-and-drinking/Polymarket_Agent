"""Executor task and command schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ExecutorTaskSyncRequest(BaseModel):
    idempotency_key: str
    user_id: int
    kelly_task_id: int
    execution_account_id: str
    target_type: str
    target_id: str
    task_status: str
    config_snapshot: dict[str, Any]


class ExecutorTaskSyncResponse(BaseModel):
    request_id: str
    execution_task_id: str
    execution_status: str
    idempotent_replay: bool = False


class ExecutorTaskCommandRequest(BaseModel):
    idempotency_key: str
    user_id: int
    kelly_task_id: int


class ExecutorTaskDecommissionRequest(BaseModel):
    idempotency_key: str
    user_id: int
    kelly_task_id: int
    close_positions_requested: bool = False


class ExecutorTaskCommandResponse(BaseModel):
    request_id: str
    execution_task_id: str
    execution_status: str
    accepted: bool
    idempotent_replay: bool = False


class ExecutorTaskSummaryResponse(BaseModel):
    request_id: str
    execution_task_id: str
    execution_account_id: str
    execution_status: str
    last_event_id: str | None = None
    last_event_type: str | None = None
    last_event_at: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
