"""Schemas for Kelly runtime APIs."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class KellyRuntimeEventResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    received_at: str
    event_type: str
    source: str | None = None
    status: str | None = None
    payload: dict | None = None


class KellyRuntimeHeartbeatResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    heartbeat_id: str
    received_at: str
    source: str | None = None
    status: str | None = None
    payload: dict | None = None


class KellyRuntimeEventCreateRequest(BaseModel):
    event_type: str = Field(..., min_length=1, max_length=120)
    source: str | None = Field(default=None, max_length=120)
    status: str | None = Field(default=None, max_length=64)
    payload: dict | None = None


class KellyRuntimeHeartbeatCreateRequest(BaseModel):
    source: str | None = Field(default=None, max_length=120)
    status: str | None = Field(default=None, max_length=64)
    payload: dict | None = None


class KellyRuntimeOverviewResponse(BaseModel):
    events: list[KellyRuntimeEventResponse] = Field(default_factory=list)
    heartbeats: list[KellyRuntimeHeartbeatResponse] = Field(default_factory=list)
