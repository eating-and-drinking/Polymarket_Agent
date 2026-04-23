"""Schemas for Kelly portfolio APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


FieldSupport = Literal["direct", "partial", "missing"]


class KellyPortfolioTargetResponse(BaseModel):
    target_type: str
    target_id: str
    display_name: str | None = None
    ens_name: str | None = None
    avatar_url: str | None = None


class KellyPortfolioRecentActivityResponse(BaseModel):
    event_type: str | None = None
    event_status: str | None = None
    text: str | None = None
    occurred_at: datetime | None = None


class KellyPortfolioPositionResponse(BaseModel):
    position_id: int | None = None
    market_id: str | None = None
    condition_id: str | None = None
    token_id: str | None = None
    market_title: str | None = None
    market_slug: str | None = None
    event_slug: str | None = None
    category: str | None = None
    outcome: str | None = None
    side: str | None = None
    position_size: float | None = None
    avg_entry_price: float | None = None
    last_trade_price: float | None = None
    mark_price: float | None = None
    cost_basis_usdc: float | None = None
    position_value_usdc: float | None = None
    unrealized_pnl_usdc: float | None = None
    realized_pnl_usdc: float | None = None
    opened_at: datetime | None = None
    last_trade_at: datetime | None = None
    closed_at: datetime | None = None
    position_status: str | None = None
    valuation_source: str | None = None


class KellyPortfolioTaskTruthSnapshotResponse(BaseModel):
    position_value: float | None = None
    task_pnl: float | None = None
    open_positions_count: int | None = None
    source: str | None = None
    captured_at: datetime | None = None


class KellyPortfolioTaskMetricsResponse(BaseModel):
    position_value: float | None = None
    task_pnl: float | None = None
    roi_30d_pct: float | None = None
    win_rate_pct: float | None = None
    open_positions_count: int | None = None
    recent_activity: KellyPortfolioRecentActivityResponse | None = None


class KellyPortfolioTaskConfigResponse(BaseModel):
    copy_mode: str | None = None
    conviction_filter: str | None = None
    min_per_trade: float | None = None
    max_per_trade: float | None = None
    buy_cost_cap: float | None = None
    max_price_deviation: float | None = None
    price_range_min: float | None = None
    price_range_max: float | None = None
    copy_sell: bool | None = None
    auto_tpsl: bool | None = None
    no_auto_sell: bool | None = None


class KellyPortfolioTaskFieldSupportResponse(BaseModel):
    position_value: FieldSupport = "missing"
    task_pnl: FieldSupport = "missing"
    roi_30d_pct: FieldSupport = "missing"
    win_rate_pct: FieldSupport = "missing"
    open_positions_count: FieldSupport = "missing"
    recent_activity: FieldSupport = "partial"
    positions: FieldSupport = "missing"


class KellyPortfolioTaskResponse(BaseModel):
    task_id: int
    target: KellyPortfolioTargetResponse
    task_status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    metrics: KellyPortfolioTaskMetricsResponse
    config: KellyPortfolioTaskConfigResponse
    truth_snapshot: KellyPortfolioTaskTruthSnapshotResponse | None = None
    positions: list[KellyPortfolioPositionResponse] = []
    field_support: KellyPortfolioTaskFieldSupportResponse


class KellyPortfolioSummaryFieldSupportResponse(BaseModel):
    active_tasks_count: FieldSupport = "direct"
    paused_tasks_count: FieldSupport = "direct"
    allocated_capital: FieldSupport = "missing"
    unrealized_pnl: FieldSupport = "missing"
    positions: FieldSupport = "missing"
    usdc_balance: FieldSupport = "missing"
    account_value: FieldSupport = "missing"
    total_pnl: FieldSupport = "missing"


class KellyPortfolioSummaryResponse(BaseModel):
    active_tasks_count: int
    paused_tasks_count: int
    allocated_capital: float | None = None
    unrealized_pnl: float | None = None
    positions: float | None = None
    usdc_balance: float | None = None
    account_value: float | None = None
    total_pnl: float | None = None
    truth_snapshot_source: str | None = None
    truth_captured_at: datetime | None = None
    field_support: KellyPortfolioSummaryFieldSupportResponse


class KellyPortfolioPaginationResponse(BaseModel):
    page: int
    page_size: int
    total: int


class KellyPortfolioListResponse(BaseModel):
    summary: KellyPortfolioSummaryResponse
    pagination: KellyPortfolioPaginationResponse
    tasks: list[KellyPortfolioTaskResponse]


class KellyPortfolioTaskCreateRequest(BaseModel):
    target_type: str
    target_id: str
    config_source: str = "user_default"


class KellyPortfolioTaskCreateResponse(BaseModel):
    task_id: int
    task_status: str
    target_type: str
    target_id: str
    config_source: str
    config_snapshot: dict[str, Any]


class KellyPortfolioTaskUpdateRequest(BaseModel):
    config_snapshot: dict[str, Any]


class KellyPortfolioTaskUpdateResponse(BaseModel):
    task_id: int
    updated: bool
    config_snapshot: dict[str, Any]


class KellyPortfolioTaskDeleteResponse(BaseModel):
    task_id: int
    deleted: bool
    positions_closed: bool = False
    positions_close_submitted: bool = False
    positions_close_submission_count: int = 0
    field_support: dict[str, FieldSupport]


class KellyPortfolioSellPositionRequest(BaseModel):
    price: float | None = None
    size: float | None = None


class KellyPortfolioSellPositionResponse(BaseModel):
    task_id: int
    position_id: int
    submitted: bool
    order_id: str | None = None
    tx_hash: str | None = None
    field_support: dict[str, FieldSupport]


class KellyPortfolioTaskLifecycleResponse(BaseModel):
    task_id: int
    task_status: str
    last_event_type: str | None = None
    last_event_status: str | None = None
    updated_at: datetime | None = None


class KellyPortfolioHistoryItemResponse(BaseModel):
    id: int
    event_type: str
    event_status: str
    payload: dict[str, Any]
    created_at: datetime


class KellyPortfolioTaskHistoryResponse(BaseModel):
    task_id: int
    items: list[KellyPortfolioHistoryItemResponse]


class KellyPortfolioEventsResponse(BaseModel):
    pagination: KellyPortfolioPaginationResponse
    items: list[KellyPortfolioHistoryItemResponse]
