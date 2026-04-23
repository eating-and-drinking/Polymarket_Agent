"""Kelly notification API router."""

from __future__ import annotations

from typing import Any, Protocol, cast

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user
from app.kelly.schemas.notification import (
    KellyNotificationReadRequest,
    KellyNotificationReadResponse,
    KellyNotificationsListResponse,
    KellyNotificationsReadAllResponse,
    KellyNotificationsSummaryResponse,
)


class KellyNotificationServiceProtocol(Protocol):
    async def get_notification_summary_view(self, user_id: int, *, limit: int = 5) -> dict[str, Any]: ...
    async def get_notifications_view(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        notification_type: str | None = None,
        severity: str | None = None,
        is_read: bool | None = None,
    ) -> dict[str, Any]: ...
    async def mark_notification_read(
        self,
        user_id: int,
        notification_id: int,
        *,
        is_read: bool = True,
    ) -> dict[str, Any]: ...
    async def mark_all_notifications_read(self, user_id: int) -> dict[str, Any]: ...


_ImportedKellyNotificationService: Any
try:
    from app.kelly.services.notification.notification import (
        KellyNotificationService as _ImportedKellyNotificationService,
    )
except ImportError:
    _ImportedKellyNotificationService = None


router = APIRouter(prefix="/notifications", tags=["Kelly-Notifications"])


async def get_notification_service() -> KellyNotificationServiceProtocol:
    if _ImportedKellyNotificationService is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_notification_service_unavailable",
        )

    try:
        return cast(KellyNotificationServiceProtocol, _ImportedKellyNotificationService())
    except TypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_notification_service_unavailable",
        ) from exc


def _translate_notification_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, ValueError) and "not found" in str(exc).lower():
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_notification_service_unavailable",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="kelly_notification_api_error",
    )


@router.get("/summary", response_model=KellyNotificationsSummaryResponse)
async def get_notifications_summary(
    current_user: HLUser = Depends(get_current_hl_user),
    notification_service: KellyNotificationServiceProtocol = Depends(get_notification_service),
    limit: int = Query(5, ge=1, le=20),
):
    try:
        return await notification_service.get_notification_summary_view(int(current_user.id), limit=limit)
    except Exception as exc:
        raise _translate_notification_error(exc) from exc


@router.get("", response_model=KellyNotificationsListResponse)
async def get_notifications(
    current_user: HLUser = Depends(get_current_hl_user),
    notification_service: KellyNotificationServiceProtocol = Depends(get_notification_service),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    notification_type: str | None = Query(None, alias="type"),
    severity: str | None = Query(None),
    is_read: bool | None = Query(None),
):
    try:
        return await notification_service.get_notifications_view(
            int(current_user.id),
            page=page,
            page_size=page_size,
            notification_type=notification_type,
            severity=severity,
            is_read=is_read,
        )
    except Exception as exc:
        raise _translate_notification_error(exc) from exc


@router.patch("/{notification_id}/read", response_model=KellyNotificationReadResponse)
async def mark_notification_read(
    notification_id: int,
    current_user: HLUser = Depends(get_current_hl_user),
    notification_service: KellyNotificationServiceProtocol = Depends(get_notification_service),
    payload: KellyNotificationReadRequest | None = Body(default=None),
):
    try:
        is_read = True if payload is None else payload.is_read
        return await notification_service.mark_notification_read(
            int(current_user.id),
            notification_id,
            is_read=is_read,
        )
    except Exception as exc:
        raise _translate_notification_error(exc) from exc


@router.patch("/read-all", response_model=KellyNotificationsReadAllResponse)
async def mark_all_notifications_read(
    current_user: HLUser = Depends(get_current_hl_user),
    notification_service: KellyNotificationServiceProtocol = Depends(get_notification_service),
):
    try:
        return await notification_service.mark_all_notifications_read(int(current_user.id))
    except Exception as exc:
        raise _translate_notification_error(exc) from exc
