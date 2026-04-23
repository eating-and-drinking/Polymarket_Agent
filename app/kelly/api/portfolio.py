"""Kelly portfolio API router."""

from __future__ import annotations

from typing import Any, Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user
from app.kelly.errors import KellyCopyTaskNotFoundError, KellyCopyTaskTransitionError
from app.kelly.schemas.portfolio import (
    KellyPortfolioEventsResponse,
    KellyPortfolioListResponse,
    KellyPortfolioSellPositionRequest,
    KellyPortfolioSellPositionResponse,
    KellyPortfolioSummaryResponse,
    KellyPortfolioTaskCreateRequest,
    KellyPortfolioTaskCreateResponse,
    KellyPortfolioTaskDeleteResponse,
    KellyPortfolioTaskHistoryResponse,
    KellyPortfolioTaskLifecycleResponse,
    KellyPortfolioTaskResponse,
    KellyPortfolioTaskUpdateRequest,
    KellyPortfolioTaskUpdateResponse,
)


class KellyPortfolioServiceProtocol(Protocol):
    async def get_portfolio_view(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        status: str = "all",
        window: str = "all",
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> dict[str, Any]: ...

    async def get_portfolio_summary_view(self, user_id: int) -> dict[str, Any]: ...
    async def get_portfolio_task_view(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def create_portfolio_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def update_portfolio_task(self, user_id: int, task_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def delete_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def pause_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def resume_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def restart_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def get_portfolio_task_history(self, user_id: int, task_id: int) -> dict[str, Any]: ...
    async def sell_portfolio_position(
        self,
        user_id: int,
        task_id: int,
        position_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...
    async def get_portfolio_events(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        window: str = "all",
    ) -> dict[str, Any]: ...


_ImportedKellyPortfolioService: Any
try:
    from app.kelly.services.portfolio.portfolio import KellyPortfolioService as _ImportedKellyPortfolioService
except ImportError:
    _ImportedKellyPortfolioService = None


router = APIRouter(prefix="/portfolio", tags=["Kelly-Portfolio"])


async def get_portfolio_service() -> KellyPortfolioServiceProtocol:
    if _ImportedKellyPortfolioService is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_portfolio_service_unavailable",
        )

    try:
        return cast(KellyPortfolioServiceProtocol, _ImportedKellyPortfolioService())
    except TypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_portfolio_service_unavailable",
        ) from exc


def _translate_portfolio_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, KellyCopyTaskNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, KellyCopyTaskTransitionError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValueError) and "not found" in str(exc).lower():
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_portfolio_service_unavailable",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="kelly_portfolio_api_error",
    )


@router.get("", response_model=KellyPortfolioListResponse)
async def get_portfolio(
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    status: str = Query("all"),
    window: str = Query("all"),
    sort_by: str = Query("created_at"),
    sort_order: str = Query("desc"),
):
    try:
        return await portfolio_service.get_portfolio_view(
            int(current_user.id),
            page=page,
            page_size=page_size,
            status=status,
            window=window,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.get("/summary", response_model=KellyPortfolioSummaryResponse)
async def get_portfolio_summary(
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.get_portfolio_summary_view(int(current_user.id))
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.get("/events", response_model=KellyPortfolioEventsResponse)
async def get_portfolio_events(
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    window: str = Query("all"),
):
    try:
        return await portfolio_service.get_portfolio_events(
            int(current_user.id),
            page=page,
            page_size=page_size,
            window=window,
        )
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.get("/{task_id}", response_model=KellyPortfolioTaskResponse)
async def get_portfolio_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.get_portfolio_task_view(int(current_user.id), task_id)
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.post("", response_model=KellyPortfolioTaskCreateResponse)
async def create_portfolio_task(
    payload: KellyPortfolioTaskCreateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.create_portfolio_task(int(current_user.id), payload.model_dump())
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.patch("/{task_id}", response_model=KellyPortfolioTaskUpdateResponse)
async def update_portfolio_task(
    task_id: int,
    payload: KellyPortfolioTaskUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.update_portfolio_task(int(current_user.id), task_id, payload.model_dump())
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.delete("/{task_id}", response_model=KellyPortfolioTaskDeleteResponse)
async def delete_portfolio_task(
    task_id: int,
    close_positions: bool = Query(False),
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.delete_portfolio_task(
            int(current_user.id),
            task_id,
            close_positions=close_positions,
        )
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.post("/{task_id}/pause", response_model=KellyPortfolioTaskLifecycleResponse)
async def pause_portfolio_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.pause_portfolio_task(int(current_user.id), task_id)
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.post("/{task_id}/resume", response_model=KellyPortfolioTaskLifecycleResponse)
async def resume_portfolio_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.resume_portfolio_task(int(current_user.id), task_id)
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.post("/{task_id}/restart", response_model=KellyPortfolioTaskLifecycleResponse)
async def restart_portfolio_task(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.restart_portfolio_task(int(current_user.id), task_id)
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.post("/{task_id}/positions/{position_id}/sell", response_model=KellyPortfolioSellPositionResponse)
async def sell_portfolio_position(
    task_id: int,
    position_id: int,
    payload: KellyPortfolioSellPositionRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.sell_portfolio_position(
            int(current_user.id),
            task_id,
            position_id,
            payload.model_dump(),
        )
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc


@router.get("/{task_id}/history", response_model=KellyPortfolioTaskHistoryResponse)
async def get_portfolio_task_history(
    task_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    portfolio_service: KellyPortfolioServiceProtocol = Depends(get_portfolio_service),
):
    try:
        return await portfolio_service.get_portfolio_task_history(int(current_user.id), task_id)
    except Exception as exc:
        raise _translate_portfolio_error(exc) from exc
