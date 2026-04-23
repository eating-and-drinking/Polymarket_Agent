"""Leaderboard snapshot runtime and Redis part helpers."""

from __future__ import annotations

from datetime import UTC, datetime

from typing import Any

from app.kelly.services.smart.metrics import SmartWindow
from app.kelly.services.snapshot.store import RedisSnapshotStore


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


LEADERBOARD_WINDOWS: tuple[SmartWindow, ...] = ("1D", "7D", "30D")


class LeaderboardRuntimeService:
    KEY_PREFIX = "kelly:v1:leaderboard"
    EVENT_CHANNEL = "kelly:v1:events:leaderboard_snapshot_updated"

    def __init__(self) -> None:
        self.store = RedisSnapshotStore(
            key_prefix=self.KEY_PREFIX,
            event_channel=self.EVENT_CHANNEL,
            parts=self.parts(),
        )

    @classmethod
    def entries_part(cls, window: SmartWindow) -> str:
        return f"{window}:entries"

    @classmethod
    def summary_part(cls, window: SmartWindow) -> str:
        return f"{window}:summary"

    @classmethod
    def parts(cls) -> list[str]:
        return [part for window in LEADERBOARD_WINDOWS for part in (cls.entries_part(window), cls.summary_part(window))]

    @property
    def entries_key(self) -> str:
        return self.store.part_key(self.entries_part("1D"))

    @property
    def summary_key(self) -> str:
        return self.store.part_key(self.summary_part("1D"))

    @property
    def available(self) -> bool:
        return self.store.available

    async def get_runtime(self) -> dict:
        raw = await self.store.get_runtime_state()
        has_entries = False
        for window in LEADERBOARD_WINDOWS:
            if await self.safe_exists(self.store.part_key(self.entries_part(window))):
                has_entries = True
                break

        has_summary = False
        for window in LEADERBOARD_WINDOWS:
            if await self.safe_exists(self.store.part_key(self.summary_part(window))):
                has_summary = True
                break
        return {
            "snapshot": "leaderboard",
            "redis_available": self.available,
            "building": bool(raw.get("building", False)),
            "entries_key": self.entries_key,
            "summary_key": self.summary_key,
            "has_entries_cache": has_entries,
            "has_summary_cache": has_summary,
            "last_build_id": raw.get("last_build_id"),
            "last_started_at": raw.get("last_build_started_at"),
            "last_completed_at": raw.get("last_success_at"),
            "last_error": raw.get("last_error") or None,
            "last_entry_count": _extract_primary_count(raw.get("last_item_counts")),
            "last_read_source": raw.get("last_read_source"),
            "last_read_at": raw.get("last_read_at"),
            "cache_state": _derive_cache_state(raw, has_entries, has_summary),
            "message": raw.get("message"),
        }

    async def record_runtime(self, **updates: Any) -> dict:
        await self.store.patch_runtime_state(**updates)
        return await self.get_runtime()

    async def publish_event(self, message: dict) -> None:
        await self.store.publish_snapshot_updated(
            build_id=message.get("build_id", ""),
            parts=message.get("parts", []),
            counts=message.get("item_counts", {}),
        )

    async def get_entries(self, window: SmartWindow) -> list[dict[str, Any]] | None:
        value = await self.store.get_part(self.entries_part(window))
        return value if isinstance(value, list) else None

    async def set_staging_entries(self, build_id: str, window: SmartWindow, entries: list[dict[str, Any]]) -> None:
        await self.store.set_staging_part(build_id, self.entries_part(window), entries)

    async def get_summary_part(self, window: SmartWindow) -> dict[str, Any] | None:
        value = await self.store.get_part(self.summary_part(window))
        return value if isinstance(value, dict) else None

    async def set_staging_summary(self, build_id: str, window: SmartWindow, summary: dict[str, Any]) -> None:
        await self.store.set_staging_part(build_id, self.summary_part(window), summary)

    async def mark_build_started(self, *, build_id: str, windows: list[SmartWindow], trigger: str) -> None:
        parts = [part for window in windows for part in (self.entries_part(window), self.summary_part(window))]
        await self.store.mark_build_started(build_id=build_id, parts=parts, trigger=trigger)

    async def mark_build_succeeded(self, *, build_id: str, windows: list[SmartWindow], entry_counts: dict[str, int]) -> None:
        parts = [part for window in windows for part in (self.entries_part(window), self.summary_part(window))]
        counts = {self.entries_part(window): entry_counts[window] for window in windows}
        counts.update({self.summary_part(window): 1 for window in windows})
        await self.store.mark_build_succeeded(build_id=build_id, parts=parts, counts=counts)
        await self.store.patch_runtime_state(last_completed_windows=windows, last_entry_counts=entry_counts)

    async def mark_build_failed(self, *, build_id: str, error: str, failure_count: int, circuit_state: str) -> None:
        await self.store.mark_build_failed(build_id=build_id, error=error, failure_count=failure_count, circuit_state=circuit_state)

    async def acquire_lock(self, lock_value: str, *, ttl_seconds: int) -> bool:
        return await self.store.acquire_lock(lock_value, ttl_seconds=ttl_seconds)

    async def current_lock_value(self) -> str | None:
        return await self.store.current_lock_value()

    async def release_lock(self, lock_value: str) -> None:
        await self.store.release_lock(lock_value)

    async def publish_staged_build(self, build_id: str, windows: list[SmartWindow]) -> None:
        await self.store.publish_staged_build(build_id, [part for window in windows for part in (self.entries_part(window), self.summary_part(window))])

    async def cleanup_staging_build(self, build_id: str, windows: list[SmartWindow]) -> None:
        await self.store.cleanup_staging_build(build_id, [part for window in windows for part in (self.entries_part(window), self.summary_part(window))])

    async def wait_for_entries(self, window: SmartWindow, *, timeout_seconds: float = 15.0, interval_seconds: float = 0.25) -> list[dict[str, Any]] | None:
        value = await self.store.wait_for_part(self.entries_part(window), timeout_seconds=timeout_seconds, interval_seconds=interval_seconds)
        return value if isinstance(value, list) else None

    async def wait_for_summary(self, window: SmartWindow, *, timeout_seconds: float = 15.0, interval_seconds: float = 0.25) -> dict[str, Any] | None:
        value = await self.store.wait_for_part(self.summary_part(window), timeout_seconds=timeout_seconds, interval_seconds=interval_seconds)
        return value if isinstance(value, dict) else None

    async def safe_get(self, key: str):
        return await self.store.get_part(key.removeprefix(f"{self.KEY_PREFIX}:"))

    async def safe_set(self, key: str, value, *, ex: int | None = None, nx: bool = False):
        del key, value, ex, nx
        return True

    async def safe_delete(self, key: str) -> None:
        del key
        return

    async def safe_exists(self, key: str) -> int:
        return int(await self.store.get_part(key.removeprefix(f"{self.KEY_PREFIX}:")) is not None)


def _extract_primary_count(counts: Any) -> int | None:
    if isinstance(counts, dict):
        for value in counts.values():
            if isinstance(value, int):
                return value
    return None


def _derive_cache_state(raw: dict[str, Any], has_entries: bool, has_summary: bool) -> str:
    if not has_entries and not has_summary:
        return "cold"
    if raw.get("status") == "running" or raw.get("building") is True:
        return "building"
    if raw.get("status") == "error":
        return "error"
    if raw.get("last_read_source") == "redis_snapshot":
        return "hit"
    if has_entries and has_summary:
        return "ready"
    return "miss"
