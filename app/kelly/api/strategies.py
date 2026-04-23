"""Kelly copy config API router."""

from __future__ import annotations

from typing import Any, Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user
from app.kelly.errors import KellyCopyTaskNotFoundError, KellyCopyTaskTransitionError
from app.kelly.schemas.strategy import (
    KellyCopyConfigResponse,
    KellyCopyConfigUpdateRequest,
    KellyCopyConfigRecommendationResponse,
    KellyCopyRuntimeSummaryResponse,
    KellyCopyTaskOrderRequest,
    KellyCopyTaskOrderResponse,
    KellyCopyTaskEventsResponse,
    KellyCopyTaskCreateRequest,
    KellyCopyTaskCreateResponse,
    KellyCopyTaskLifecycleResponse,
)


class KellyCopyConfigServiceProtocol(Protocol):
    async def get_copy_config_view(self, user_id: int) -> dict[str, Any]: ...
    async def update_copy_config(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def get_copy_runtime_view(self, user_id: int) -> dict[str, Any]: ...
    async def get_copy_config_recommendation_view(self, user_id: int) -> dict[str, Any]: ...
    async def create_copy_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def get_copy_task_events_view(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def start_copy_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def stop_copy_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def submit_copy_task_order(self, user_id: int, task_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...


_ImportedKellyWalletService: Any
try:
    from app.kelly.services.wallet.wallet import KellyWalletService as _ImportedKellyWalletService
except ImportError:
    _ImportedKellyWalletService = None

router = APIRouter(prefix="/strategies", tags=["Kelly-策略"])


async def get_copy_config_service() -> KellyCopyConfigServiceProtocol:
    if _ImportedKellyWalletService is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_copy_config_service_unavailable",
        )

    return cast(KellyCopyConfigServiceProtocol, _ImportedKellyWalletService())


def _raise_copy_task_http_error(exc: Exception) -> None:
    if isinstance(exc, KellyCopyTaskNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, KellyCopyTaskTransitionError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, ValueError) and "not found" in str(exc).lower():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise exc


@router.get("/copy-config", response_model=KellyCopyConfigResponse)
async def get_copy_config(
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.get_copy_config_view(int(current_user.id))


@router.put("/copy-config", response_model=KellyCopyConfigResponse)
async def update_copy_config(
    payload: KellyCopyConfigUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.update_copy_config(int(current_user.id), payload.model_dump())


@router.get("/copy-config/runtime", response_model=KellyCopyRuntimeSummaryResponse)
async def get_copy_runtime(
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.get_copy_runtime_view(int(current_user.id))


@router.get("/copy-config/recommendation", response_model=KellyCopyConfigRecommendationResponse)
async def get_copy_config_recommendation(
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.get_copy_config_recommendation_view(int(current_user.id))


@router.post("/copy-tasks", response_model=KellyCopyTaskCreateResponse)
async def create_copy_task(
    payload: KellyCopyTaskCreateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.create_copy_task(int(current_user.id), payload.model_dump())


@router.get("/copy-tasks/{task_id}/events", response_model=KellyCopyTaskEventsResponse)
async def get_copy_task_events(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    return await service.get_copy_task_events_view(int(current_user.id), task_id)


@router.post("/copy-tasks/{task_id}/start", response_model=KellyCopyTaskLifecycleResponse)
async def start_copy_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    try:
        return await service.start_copy_task(int(current_user.id), task_id)
    except Exception as exc:
        _raise_copy_task_http_error(exc)


@router.post("/copy-tasks/{task_id}/stop", response_model=KellyCopyTaskLifecycleResponse)
async def stop_copy_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    try:
        return await service.stop_copy_task(int(current_user.id), task_id)
    except Exception as exc:
        _raise_copy_task_http_error(exc)


@router.post("/copy-tasks/{task_id}/orders", response_model=KellyCopyTaskOrderResponse)
async def submit_copy_task_order(
    task_id: int,
    payload: KellyCopyTaskOrderRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    service: KellyCopyConfigServiceProtocol = Depends(get_copy_config_service),
):
    try:
        return await service.submit_copy_task_order(int(current_user.id), task_id, payload.model_dump())
    except Exception as exc:
        _raise_copy_task_http_error(exc)
