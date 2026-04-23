"""Snapshot rebuild orchestration for Kelly leaderboard cache."""

from __future__ import annotations

import logging
from typing import Any

from app.kelly.services.leaderboard.metrics import LeaderboardMetricsService
from app.kelly.services.leaderboard.runtime import LeaderboardRuntimeService
from app.kelly.services.smart.metrics import SmartWindow


class LeaderboardRebuildService:
    LOCK_TTL_SECONDS = 15 * 60
    FAILURE_THRESHOLD = 5

    def __init__(self, metrics: LeaderboardMetricsService, runtime: LeaderboardRuntimeService) -> None:
        self.metrics = metrics
        self.runtime = runtime

    async def rebuild(self, *, trigger: str = "manual", windows: list[SmartWindow] | None = None, limit: int = 50) -> dict[str, Any] | None:
        return await self._rebuild(trigger=trigger, windows=windows, limit=limit, writeback_profiles=False)

    async def rebuild_and_writeback_profiles(
        self,
        *,
        trigger: str = "manual",
        windows: list[SmartWindow] | None = None,
        limit: int = 50,
    ) -> dict[str, Any] | None:
        return await self._rebuild(trigger=trigger, windows=windows, limit=limit, writeback_profiles=True)

    async def _rebuild(
        self,
        *,
        trigger: str,
        windows: list[SmartWindow] | None,
        limit: int,
        writeback_profiles: bool,
    ) -> dict[str, Any] | None:
        build_id = self.runtime.store.new_build_id()
        if not await self.runtime.acquire_lock(build_id, ttl_seconds=self.LOCK_TTL_SECONDS):
            runtime = await self.runtime.get_runtime()
            runtime["message"] = "leaderboard rebuild is already running"
            return runtime

        selected_windows = windows or ["1D", "7D", "30D"]
        try:
            await self.runtime.mark_build_started(build_id=build_id, windows=selected_windows, trigger=trigger)
            entry_counts: dict[str, int] = {}
            snapshots: dict[SmartWindow, list[dict[str, Any]]] = {}
            for window in selected_windows:
                entries = await self.metrics.list_entries(window=window, limit=None)
                summary = await self.metrics.get_summary(window=window, entries=entries)
                await self.runtime.set_staging_entries(build_id, window, entries)
                await self.runtime.set_staging_summary(build_id, window, summary)
                snapshots[window] = entries
                entry_counts[window] = len(entries)

            await self.runtime.publish_staged_build(build_id, selected_windows)
            if writeback_profiles:
                await self.metrics.sync_profile_metrics(snapshots)
            await self.runtime.mark_build_succeeded(build_id=build_id, windows=selected_windows, entry_counts=entry_counts)
            await self.runtime.store.patch_runtime_state(message=None)
            return await self.runtime.get_runtime()
        except Exception as exc:
            await self.runtime.cleanup_staging_build(build_id, selected_windows)
            runtime_state = await self.runtime.store.get_runtime_state()
            previous_failures = int(runtime_state.get("failure_count") or 0)
            failure_count = previous_failures + 1
            circuit_state = "open" if failure_count >= self.FAILURE_THRESHOLD else "closed"
            await self.runtime.mark_build_failed(
                build_id=build_id,
                error=str(exc),
                failure_count=failure_count,
                circuit_state=circuit_state,
            )
            raise
        finally:
            await self.runtime.release_lock(build_id)
