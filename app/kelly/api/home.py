"""Kelly home and discovery endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.kelly.schemas.page import (
    HomeResponse,
    LeaderboardEntry,
    LeaderboardSummary,
    RecommendedPrompt,
    SmartSummary,
    SmartWallet,
    SmartWindow,
)
from app.kelly.services.leaderboard.cache import LeaderboardCacheService
from app.kelly.services.polymarket import PolymarketReadService
from app.kelly.services.smart.cache import SmartCacheService

router = APIRouter(tags=["Kelly-首页"])


@router.get("/home", response_model=HomeResponse)
async def get_home(
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> HomeResponse:
    read_service = PolymarketReadService(db)
    smart_service = SmartCacheService(db)
    leaderboard_service = LeaderboardCacheService(db)
    return HomeResponse(
        recommended_prompts=[RecommendedPrompt(**item) for item in await read_service.list_recommended_prompts()],
        smart_summary=SmartSummary(**(await smart_service.get_smart_summary())),
        smart_wallets=[SmartWallet(**item) for item in await smart_service.list_smart_wallets(limit=6)],
        leaderboard_summary=LeaderboardSummary(**(await leaderboard_service.get_leaderboard_summary())),
        leaderboard=[LeaderboardEntry(**item) for item in await leaderboard_service.list_leaderboard(limit=10)],
        watchlist_summary={
            "entity_count": 0,
            "with_alerts_count": 0,
            "sources": [],
        },
        watchlist=[],
        portfolio_summary={
            "task_count": 0,
            "running_count": 0,
            "paused_count": 0,
            "total_realized_pnl": 0.0,
            "active_capital": 0.0,
        },
        portfolio=[],
    )


@router.get("/prompts/recommended", response_model=list[RecommendedPrompt])
async def get_recommended_prompts(
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> list[RecommendedPrompt]:
    service = PolymarketReadService(db)
    return [RecommendedPrompt(**item) for item in await service.list_recommended_prompts()]


@router.get("/smart", response_model=list[SmartWallet])
async def get_smart_wallets(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    window: SmartWindow = Query(default="1D"),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[SmartWallet]:
    service = SmartCacheService(db)
    return [SmartWallet(**item) for item in await service.list_smart_wallets(limit=limit, window=window)]


@router.get("/smart/summary", response_model=SmartSummary)
async def get_smart_summary(
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SmartSummary:
    service = SmartCacheService(db)
    return SmartSummary(**(await service.get_smart_summary()))
