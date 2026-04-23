"""Smart wallet service composition root."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis_client import ensure_redis
from app.kelly.services.smart.metrics import SmartMetricsService
from app.kelly.services.smart.read import SmartReadService
from app.kelly.services.smart.rebuild import SmartRebuildService
from app.kelly.services.smart.runtime import SmartRuntimeService
from app.kelly.services.smart.metrics import SmartWindow


class SmartCacheService:
    """Compose Smart metrics, read, rebuild, and runtime helpers."""

    def __init__(self, db: AsyncSession) -> None:
        metrics = SmartMetricsService(db)
        runtime = SmartRuntimeService()
        self.read_service = SmartReadService(metrics, runtime)
        self.rebuild_service = SmartRebuildService(metrics, runtime)
        self.runtime_service = runtime

    @property
    def entries_key(self) -> str:
        return self.runtime_service.entries_key

    @property
    def summary_key(self) -> str:
        return self.runtime_service.summary_key

    async def list_smart_wallets(self, *, window: SmartWindow = "1D", limit: int = 50) -> list[dict]:
        await ensure_redis()
        return await self.read_service.list_wallets(window=window, limit=limit)

    async def get_smart_summary(self) -> dict:
        await ensure_redis()
        return await self.read_service.get_summary()

    async def get_runtime(self) -> dict:
        await ensure_redis()
        return await self.runtime_service.get_runtime()

    async def rebuild(
        self,
        *,
        trigger: str = "manual",
        windows: list[SmartWindow] | None = None,
        limit: int | None = None,
    ) -> dict | None:
        del limit
        await ensure_redis()
        return await self.rebuild_service.rebuild(trigger=trigger, windows=windows)
