"""Smart wallet metrics sourced from Polymarket PostgreSQL tables/views."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

SmartWindow = Literal["1D", "7D", "30D"]

SMART_WINDOWS: tuple[SmartWindow, ...] = ("1D", "7D", "30D")

SMART_WINDOW_CONFIG: dict[SmartWindow, dict[str, str]] = {
    "1D": {
        "interval": "24 hours",
        "pnl_time_range": "1D",
        "activity_bucket": "hour",
    },
    "7D": {
        "interval": "7 days",
        "pnl_time_range": "1W",
        "activity_bucket": "day",
    },
    "30D": {
        "interval": "30 days",
        "pnl_time_range": "1M",
        "activity_bucket": "day",
    },
}


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _alias_from_row(row: Any) -> str:
    return row.user_name or row.x_username or row.proxy_wallet


def _risk_level(recent_fill_count: int | None) -> Literal["low", "medium", "high"] | None:
    if recent_fill_count is None:
        return None
    if recent_fill_count >= 20:
        return "high"
    if recent_fill_count >= 5:
        return "medium"
    return "low"


class SmartMetricsService:
    """Read smart-wallet source data from PostgreSQL and compute rankings."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_wallets(self, *, window: SmartWindow, limit: int | None = 6) -> list[dict[str, Any]]:
        config = SMART_WINDOW_CONFIG[window]
        interval = config["interval"]
        pnl_time_range = config["pnl_time_range"]
        activity_bucket = config["activity_bucket"]
        sql = text(
            f"""
            with window_points as (
                select
                    proxy_wallet,
                    point_at,
                    pnl_value
                from polymarket_latest_user_pnl_points_view
                where time_range = '{pnl_time_range}'
                  and point_at >= now() - interval '{interval}'
            ),
            window_pnl as (
                select distinct
                    proxy_wallet,
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at desc
                    ) -
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at asc
                    ) as total_pnl
                from window_points
            ),
            window_returns as (
                select
                    proxy_wallet,
                    case
                        when lag(pnl_value) over wallet_points is null then null
                        when abs(lag(pnl_value) over wallet_points) < 1e-9 then null
                        else (pnl_value - lag(pnl_value) over wallet_points)
                             / nullif(abs(lag(pnl_value) over wallet_points), 0)
                    end as return_rate
                from window_points
                window wallet_points as (
                    partition by proxy_wallet
                    order by point_at
                )
            ),
            window_return_stats as (
                select
                    proxy_wallet,
                    avg(case when return_rate > 0 then 1.0 else 0.0 end) as win_rate,
                    stddev_samp(return_rate) as consistency_std
                from window_returns
                where return_rate is not null
                group by proxy_wallet
            ),
            window_trade_stats as (
                select
                    proxy_wallet,
                    count(*) as trade_count,
                    sum(size * price) as total_volume,
                    avg(size * price) as avg_trade_volume,
                    count(distinct date_trunc('{activity_bucket}', trade_timestamp)) as active_periods,
                    count(distinct condition_id) as distinct_markets
                from polymarket_user_trades
                where trade_timestamp >= now() - interval '{interval}'
                group by proxy_wallet
            ),
            pnl_30d as (
                select distinct
                    proxy_wallet,
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at desc
                    ) -
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at asc
                    ) as pnl_30d
                from polymarket_latest_user_pnl_points_view
                where time_range = '1M'
            ),
            trade_stats_30d as (
                select
                    proxy_wallet,
                    sum(size * price) as total_volume_30d
                from polymarket_user_trades
                where trade_timestamp >= now() - interval '30 days'
                group by proxy_wallet
            )
            select
                lb.proxy_wallet,
                lb.user_name,
                lb.x_username,
                lb.recent_fill_count,
                window_pnl.total_pnl,
                window_return_stats.win_rate,
                window_return_stats.consistency_std,
                window_trade_stats.avg_trade_volume,
                window_trade_stats.total_volume,
                window_trade_stats.trade_count,
                window_trade_stats.active_periods,
                window_trade_stats.distinct_markets,
                pnl_30d.pnl_30d,
                case
                    when trade_stats_30d.total_volume_30d > 0 then pnl_30d.pnl_30d / trade_stats_30d.total_volume_30d
                    else null
                end as roi_30d
            from polymarket_current_profit_leaderboard_view lb
            left join window_pnl
                on window_pnl.proxy_wallet = lb.proxy_wallet
            left join window_return_stats
                on window_return_stats.proxy_wallet = lb.proxy_wallet
            left join window_trade_stats
                on window_trade_stats.proxy_wallet = lb.proxy_wallet
            left join pnl_30d
                on pnl_30d.proxy_wallet = lb.proxy_wallet
            left join trade_stats_30d
                on trade_stats_30d.proxy_wallet = lb.proxy_wallet
            where window_pnl.total_pnl is not null
               or window_trade_stats.trade_count is not null
            """
        )
        rows: Sequence[Any] = (await self.db.execute(sql)).fetchall()
        items = [self._build_wallet_item(row, window=window) for row in rows]
        self._apply_smart_scores(items)
        if limit is None:
            return items
        return items[:limit]

    async def get_summary(self, *, wallets_30d: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        wallets = wallets_30d if wallets_30d is not None else await self.list_wallets(window="30D", limit=None)
        win_rates = [item["win_rate"] for item in wallets if item["win_rate"] is not None]
        pnl_30d = [item["pnl_30d"] for item in wallets if item["pnl_30d"] is not None]
        return {
            "wallet_count": len(wallets),
            "avg_win_rate": round(sum(win_rates) / len(win_rates), 4) if win_rates else None,
            "avg_pnl_30d": round(sum(pnl_30d) / len(pnl_30d), 4) if pnl_30d else None,
            "total_followers": None,
        }

    async def get_legacy_summary(self) -> dict[str, Any]:
        sql = text(
            """
            with pnl_30d as (
                select distinct
                    proxy_wallet,
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at desc
                    ) -
                    first_value(pnl_value) over (
                        partition by proxy_wallet
                        order by point_at asc
                    ) as pnl_30d
                from polymarket_latest_user_pnl_points_view
                where time_range = '1M'
            )
            select
                count(*) as wallet_count,
                avg(pnl_30d.pnl_30d) as avg_pnl_30d
            from polymarket_current_profit_leaderboard_view lb
            left join pnl_30d on pnl_30d.proxy_wallet = lb.proxy_wallet
            """
        )
        row = (await self.db.execute(sql)).one()
        return {
            "wallet_count": row.wallet_count,
            "avg_win_rate": None,
            "avg_pnl_30d": _to_float(row.avg_pnl_30d),
            "total_followers": None,
        }

    async def collect_wallets_by_window(
        self,
        *,
        windows: Sequence[SmartWindow] = SMART_WINDOWS,
    ) -> dict[SmartWindow, list[dict[str, Any]]]:
        snapshots: dict[SmartWindow, list[dict[str, Any]]] = {}
        for window in windows:
            snapshots[window] = await self.list_wallets(window=window, limit=None)
        return snapshots

    async def sync_profile_metrics(
        self,
        snapshots: dict[SmartWindow, list[dict[str, Any]]],
    ) -> int:
        if not snapshots:
            return 0

        updated_at = datetime.now(UTC)
        payloads = self._build_profile_metric_payloads(snapshots, updated_at=updated_at)
        if not payloads:
            return 0

        sql = text(
            """
            update polymarket_user_profiles
            set
                kelly_smart_score_1d = :kelly_smart_score_1d,
                kelly_smart_score_7d = :kelly_smart_score_7d,
                kelly_smart_score_30d = :kelly_smart_score_30d,
                kelly_total_pnl_1d = :kelly_total_pnl_1d,
                kelly_total_pnl_7d = :kelly_total_pnl_7d,
                kelly_total_pnl_30d = :kelly_total_pnl_30d,
                kelly_win_rate_1d = :kelly_win_rate_1d,
                kelly_win_rate_7d = :kelly_win_rate_7d,
                kelly_win_rate_30d = :kelly_win_rate_30d,
                kelly_avg_trade_volume_1d = :kelly_avg_trade_volume_1d,
                kelly_avg_trade_volume_7d = :kelly_avg_trade_volume_7d,
                kelly_avg_trade_volume_30d = :kelly_avg_trade_volume_30d,
                kelly_markets_traded_1d = :kelly_markets_traded_1d,
                kelly_markets_traded_7d = :kelly_markets_traded_7d,
                kelly_markets_traded_30d = :kelly_markets_traded_30d,
                kelly_roi_30d = :kelly_roi_30d,
                kelly_pnl_30d = :kelly_pnl_30d,
                kelly_risk_level = :kelly_risk_level,
                kelly_metrics_updated_at = :kelly_metrics_updated_at
            where proxy_wallet = :proxy_wallet
            """
        )
        await self.db.execute(sql, payloads)
        await self.db.commit()
        return len(payloads)

    def _build_wallet_item(self, row: Any, *, window: SmartWindow) -> dict[str, Any]:
        return {
            "address": row.proxy_wallet,
            "alias": _alias_from_row(row),
            "smart_score": None,
            "total_pnl": _to_float(row.total_pnl),
            "roi_30d": _to_float(row.roi_30d),
            "win_rate": _to_float(row.win_rate),
            "avg_trade_volume": _to_float(row.avg_trade_volume),
            "window": window,
            "pnl_30d": _to_float(row.pnl_30d),
            "followers": None,
            "markets_traded": int(row.distinct_markets or 0) if row.distinct_markets is not None else None,
            "risk_level": _risk_level(row.recent_fill_count),
            "_consistency_std": _to_float(row.consistency_std),
            "_total_volume": _to_float(row.total_volume),
            "_active_periods": float(row.active_periods) if row.active_periods is not None else None,
        }

    def _build_profile_metric_payloads(
        self,
        snapshots: dict[SmartWindow, list[dict[str, Any]]],
        *,
        updated_at: datetime,
    ) -> list[dict[str, Any]]:
        profile_map: dict[str, dict[str, Any]] = {}
        for window in SMART_WINDOWS:
            for item in snapshots.get(window, []):
                address = item["address"]
                profile = profile_map.setdefault(
                    address,
                    {
                        "proxy_wallet": address,
                        "kelly_smart_score_1d": None,
                        "kelly_smart_score_7d": None,
                        "kelly_smart_score_30d": None,
                        "kelly_total_pnl_1d": None,
                        "kelly_total_pnl_7d": None,
                        "kelly_total_pnl_30d": None,
                        "kelly_win_rate_1d": None,
                        "kelly_win_rate_7d": None,
                        "kelly_win_rate_30d": None,
                        "kelly_avg_trade_volume_1d": None,
                        "kelly_avg_trade_volume_7d": None,
                        "kelly_avg_trade_volume_30d": None,
                        "kelly_markets_traded_1d": None,
                        "kelly_markets_traded_7d": None,
                        "kelly_markets_traded_30d": None,
                        "kelly_roi_30d": None,
                        "kelly_pnl_30d": None,
                        "kelly_risk_level": None,
                        "kelly_metrics_updated_at": updated_at,
                    },
                )
                suffix = window.lower()
                profile[f"kelly_smart_score_{suffix}"] = item.get("smart_score")
                profile[f"kelly_total_pnl_{suffix}"] = item.get("total_pnl")
                profile[f"kelly_win_rate_{suffix}"] = item.get("win_rate")
                profile[f"kelly_avg_trade_volume_{suffix}"] = item.get("avg_trade_volume")
                profile[f"kelly_markets_traded_{suffix}"] = item.get("markets_traded")
                profile["kelly_roi_30d"] = item.get("roi_30d")
                profile["kelly_pnl_30d"] = item.get("pnl_30d")
                profile["kelly_risk_level"] = item.get("risk_level")
        return list(profile_map.values())

    def _apply_smart_scores(self, items: list[dict[str, Any]]) -> None:
        win_rate_scores = _normalize_factor([item["win_rate"] for item in items])
        roi_scores = _normalize_factor([item["roi_30d"] for item in items])
        consistency_scores = _normalize_factor([item["_consistency_std"] for item in items], reverse=True)
        volume_scores = _normalize_factor([item["_total_volume"] for item in items])
        activity_scores = _normalize_factor([item["_active_periods"] for item in items])

        for index, item in enumerate(items):
            item["smart_score"] = round(
                (win_rate_scores[index] * 0.30)
                + (roi_scores[index] * 0.25)
                + (consistency_scores[index] * 0.20)
                + (volume_scores[index] * 0.15)
                + (activity_scores[index] * 0.10),
                2,
            )

        items.sort(
            key=lambda item: (
                item["smart_score"] if item["smart_score"] is not None else -1.0,
                item["total_pnl"] if item["total_pnl"] is not None else float("-inf"),
            ),
            reverse=True,
        )

        for item in items:
            item.pop("_consistency_std", None)
            item.pop("_total_volume", None)
            item.pop("_active_periods", None)


def _normalize_factor(values: list[float | None], *, reverse: bool = False) -> list[float]:
    clean_values = [value for value in values if value is not None]
    if not clean_values:
        return [0.0 for _ in values]

    min_value = min(clean_values)
    max_value = max(clean_values)
    if abs(max_value - min_value) < 1e-9:
        return [100.0 if value is not None else 0.0 for value in values]

    scores: list[float] = []
    for value in values:
        if value is None:
            scores.append(0.0)
            continue
        normalized = (max_value - value) / (max_value - min_value) if reverse else (value - min_value) / (
            max_value - min_value
        )
        scores.append(max(0.0, min(100.0, normalized * 100.0)))
    return scores
