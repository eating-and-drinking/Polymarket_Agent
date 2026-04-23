"""Kelly admin and debug endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.kelly.schemas.admin import (
    LeaderboardRebuildResponse,
    LeaderboardRuntimeResponse,
    SmartRebuildResponse,
    SmartRuntimeResponse,
)
from app.kelly.services.leaderboard.cache import LeaderboardCacheService
from app.kelly.services.smart.cache import SmartCacheService

router = APIRouter(prefix="/admin", tags=["Kelly-管理"])


@router.get("/leaderboard/runtime", response_model=LeaderboardRuntimeResponse)
async def get_leaderboard_runtime(
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> LeaderboardRuntimeResponse:
    service = LeaderboardCacheService(db)
    return LeaderboardRuntimeResponse(**(await service.get_runtime()))


@router.post("/leaderboard/rebuild", response_model=LeaderboardRebuildResponse)
async def rebuild_leaderboard(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    limit: int = Query(default=50, ge=1, le=500),
) -> LeaderboardRebuildResponse:
    service = LeaderboardCacheService(db)
    return LeaderboardRebuildResponse(**(await service.rebuild(limit=limit)))


@router.get("/smart/runtime", response_model=SmartRuntimeResponse)
async def get_smart_runtime(
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SmartRuntimeResponse:
    service = SmartCacheService(db)
    return SmartRuntimeResponse(**(await service.get_runtime()))


@router.post("/smart/rebuild", response_model=SmartRebuildResponse)
async def rebuild_smart(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    limit: int = Query(default=6, ge=1, le=100),
) -> SmartRebuildResponse:
    service = SmartCacheService(db)
    return SmartRebuildResponse(**(await service.rebuild(limit=limit)))
