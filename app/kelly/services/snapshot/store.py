"""Reusable Redis snapshot store for Kelly cached read models."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.core.redis_client import redis_client


class RedisSnapshotStore:
    RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""

    def __init__(self, *, key_prefix: str, event_channel: str, parts: list[str]) -> None:
        self.key_prefix = key_prefix
        self.event_channel = event_channel
        self.parts = parts
        self.lock_key = f"{key_prefix}:rebuild:lock"
        self.runtime_key = f"{key_prefix}:runtime"

    @staticmethod
    def utcnow() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def new_build_id() -> str:
        return str(uuid4())

    @property
    def available(self) -> bool:
        return redis_client.redis_client is not None

    def part_key(self, part: str) -> str:
        return f"{self.key_prefix}:{part}"

    def staging_part_key(self, build_id: str, part: str) -> str:
        return f"{self.key_prefix}:build:{build_id}:{part}"

    async def get_part(self, part: str) -> Any:
        return await redis_client.get(self.part_key(part))

    async def set_staging_part(self, build_id: str, part: str, value: Any) -> None:
        await redis_client.set(self.staging_part_key(build_id, part), value)

    async def get_runtime_state(self) -> dict[str, Any]:
        raw = await redis_client.hgetall(self.runtime_key)
        state: dict[str, Any] = {}
        for key, value in (raw or {}).items():
            if not isinstance(value, str):
                state[key] = value
                continue
            stripped = value.lstrip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    state[key] = json.loads(value)
                    continue
                except json.JSONDecodeError:
                    pass
            if value in {"true", "false"}:
                state[key] = value == "true"
                continue
            state[key] = value
        return state

    async def patch_runtime_state(self, **fields: Any) -> None:
        if not fields:
            return
        normalized = {
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
            for key, value in fields.items()
            if value is not None
        }
        if not normalized:
            return
        await redis_client.hset(self.runtime_key, normalized)

    async def mark_build_started(self, *, build_id: str, parts: list[str], trigger: str) -> None:
        await self.patch_runtime_state(
            building="true",
            status="running",
            last_build_id=build_id,
            last_trigger=trigger,
            last_build_started_at=self.utcnow(),
            last_completed_parts=parts,
        )

    async def mark_build_succeeded(self, *, build_id: str, parts: list[str], counts: dict[str, int] | None = None) -> None:
        await self.patch_runtime_state(
            building="false",
            status="ready",
            circuit_state="closed",
            failure_count="0",
            last_error="",
            last_failure_at="",
            last_success_at=self.utcnow(),
            last_build_id=build_id,
            last_completed_parts=parts,
            last_item_counts=counts or {},
        )

    async def mark_build_failed(self, *, build_id: str, error: str, failure_count: int, circuit_state: str) -> None:
        await self.patch_runtime_state(
            building="false",
            status="error",
            circuit_state=circuit_state,
            failure_count=str(failure_count),
            last_error=error,
            last_failure_at=self.utcnow(),
            last_build_id=build_id,
        )

    async def publish_snapshot_updated(self, *, build_id: str, parts: list[str], counts: dict[str, int] | None = None) -> dict[str, Any]:
        event = {
            "event_id": str(uuid4()),
            "type": "snapshot_updated",
            "build_id": build_id,
            "parts": parts,
            "item_counts": counts or {},
            "published_at": self.utcnow(),
        }
        await redis_client.publish(self.event_channel, event)
        await self.patch_runtime_state(
            last_event_id=event["event_id"],
            last_event_at=event["published_at"],
        )
        return event

    async def acquire_lock(self, lock_value: str, *, ttl_seconds: int) -> bool:
        return bool(await redis_client.set(self.lock_key, lock_value, nx=True, ex=ttl_seconds))

    async def current_lock_value(self) -> str | None:
        value = await redis_client.get(self.lock_key)
        return value if isinstance(value, str) and value else None

    async def release_lock(self, lock_value: str) -> None:
        if redis_client.redis_client is None:
            return
        await redis_client.redis_client.eval(self.RELEASE_LOCK_LUA, 1, self.lock_key, lock_value)

    async def publish_staged_build(self, build_id: str, parts: list[str]) -> None:
        if redis_client.redis_client is None:
            raise RuntimeError("Redis client is not initialized")
        pipeline = redis_client.redis_client.pipeline(transaction=True)
        for part in parts:
            pipeline.rename(self.staging_part_key(build_id, part), self.part_key(part))
        await pipeline.execute()

    async def cleanup_staging_build(self, build_id: str, parts: list[str]) -> None:
        for part in parts:
            await redis_client.delete(self.staging_part_key(build_id, part))

    async def wait_for_part(self, part: str, *, timeout_seconds: float = 15.0, interval_seconds: float = 0.25) -> Any:
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while asyncio.get_running_loop().time() < deadline:
            value = await self.get_part(part)
            if value is not None:
                return value
            await asyncio.sleep(interval_seconds)
        return await self.get_part(part)

    async def parts_ready(self) -> bool:
        for part in self.parts:
            if not await redis_client.exists(self.part_key(part)):
                return False
        return True
