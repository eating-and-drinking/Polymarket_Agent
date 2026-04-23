"""Kelly runtime APIs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.kelly.api.deps import get_store
from app.kelly.schemas.runtime import (
    KellyRuntimeEventCreateRequest,
    KellyRuntimeEventResponse,
    KellyRuntimeHeartbeatCreateRequest,
    KellyRuntimeHeartbeatResponse,
    KellyRuntimeOverviewResponse,
)
from app.kelly.services.store import KellyStore

router = APIRouter(prefix="/runtime", tags=["Kelly-运行时"])


@router.get("", response_model=KellyRuntimeOverviewResponse)
async def get_runtime_overview(
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyRuntimeOverviewResponse:
    return KellyRuntimeOverviewResponse(
        events=[KellyRuntimeEventResponse(**item) for item in kelly_store.list_runtime_events(limit=20)],
        heartbeats=[KellyRuntimeHeartbeatResponse(**item) for item in kelly_store.list_runtime_heartbeats(limit=20)],
    )


@router.post("/events", response_model=KellyRuntimeEventResponse, status_code=status.HTTP_201_CREATED)
async def create_runtime_event(
    payload: KellyRuntimeEventCreateRequest,
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyRuntimeEventResponse:
    event = kelly_store.append_runtime_event(payload.model_dump())
    return KellyRuntimeEventResponse(**event)


@router.post("/heartbeat", response_model=KellyRuntimeHeartbeatResponse, status_code=status.HTTP_201_CREATED)
async def create_runtime_heartbeat(
    payload: KellyRuntimeHeartbeatCreateRequest,
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyRuntimeHeartbeatResponse:
    heartbeat = kelly_store.append_runtime_heartbeat(payload.model_dump())
    return KellyRuntimeHeartbeatResponse(**heartbeat)
