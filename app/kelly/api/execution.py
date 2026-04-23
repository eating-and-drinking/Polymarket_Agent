"""Internal Kelly execution callback endpoints."""

from __future__ import annotations

from typing import Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import settings
from app.kelly.schemas.execution import KellyExecutionEventAckResponse, KellyExecutionEventEnvelope


class KellyExecutionCallbackServiceProtocol(Protocol):
    async def handle_callback(
        self,
        *,
        envelope: dict,
        api_key_valid: bool,
        replay_mode: bool = False,
    ) -> dict: ...


_ImportedKellyExecutionCallbackService = None
try:
    from app.kelly.services.execution.callbacks import KellyExecutionCallbackService as _ImportedKellyExecutionCallbackService
except ImportError:
    _ImportedKellyExecutionCallbackService = None

router = APIRouter(prefix="/internal/execution", tags=["Kelly-Execution"])


async def get_execution_callback_service() -> KellyExecutionCallbackServiceProtocol:
    if _ImportedKellyExecutionCallbackService is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_execution_callback_service_unavailable",
        )
    return cast(KellyExecutionCallbackServiceProtocol, _ImportedKellyExecutionCallbackService())


@router.post("/events", response_model=KellyExecutionEventAckResponse)
async def receive_execution_event(
    payload: KellyExecutionEventEnvelope,
    request: Request,
    service: KellyExecutionCallbackServiceProtocol = Depends(get_execution_callback_service),
):
    expected_api_key = settings.KELLY_UK_CALLBACK_API_KEY.strip()
    if not expected_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="kelly_execution_callback_api_key_unconfigured",
        )

    api_key = request.headers.get("X-API-Key", "")
    if api_key != expected_api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_execution_callback_api_key")
    return await service.handle_callback(envelope=payload.model_dump(mode="json"), api_key_valid=True)
