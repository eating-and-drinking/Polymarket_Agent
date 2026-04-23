"""Kelly leaderboard endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.kelly.schemas.page import (
    LeaderboardAddressDetail,
    LeaderboardEntry,
    LeaderboardPosition,
    LeaderboardSummary,
    SmartWindow,
)
from app.kelly.services.leaderboard.cache import LeaderboardCacheService
from app.kelly.services.polymarket import PolymarketReadService

router = APIRouter(prefix="/leaderboard", tags=["Kelly-Leaderboard"])


@router.get("", response_model=list[LeaderboardEntry])
async def get_leaderboard(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    window: SmartWindow = Query(default="1D"),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[LeaderboardEntry]:
    service = LeaderboardCacheService(db)
    return [LeaderboardEntry(**item) for item in await service.list_leaderboard(window=window, limit=limit)]


@router.get("/summary", response_model=LeaderboardSummary)
async def get_leaderboard_summary(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    window: SmartWindow = Query(default="1D"),
) -> LeaderboardSummary:
    service = LeaderboardCacheService(db)
    return LeaderboardSummary(**(await service.get_leaderboard_summary(window=window)))


@router.get("/{address}", response_model=LeaderboardAddressDetail)
async def get_leaderboard_address(
    address: str,
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> LeaderboardAddressDetail:
    service = PolymarketReadService(db)
    item = await service.get_leaderboard_address(address)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="地址不存在")
    return LeaderboardAddressDetail(**item)


@router.get("/{address}/positions", response_model=list[LeaderboardPosition])
async def get_leaderboard_positions(
    address: str,
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> list[LeaderboardPosition]:
    service = PolymarketReadService(db)
    item = await service.get_leaderboard_address(address)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="地址不存在")
    return [LeaderboardPosition(**position) for position in await service.get_leaderboard_positions(address)]
