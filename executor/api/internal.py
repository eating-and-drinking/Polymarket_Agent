"""Executor internal control-plane endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from executor.core.database import AsyncSessionLocal
from executor.core.settings import get_settings
from executor.errors import ExecutorTaskConflictError, ExecutorTaskNotFoundError
from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.runtime.manager import ExecutorRuntimeManager
from executor.schemas.account import ExecutorAccountSyncRequest, ExecutorAccountSyncResponse
from executor.schemas.event import ExecutorEventListResponse
from executor.schemas.order import ExecutorOrderSubmitRequest, ExecutorOrderSubmitResponse
from executor.schemas.task import (
    ExecutorTaskCommandRequest,
    ExecutorTaskCommandResponse,
    ExecutorTaskDecommissionRequest,
    ExecutorTaskSummaryResponse,
    ExecutorTaskSyncRequest,
    ExecutorTaskSyncResponse,
)
from executor.services.account_service import ExecutorAccountService
from executor.services.callback_service import ExecutorCallbackService
from executor.services.command_service import ExecutorCommandService
from executor.services.event_service import ExecutorEventService
from executor.services.task_service import ExecutorTaskService

router = APIRouter(prefix="/internal/execution", tags=["Executor-Internal"])


def _verify_internal_api_key(x_api_key: str | None) -> None:
    settings = get_settings()
    expected_api_key = settings.EXECUTOR_INTERNAL_API_KEY.strip()
    if not expected_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="executor_internal_api_key_unconfigured",
        )
    if x_api_key != expected_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_executor_internal_api_key",
        )


async def get_account_service() -> AsyncIterator[ExecutorAccountService]:
    async with AsyncSessionLocal() as session:
        yield ExecutorAccountService(db=session)


async def get_task_service() -> AsyncIterator[ExecutorTaskService]:
    async with AsyncSessionLocal() as session:
        yield ExecutorTaskService(db=session)


async def get_command_service() -> AsyncIterator[ExecutorCommandService]:
    async with AsyncSessionLocal() as session:
        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            callback_service = ExecutorCallbackService(db=session, http_client=client)
            event_service = ExecutorEventService(db=session, callback_service=callback_service)
            yield ExecutorCommandService(
                db=session,
                event_service=event_service,
                runtime_manager=ExecutorRuntimeManager(db=session),
                provider=ExecutorPolymarketProvider(),
            )


async def get_event_service() -> AsyncIterator[ExecutorEventService]:
    async with AsyncSessionLocal() as session:
        yield ExecutorEventService(db=session)


@router.post("/accounts/sync", response_model=ExecutorAccountSyncResponse)
async def sync_execution_account(
    payload: ExecutorAccountSyncRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorAccountService = Depends(get_account_service),
):
    _verify_internal_api_key(x_api_key)
    return await service.sync_account(payload)


@router.post("/tasks/sync", response_model=ExecutorTaskSyncResponse)
async def sync_execution_task(
    payload: ExecutorTaskSyncRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorTaskService = Depends(get_task_service),
):
    _verify_internal_api_key(x_api_key)
    return await service.sync_task(payload)


@router.post("/tasks/{execution_task_id}/commands/start", response_model=ExecutorTaskCommandResponse)
async def start_execution_task(
    execution_task_id: str,
    payload: ExecutorTaskCommandRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorCommandService = Depends(get_command_service),
):
    _verify_internal_api_key(x_api_key)
    try:
        return await service.start_task(execution_task_id, payload)
    except ExecutorTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExecutorTaskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/tasks/{execution_task_id}/commands/stop", response_model=ExecutorTaskCommandResponse)
async def stop_execution_task(
    execution_task_id: str,
    payload: ExecutorTaskCommandRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorCommandService = Depends(get_command_service),
):
    _verify_internal_api_key(x_api_key)
    try:
        return await service.stop_task(execution_task_id, payload)
    except ExecutorTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExecutorTaskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/tasks/{execution_task_id}/commands/decommission", response_model=ExecutorTaskCommandResponse)
async def decommission_execution_task(
    execution_task_id: str,
    payload: ExecutorTaskDecommissionRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorCommandService = Depends(get_command_service),
):
    _verify_internal_api_key(x_api_key)
    try:
        return await service.decommission_task(execution_task_id, payload)
    except ExecutorTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExecutorTaskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/tasks/{execution_task_id}/orders", response_model=ExecutorOrderSubmitResponse)
async def submit_execution_order(
    execution_task_id: str,
    payload: ExecutorOrderSubmitRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorCommandService = Depends(get_command_service),
):
    _verify_internal_api_key(x_api_key)
    try:
        return await service.submit_order(execution_task_id, payload)
    except ExecutorTaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExecutorTaskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/tasks/{execution_task_id}", response_model=ExecutorTaskSummaryResponse)
async def get_execution_task(
    execution_task_id: str,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    service: ExecutorEventService = Depends(get_event_service),
):
    _verify_internal_api_key(x_api_key)
    payload = await service.get_task_summary(execution_task_id)
    execution_status = payload.get("execution_status") if isinstance(payload, dict) else payload.execution_status
    if execution_status == "missing":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="execution_task_not_found")
    return payload


@router.get("/tasks/{execution_task_id}/events", response_model=ExecutorEventListResponse)
async def get_execution_task_events(
    execution_task_id: str,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    after_event_id: str | None = Query(default=None),
    after_occurred_at: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    cursor: str | None = Query(default=None),
    service: ExecutorEventService = Depends(get_event_service),
):
    _verify_internal_api_key(x_api_key)
    summary = await service.get_task_summary(execution_task_id)
    execution_status = summary.get("execution_status") if isinstance(summary, dict) else summary.execution_status
    if execution_status == "missing":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="execution_task_not_found")
    payload = await service.get_task_events(
        execution_task_id,
        after_event_id=after_event_id,
        after_occurred_at=after_occurred_at,
        limit=limit,
        cursor=cursor,
    )
    return payload
