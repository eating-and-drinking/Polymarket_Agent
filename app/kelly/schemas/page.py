"""Schemas for Kelly page and portfolio APIs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SmartWindow = Literal["1D", "7D", "30D"]


class RecommendedPrompt(BaseModel):
    id: str
    title: str
    prompt: str
    category: str


class SmartWallet(BaseModel):
    address: str
    alias: str
    smart_score: float | None = None
    total_pnl: float | None = None
    roi_30d: float | None = None
    win_rate: float | None = None
    avg_trade_volume: float | None = None
    window: SmartWindow = "1D"
    pnl_30d: float | None = None
    followers: int | None = None
    markets_traded: int | None = None
    risk_level: Literal["low", "medium", "high"] | None = None


class SmartSummary(BaseModel):
    wallet_count: int
    avg_win_rate: float | None = None
    avg_pnl_30d: float | None = None
    total_followers: int | None = None


class LeaderboardPosition(BaseModel):
    market_slug: str
    outcome: str
    side: Literal["buy", "sell"]
    size: float
    avg_price: float | None = None
    mark_price: float | None = None
    unrealized_pnl: float | None = None


class LeaderboardEntry(BaseModel):
    rank: int
    address: str
    alias: str
    window: SmartWindow = "1D"
    total_positions: int | None = None
    active_positions: int | None = None
    win_rate: float | None = None
    roi_30d: float | None = None
    total_pnl: float | None = None
    volume: float | None = None
    top_sectors: list[str] = Field(default_factory=list)
    followers: int | None = None
    aum: float | None = None
    risk_level: Literal["low", "medium", "high"] | None = None


class LeaderboardAddressDetail(LeaderboardEntry):
    positions: list[LeaderboardPosition]


class LeaderboardSummary(BaseModel):
    trader_count: int
    total_followers: int | None = None
    avg_win_rate: float | None = None
    avg_roi_30d: float | None = None
    avg_total_pnl: float | None = None


class WatchlistAlert(BaseModel):
    alert_id: str
    kind: str
    enabled: bool
    threshold: float | None = None


class WatchlistEntity(BaseModel):
    entity_id: str
    address: str
    alias: str
    source: str
    note: str | None = None
    alerts: list[WatchlistAlert]
    created_at: str


class WatchlistCreateRequest(BaseModel):
    address: str = Field(..., min_length=3)
    alias: str | None = Field(default=None, max_length=64)
    source: str = Field(default="manual", max_length=32)
    note: str | None = Field(default=None, max_length=200)


class WatchlistSearchResult(BaseModel):
    address: str
    alias: str
    source: str


class WatchlistSummary(BaseModel):
    entity_count: int
    with_alerts_count: int
    sources: list[str]


class WatchlistAlertCreateRequest(BaseModel):
    kind: str = Field(..., max_length=64)
    enabled: bool = True
    threshold: float | None = None


class WatchlistAlertUpdateRequest(BaseModel):
    kind: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    threshold: float | None = None


class PortfolioHistoryEvent(BaseModel):
    event_id: str
    kind: str
    message: str
    created_at: str


class PortfolioTask(BaseModel):
    task_id: str
    source_address: str
    source_alias: str
    status: Literal["running", "paused", "stopped"]
    allocation_mode: Literal["fixed_amount", "ratio"]
    allocation_value: float
    max_slippage_bps: int
    max_position_per_market: float
    copy_percentage: float
    enabled: bool
    notes: str | None = None
    created_at: str
    updated_at: str
    last_trade_at: str | None = None
    history: list[PortfolioHistoryEvent] = Field(default_factory=list)


class PortfolioTaskCreateRequest(BaseModel):
    source_address: str = Field(..., min_length=3)
    source_alias: str | None = Field(default=None, max_length=64)
    allocation_mode: Literal["fixed_amount", "ratio"] = "fixed_amount"
    allocation_value: float = Field(..., gt=0)
    max_slippage_bps: int = Field(default=150, ge=0, le=5000)
    max_position_per_market: float = Field(..., gt=0)
    copy_percentage: float = Field(default=1.0, gt=0, le=1.0)
    notes: str | None = Field(default=None, max_length=200)


class PortfolioTaskUpdateRequest(BaseModel):
    source_alias: str | None = Field(default=None, max_length=64)
    allocation_mode: Literal["fixed_amount", "ratio"] | None = None
    allocation_value: float | None = Field(default=None, gt=0)
    max_slippage_bps: int | None = Field(default=None, ge=0, le=5000)
    max_position_per_market: float | None = Field(default=None, gt=0)
    copy_percentage: float | None = Field(default=None, gt=0, le=1.0)
    notes: str | None = Field(default=None, max_length=200)


class PortfolioSummary(BaseModel):
    task_count: int
    running_count: int
    paused_count: int
    total_realized_pnl: float
    active_capital: float


class SettingsAssets(BaseModel):
    wallet_balance: float
    available_balance: float
    locked_balance: float
    running_task_count: int
    open_exposure: float


class GeneralSettings(BaseModel):
    language: str
    timezone: str
    currency: str
    auto_refresh_seconds: int


class GuardrailSettings(BaseModel):
    daily_loss_limit: float
    max_active_tasks: int
    max_single_market_exposure: float
    require_manual_approval: bool
    block_high_volatility_markets: bool


class CopySettings(BaseModel):
    default_allocation_mode: Literal["fixed_amount", "ratio"]
    default_allocation_value: float
    default_copy_percentage: float
    default_max_slippage_bps: int
    auto_pause_on_large_loss: bool


class TradeHistoryItem(BaseModel):
    trade_id: str
    task_id: str
    market_slug: str
    outcome: str
    side: Literal["buy", "sell"]
    amount: float
    status: str
    realized_pnl: float
    created_at: str


class TradeHistorySummary(BaseModel):
    trade_count: int
    filled_count: int
    total_realized_pnl: float
    win_count: int


class HomeResponse(BaseModel):
    recommended_prompts: list[RecommendedPrompt]
    smart_summary: SmartSummary
    smart_wallets: list[SmartWallet]
    leaderboard_summary: LeaderboardSummary
    leaderboard: list[LeaderboardEntry]
    watchlist_summary: WatchlistSummary
    watchlist: list[WatchlistEntity]
    portfolio_summary: PortfolioSummary
    portfolio: list[PortfolioTask]

    model_config = ConfigDict(from_attributes=True)
