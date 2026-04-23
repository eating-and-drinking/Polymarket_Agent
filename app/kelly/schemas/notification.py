"""Schemas for Kelly notification APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class KellyNotificationItemResponse(BaseModel):
    id: int
    type: str
    severity: str
    title: str
    message: str
    is_read: bool
    read_at: datetime | None = None
    occurred_at: datetime
    created_at: datetime | None = None
    source_type: str
    source_id: str | None = None
    task_id: int | None = None
    entity_address: str | None = None
    market_slug: str | None = None
    amount_usdc: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class KellyNotificationsSummaryResponse(BaseModel):
    unread_count: int
    recent: list[KellyNotificationItemResponse]


class KellyNotificationsPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class KellyNotificationsListResponse(BaseModel):
    pagination: KellyNotificationsPaginationResponse
    items: list[KellyNotificationItemResponse]


class KellyNotificationReadRequest(BaseModel):
    is_read: bool = True


class KellyNotificationReadResponse(BaseModel):
    id: int
    is_read: bool
    read_at: datetime | None = None


class KellyNotificationsReadAllResponse(BaseModel):
    updated_count: int
