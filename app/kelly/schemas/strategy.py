"""Schemas for Kelly copy configuration settings."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class KellyCopyConfigResponse(BaseModel):
    copy_mode: str
    conviction_filter: str
    min_per_trade: float
    max_per_trade: float
    buy_cost_cap: float
    max_price_deviation: float
    price_range_min: float
    price_range_max: float
    copy_sell: bool
    auto_tpsl: bool
    no_auto_sell: bool
    authorization_period_days: int
    auto_renew_authorization: bool
    remind_before_authorization_expire: bool


class KellyCopyConfigUpdateRequest(BaseModel):
    copy_mode: str
    conviction_filter: str
    min_per_trade: float
    max_per_trade: float
    buy_cost_cap: float
    max_price_deviation: float
    price_range_min: float
    price_range_max: float
    copy_sell: bool
    auto_tpsl: bool
    no_auto_sell: bool
    authorization_period_days: int
    auto_renew_authorization: bool
    remind_before_authorization_expire: bool


class KellyCopyRuntimeSummaryResponse(BaseModel):
    active_task_id: int | None = None
    active_task_status: str | None = None
    target_type: str | None = None
    target_id: str | None = None
    config_source: str | None = None
    config_snapshot: dict[str, Any] | None = None
    last_event_type: str | None = None
    last_event_status: str | None = None
    last_event_payload: dict[str, Any] | None = None
    last_event_occurred_at: datetime | None = None
    updated_at: datetime | None = None


class KellyCopyConfigRecommendationResponse(BaseModel):
    recommended_config: KellyCopyConfigResponse
    rationale: list[str]


class KellyCopyTaskCreateRequest(BaseModel):
    target_type: str
    target_id: str
    config_source: str = "user_default"


class KellyCopyTaskCreateResponse(BaseModel):
    task_id: int
    task_status: str
    target_type: str
    target_id: str
    config_source: str
    config_snapshot: dict[str, Any]


class KellyCopyTaskLifecycleResponse(BaseModel):
    task_id: int
    task_status: str
    last_event_type: str | None = None
    last_event_status: str | None = None
    updated_at: datetime | None = None


class KellyCopyTaskEventResponse(BaseModel):
    id: int
    task_id: int
    event_type: str
    event_status: str
    payload: dict[str, Any]
    source_system: str | None = None
    source_event_id: str | None = None
    dedupe_key: str | None = None
    occurred_at: datetime
    created_at: datetime


class KellyCopyTaskEventsResponse(BaseModel):
    items: list[KellyCopyTaskEventResponse]


class KellyCopyTaskOrderRequest(BaseModel):
    polymarket_account_id: int = Field(gt=0)
    token_id: str = Field(min_length=1)
    price: float = Field(gt=0)
    size: float = Field(gt=0)
    side: Literal["BUY", "SELL"] = "BUY"
    market: str | None = None
    outcome: str | None = None
    source: str | None = None


class KellyCopyTaskOrderResponse(BaseModel):
    task_id: int
    accepted: bool
