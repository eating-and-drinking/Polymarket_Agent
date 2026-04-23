"""Schemas for Kelly watchlist APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


FieldSupport = Literal["direct", "partial", "missing"]


class KellyWatchlistEntityResponse(BaseModel):
    proxy_wallet: str
    display_name: str
    ens_name: str | None = None
    user_name: str | None = None
    x_username: str | None = None
    profile_image: str | None = None
    verified_badge: bool = False


class KellyWatchlistSim100Response(BaseModel):
    value_usd: float | None = None
    return_pct: float | None = None
    period_days: int | None = None


class KellyWatchlistMetricsResponse(BaseModel):
    smart_score: float | None = None
    tags: list[str] = []
    roi_30d_pct: float | None = None
    pnl_change_30d: float | None = None
    total_pnl_all: float | None = None
    win_rate_pct: float | None = None
    trades_count: int | None = None
    sim_100: KellyWatchlistSim100Response | None = None
    recent_fill_count: int | None = None
    leaderboard_rank_all_pnl: int | None = None
    leaderboard_volume_all: float | None = None
    trades_truncated: bool | None = None
    last_seen_active_at: datetime | None = None


class KellyWatchlistFieldSupportResponse(BaseModel):
    smart_score: FieldSupport = "missing"
    tags: FieldSupport = "missing"
    roi_30d_pct: FieldSupport = "missing"
    pnl_change_30d: FieldSupport = "partial"
    total_pnl_all: FieldSupport = "direct"
    win_rate_pct: FieldSupport = "missing"
    trades_count: FieldSupport = "direct"
    sim_100: FieldSupport = "missing"


class KellyWatchlistAlertSummaryResponse(BaseModel):
    has_any_alert: bool = False
    enabled_alert_count: int = 0


class KellyWatchlistItemResponse(BaseModel):
    watchlist_item_id: int
    entity: KellyWatchlistEntityResponse
    metrics: KellyWatchlistMetricsResponse
    field_support: KellyWatchlistFieldSupportResponse
    alert_summary: KellyWatchlistAlertSummaryResponse
    actions: dict[str, bool] = {}


class KellyWatchlistSummaryResponse(BaseModel):
    tracked_entities_count: int
    supported_fields: dict[str, FieldSupport]


class KellyWatchlistListPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class KellyWatchlistListResponse(BaseModel):
    summary: dict[str, int]
    pagination: KellyWatchlistListPaginationResponse
    items: list[KellyWatchlistItemResponse]


class KellyWatchlistCreateRequest(BaseModel):
    proxy_wallet: str = Field(min_length=1)


class KellyWatchlistCreateResponse(BaseModel):
    watchlist_item_id: int
    proxy_wallet: str
    created: bool


class KellyWatchlistDeleteResponse(BaseModel):
    watchlist_item_id: int
    deleted: bool


class KellyWatchlistSearchItemResponse(BaseModel):
    entity: KellyWatchlistEntityResponse
    metrics: KellyWatchlistMetricsResponse
    field_support: KellyWatchlistFieldSupportResponse
    already_in_watchlist: bool = False


class KellyWatchlistSearchResponse(BaseModel):
    query: str
    supported_search_types: list[str]
    unsupported_search_types: list[str]
    items: list[KellyWatchlistSearchItemResponse]


class KellyWatchlistAlertRuleResponse(BaseModel):
    enabled: bool = False
    threshold_amount: float | None = None
    threshold_pct: float | None = None
    field_support: FieldSupport = "missing"


class KellyWatchlistAlertChannelResponse(BaseModel):
    enabled: bool = False
    field_support: FieldSupport = "missing"


class KellyWatchlistAlertTargetResponse(BaseModel):
    proxy_wallet: str
    display_name: str | None = None
    ens_name: str | None = None
    user_name: str | None = None
    x_username: str | None = None
    profile_image: str | None = None
    verified_badge: bool = False


class KellyWatchlistAlertsResponse(BaseModel):
    watchlist_item_id: int
    target: KellyWatchlistAlertTargetResponse
    alerts: dict[str, KellyWatchlistAlertRuleResponse]
    channels: dict[str, KellyWatchlistAlertChannelResponse]


class KellyWatchlistAlertRuleUpdateRequest(BaseModel):
    enabled: bool = False
    threshold_amount: float | None = None
    threshold_pct: float | None = None


class KellyWatchlistAlertChannelUpdateRequest(BaseModel):
    enabled: bool = False


class KellyWatchlistAlertsUpdateRequest(BaseModel):
    alerts: dict[str, KellyWatchlistAlertRuleUpdateRequest]
    channels: dict[str, KellyWatchlistAlertChannelUpdateRequest]


class KellyWatchlistAlertsUpdateResponse(BaseModel):
    watchlist_item_id: int
    saved: bool


class KellyWatchlistModelView(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class KellyWatchlistItemModelView(KellyWatchlistModelView):
    id: int
    user_id: int
    proxy_wallet: str
    source: str
    note: str | None = None
    created_at: datetime
    updated_at: datetime


class KellyWatchlistAlertRuleModelView(KellyWatchlistModelView):
    id: int
    watchlist_item_id: int
    alert_type: str
    enabled: bool
    threshold_json: dict[str, Any] | None = None
    channel_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime
