"""Smart wallet snapshot runtime and Redis part helpers."""

from __future__ import annotations

from datetime import UTC, datetime

from typing import Any

from app.kelly.services.smart.metrics import SMART_WINDOWS, SmartWindow
from app.kelly.services.snapshot.store import RedisSnapshotStore


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class SmartRuntimeService:
    KEY_PREFIX = "kelly:v1:smart"
    EVENT_CHANNEL = "kelly:v1:events:smart_snapshot_updated"
    SUMMARY_PART = "summary"
    LOCK_TTL_SECONDS = 15 * 60

    def __init__(self) -> None:
        self.store = RedisSnapshotStore(
            key_prefix=self.KEY_PREFIX,
            event_channel=self.EVENT_CHANNEL,
            parts=self.parts(),
        )

    @classmethod
    def snapshot_part(cls, window: SmartWindow) -> str:
        return f"{window}:data"

    @classmethod
    def parts(cls) -> list[str]:
        return [cls.snapshot_part(window) for window in SMART_WINDOWS] + [cls.SUMMARY_PART]

    @property
    def available(self) -> bool:
        return self.store.available

    @property
    def summary_key(self) -> str:
        return self.store.part_key(self.SUMMARY_PART)

    @property
    def entries_key(self) -> str:
        return self.store.part_key(self.snapshot_part("1D"))

    def snapshot_key(self, window: SmartWindow) -> str:
        return self.store.part_key(self.snapshot_part(window))

    async def get_runtime(self) -> dict:
        raw = await self.store.get_runtime_state()
        has_entries = False
        for window in SMART_WINDOWS:
            if await self.safe_exists(self.snapshot_key(window)):
                has_entries = True
                break
        has_summary = bool(await self.safe_exists(self.summary_key))
        return {
            "snapshot": "smart",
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

    async def get_snapshot(self, window: SmartWindow) -> list[dict[str, Any]] | None:
        value = await self.store.get_part(self.snapshot_part(window))
        return value if isinstance(value, list) else None

    async def set_staging_snapshot(self, build_id: str, window: SmartWindow, wallets: list[dict[str, Any]]) -> None:
        await self.store.set_staging_part(build_id, self.snapshot_part(window), wallets)

    async def get_summary_part(self) -> dict[str, Any] | None:
        value = await self.store.get_part(self.SUMMARY_PART)
        return value if isinstance(value, dict) else None

    async def set_staging_summary(self, build_id: str, summary: dict[str, Any]) -> None:
        await self.store.set_staging_part(build_id, self.SUMMARY_PART, summary)

    async def mark_build_started(self, *, build_id: str, windows: list[SmartWindow], trigger: str) -> None:
        await self.store.mark_build_started(
            build_id=build_id,
            parts=[self.snapshot_part(window) for window in windows] + [self.SUMMARY_PART],
            trigger=trigger,
        )

    async def mark_build_succeeded(self, *, build_id: str, windows: list[SmartWindow], wallet_counts: dict[str, int]) -> None:
        part_counts = {self.snapshot_part(window): count for window, count in wallet_counts.items()}
        part_counts[self.SUMMARY_PART] = 1
        await self.store.mark_build_succeeded(
            build_id=build_id,
            parts=[self.snapshot_part(window) for window in windows] + [self.SUMMARY_PART],
            counts=part_counts,
        )
        await self.store.patch_runtime_state(last_completed_windows=windows, last_wallet_counts=wallet_counts)

    async def mark_build_failed(self, *, build_id: str, error: str, failure_count: int, circuit_state: str) -> None:
        await self.store.mark_build_failed(
            build_id=build_id,
            error=error,
            failure_count=failure_count,
            circuit_state=circuit_state,
        )

    async def acquire_lock(self, lock_value: str, *, ttl_seconds: int) -> bool:
        return await self.store.acquire_lock(lock_value, ttl_seconds=ttl_seconds)

    async def current_lock_value(self) -> str | None:
        return await self.store.current_lock_value()

    async def release_lock(self, lock_value: str) -> None:
        await self.store.release_lock(lock_value)

    async def publish_staged_build(self, build_id: str, windows: list[SmartWindow]) -> None:
        await self.store.publish_staged_build(build_id, [self.snapshot_part(window) for window in windows] + [self.SUMMARY_PART])

    async def cleanup_staging_build(self, build_id: str, windows: list[SmartWindow]) -> None:
        await self.store.cleanup_staging_build(build_id, [self.snapshot_part(window) for window in windows] + [self.SUMMARY_PART])

    async def wait_for_snapshot(self, window: SmartWindow, *, timeout_seconds: float = 15.0, interval_seconds: float = 0.25) -> list[dict[str, Any]] | None:
        value = await self.store.wait_for_part(self.snapshot_part(window), timeout_seconds=timeout_seconds, interval_seconds=interval_seconds)
        return value if isinstance(value, list) else None

    async def wait_for_summary(self, *, timeout_seconds: float = 15.0, interval_seconds: float = 0.25) -> dict[str, Any] | None:
        value = await self.store.wait_for_part(self.SUMMARY_PART, timeout_seconds=timeout_seconds, interval_seconds=interval_seconds)
        return value if isinstance(value, dict) else None

    async def safe_get(self, key: str):
        part = key.removeprefix(f"{self.KEY_PREFIX}:")
        return await self.store.get_part(part)

    async def safe_set(self, key: str, value, *, ex: int | None = None, nx: bool = False):
        del ex, nx
        await self.store.patch_runtime_state(**{key: value})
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
