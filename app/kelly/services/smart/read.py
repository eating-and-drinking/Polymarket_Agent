"""Read smart-wallet data from Redis with PostgreSQL rebuild fallback."""

from __future__ import annotations

import logging
from typing import Any

from app.kelly.services.smart.metrics import SmartMetricsService, SmartWindow
from app.kelly.services.smart.rebuild import SmartRebuildService
from app.kelly.services.smart.runtime import SmartRuntimeService, utc_now

logger = logging.getLogger(__name__)


class SmartReadService:
    EMPTY_SUMMARY = {
        "wallet_count": 0,
        "avg_win_rate": None,
        "avg_pnl_30d": None,
        "total_followers": None,
    }

    def __init__(self, metrics: SmartMetricsService, runtime: SmartRuntimeService) -> None:
        self.metrics = metrics
        self.runtime = runtime
        self.rebuild = SmartRebuildService(metrics, runtime)

    async def list_wallets(self, *, window: SmartWindow, limit: int = 50) -> list[dict[str, Any]]:
        try:
            if not self.runtime.available:
                return await self.metrics.list_wallets(window=window, limit=limit)

            wallets = await self.runtime.get_snapshot(window)
            if wallets is None:
                if await self.runtime.current_lock_value():
                    wallets = await self.runtime.wait_for_snapshot(window)
                else:
                    await self.rebuild.rebuild(trigger=f"cache_miss:{window}", windows=[window])
                    wallets = await self.runtime.wait_for_snapshot(window)
            if wallets is not None:
                await self.runtime.record_runtime(last_read_source="redis_snapshot", last_read_at=utc_now())
                return wallets[:limit]
        except Exception:
            logger.exception("Smart cache read failed, fallback to PostgreSQL")
        await self.runtime.record_runtime(last_read_source="postgresql", last_read_at=utc_now())
        return await self.metrics.list_wallets(window=window, limit=limit)

    async def get_summary(self) -> dict:
        try:
            if not self.runtime.available:
                return await self.metrics.get_summary()

            summary = await self.runtime.get_summary_part()
            if summary is None:
                if await self.runtime.current_lock_value():
                    summary = await self.runtime.wait_for_summary()
                else:
                    await self.rebuild.rebuild(trigger="cache_miss:summary")
                    summary = await self.runtime.wait_for_summary()
            if summary is not None:
                await self.runtime.record_runtime(last_read_source="redis_snapshot", last_read_at=utc_now())
                return summary
        except Exception:
            logger.exception("Smart summary cache read failed, fallback to PostgreSQL")
        await self.runtime.record_runtime(last_read_source="postgresql", last_read_at=utc_now())
        try:
            return await self.metrics.get_summary()
        except Exception:
            logger.exception("Smart summary PostgreSQL fallback failed")
            return self.EMPTY_SUMMARY
