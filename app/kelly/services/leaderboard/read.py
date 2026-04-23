"""Read leaderboard data from Redis with PostgreSQL fallback."""

from __future__ import annotations

import logging

from app.kelly.services.leaderboard.metrics import LeaderboardMetricsService
from app.kelly.services.leaderboard.rebuild import LeaderboardRebuildService
from app.kelly.services.leaderboard.runtime import LeaderboardRuntimeService, utc_now
from app.kelly.services.smart.metrics import SmartWindow

logger = logging.getLogger(__name__)


class LeaderboardReadService:
    EMPTY_SUMMARY = {
        "trader_count": 0,
        "total_followers": None,
        "avg_win_rate": None,
        "avg_roi_30d": None,
        "avg_total_pnl": None,
    }

    def __init__(self, metrics: LeaderboardMetricsService, runtime: LeaderboardRuntimeService) -> None:
        self.metrics = metrics
        self.runtime = runtime
        self.rebuild = LeaderboardRebuildService(metrics, runtime)

    async def list_entries(self, *, window: SmartWindow, limit: int = 50) -> list[dict]:
        try:
            if not self.runtime.available:
                return await self.metrics.list_entries(window=window, limit=limit)
            entries = await self.runtime.get_entries(window)
            if entries is None:
                if await self.runtime.current_lock_value():
                    entries = await self.runtime.wait_for_entries(window)
                else:
                    await self.rebuild.rebuild(trigger=f"cache_miss:entries:{window}", windows=[window], limit=limit)
                    entries = await self.runtime.wait_for_entries(window)
            if entries is not None:
                await self.runtime.record_runtime(last_read_source="redis_snapshot", last_read_at=utc_now())
                return entries[:limit]
        except Exception:
            logger.exception("Leaderboard cache read failed, fallback to PostgreSQL")
        await self.runtime.record_runtime(last_read_source="postgresql", last_read_at=utc_now())
        return await self.metrics.list_entries(window=window, limit=limit)

    async def get_summary(self, *, window: SmartWindow) -> dict:
        try:
            if not self.runtime.available:
                return await self.metrics.get_summary(window=window)
            summary = await self.runtime.get_summary_part(window)
            if summary is None:
                if await self.runtime.current_lock_value():
                    summary = await self.runtime.wait_for_summary(window)
                else:
                    await self.rebuild.rebuild(trigger=f"cache_miss:summary:{window}", windows=[window])
                    summary = await self.runtime.wait_for_summary(window)
            if summary is not None:
                await self.runtime.record_runtime(last_read_source="redis_snapshot", last_read_at=utc_now())
                return summary
        except Exception:
            logger.exception("Leaderboard summary cache read failed, fallback to PostgreSQL")
        await self.runtime.record_runtime(last_read_source="postgresql", last_read_at=utc_now())
        try:
            return await self.metrics.get_summary(window=window)
        except Exception:
            logger.exception("Leaderboard summary PostgreSQL fallback failed")
            return self.EMPTY_SUMMARY
