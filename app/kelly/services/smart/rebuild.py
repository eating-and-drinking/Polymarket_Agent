"""Snapshot rebuild orchestration for Kelly smart wallets."""

from __future__ import annotations

import logging
from typing import Any

from app.kelly.services.smart.metrics import SMART_WINDOWS, SmartMetricsService, SmartWindow
from app.kelly.services.smart.runtime import SmartRuntimeService


class SmartRebuildService:
    LOCK_TTL_SECONDS = 15 * 60
    FAILURE_THRESHOLD = 5

    def __init__(self, metrics: SmartMetricsService, runtime: SmartRuntimeService) -> None:
        self.metrics = metrics
        self.runtime = runtime

    async def rebuild(self, *, trigger: str = "manual", windows: list[SmartWindow] | None = None) -> dict[str, Any] | None:
        return await self._rebuild(trigger=trigger, windows=windows, writeback_profiles=False)

    async def rebuild_and_writeback_profiles(
        self,
        *,
        trigger: str = "manual",
        windows: list[SmartWindow] | None = None,
    ) -> dict[str, Any] | None:
        return await self._rebuild(trigger=trigger, windows=windows, writeback_profiles=True)

    async def _rebuild(
        self,
        *,
        trigger: str,
        windows: list[SmartWindow] | None,
        writeback_profiles: bool,
    ) -> dict[str, Any] | None:
        selected_windows = windows or list(SMART_WINDOWS)
        build_id = self.runtime.store.new_build_id()
        lock_acquired = await self.runtime.acquire_lock(build_id, ttl_seconds=self.LOCK_TTL_SECONDS)
        if not lock_acquired:
            runtime = await self.runtime.get_runtime()
            runtime["message"] = "smart rebuild is already running"
            return runtime

        try:
            await self.runtime.mark_build_started(build_id=build_id, windows=selected_windows, trigger=trigger)
            snapshots: dict[str, list[dict[str, Any]]] = {}
            wallet_counts: dict[str, int] = {}
            for window in selected_windows:
                wallets = await self.metrics.list_wallets(window=window, limit=None)
                await self.runtime.set_staging_snapshot(build_id, window, wallets)
                snapshots[window] = wallets
                wallet_counts[window] = len(wallets)

            summary_source = snapshots.get("30D")
            summary = await self.metrics.get_summary(wallets_30d=summary_source)
            await self.runtime.set_staging_summary(build_id, summary)
            await self.runtime.publish_staged_build(build_id, selected_windows)
            if writeback_profiles:
                await self.metrics.sync_profile_metrics(snapshots)
            await self.runtime.mark_build_succeeded(build_id=build_id, windows=selected_windows, wallet_counts=wallet_counts)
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
