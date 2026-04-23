"""Schemas for Kelly admin debug endpoints."""

from __future__ import annotations

from pydantic import BaseModel


class LeaderboardRuntimeResponse(BaseModel):
    snapshot: str
    redis_available: bool
    building: bool
    entries_key: str
    summary_key: str
    has_entries_cache: bool
    has_summary_cache: bool
    last_build_id: str | None = None
    last_started_at: str | None = None
    last_completed_at: str | None = None
    last_error: str | None = None
    last_entry_count: int | None = None
    last_read_source: str | None = None
    last_read_at: str | None = None
    cache_state: str | None = None
    message: str | None = None


class LeaderboardRebuildResponse(LeaderboardRuntimeResponse):
    pass


class SmartRuntimeResponse(BaseModel):
    snapshot: str
    redis_available: bool
    building: bool
    entries_key: str
    summary_key: str
    has_entries_cache: bool
    has_summary_cache: bool
    last_build_id: str | None = None
    last_started_at: str | None = None
    last_completed_at: str | None = None
    last_error: str | None = None
    last_entry_count: int | None = None
    last_read_source: str | None = None
    last_read_at: str | None = None
    cache_state: str | None = None
    message: str | None = None


class SmartRebuildResponse(SmartRuntimeResponse):
    pass
