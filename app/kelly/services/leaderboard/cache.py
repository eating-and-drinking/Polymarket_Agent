"""Leaderboard service composition root."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis_client import ensure_redis
from app.kelly.services.leaderboard.metrics import LeaderboardMetricsService
from app.kelly.services.leaderboard.read import LeaderboardReadService
from app.kelly.services.leaderboard.rebuild import LeaderboardRebuildService
from app.kelly.services.leaderboard.runtime import LeaderboardRuntimeService
from app.kelly.services.smart.metrics import SmartWindow


class LeaderboardCacheService:
    """Compose Leaderboard metrics, read, rebuild, and runtime helpers."""

    def __init__(self, db: AsyncSession) -> None:
        metrics = LeaderboardMetricsService(db)
        runtime = LeaderboardRuntimeService()
        self.read_service = LeaderboardReadService(metrics, runtime)
        self.rebuild_service = LeaderboardRebuildService(metrics, runtime)
        self.runtime_service = runtime

    @property
    def entries_key(self) -> str:
        return self.runtime_service.entries_key

    @property
    def summary_key(self) -> str:
        return self.runtime_service.summary_key

    async def list_leaderboard(self, *, window: SmartWindow = "1D", limit: int = 50) -> list[dict]:
        await ensure_redis()
        return await self.read_service.list_entries(window=window, limit=limit)

    async def get_leaderboard_summary(self, *, window: SmartWindow = "1D") -> dict:
        await ensure_redis()
        return await self.read_service.get_summary(window=window)

    async def get_runtime(self) -> dict:
        await ensure_redis()
        return await self.runtime_service.get_runtime()

    async def rebuild(self, *, trigger: str = "manual", windows: list[SmartWindow] | None = None, limit: int = 50) -> dict | None:
        await ensure_redis()
        return await self.rebuild_service.rebuild(trigger=trigger, windows=windows, limit=limit)
