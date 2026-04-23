"""Leaderboard metrics sourced from the same Polymarket dataset as smart wallets."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.kelly.services.smart.metrics import SMART_WINDOW_CONFIG, SMART_WINDOWS, SmartWindow


class LeaderboardMetricsService:
    """Build Leaderboard list and summary from PostgreSQL."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_entries(self, *, window: SmartWindow, limit: int | None = 50) -> list[dict[str, Any]]:
        config = SMART_WINDOW_CONFIG[window]
        interval = config["interval"]
        sql = text(
            f"""
            with window_points as (
                select
                    proxy_wallet,
                    point_at,
                    pnl_value
                from polymarket_latest_user_pnl_points_view
                where time_range = '{config["pnl_time_range"]}'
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
            window_win_rate as (
                select
                    proxy_wallet,
                    avg(case when return_rate > 0 then 1.0 else 0.0 end) as win_rate
                from window_returns
                where return_rate is not null
                group by proxy_wallet
            ),
            window_trade_rows as (
                select
                    t.proxy_wallet,
                    sum(t.size * t.price) as volume
                from polymarket_user_trades t
                where t.trade_timestamp >= now() - interval '{interval}'
                group by t.proxy_wallet
            ),
            total_positions as (
                select
                    proxy_wallet,
                    count(distinct condition_id) as total_positions
                from polymarket_user_trades
                group by proxy_wallet
            ),
            active_positions as (
                select
                    proxy_wallet,
                    count(*) as active_positions
                from (
                    select
                        proxy_wallet,
                        condition_id,
                        sum(
                            case
                                when lower(side) = 'buy' then coalesce(size, 0)
                                when lower(side) = 'sell' then -coalesce(size, 0)
                                else 0
                            end
                        ) as net_size
                    from polymarket_user_trades
                    group by proxy_wallet, condition_id
                ) positions
                where net_size > 0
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
            ),
            sector_ranked as (
                select
                    t.proxy_wallet,
                    coalesce(nullif(mc.category, ''), 'Unknown') as sector,
                    sum(t.size * t.price) as sector_volume,
                    row_number() over (
                        partition by t.proxy_wallet
                        order by sum(t.size * t.price) desc, coalesce(nullif(mc.category, ''), 'Unknown')
                    ) as sector_rank
                from polymarket_user_trades t
                left join polymarket_market_catalogs mc
                    on mc.condition_id = t.condition_id
                where t.trade_timestamp >= now() - interval '{interval}'
                group by t.proxy_wallet, coalesce(nullif(mc.category, ''), 'Unknown')
            ),
            top_sectors as (
                select
                    proxy_wallet,
                    array_agg(sector order by sector_rank) as top_sectors
                from sector_ranked
                where sector_rank <= 3
                group by proxy_wallet
            )
            select
                lb.proxy_wallet,
                lb.user_name,
                lb.x_username,
                lb.recent_fill_count,
                coalesce(total_positions.total_positions, 0) as total_positions,
                coalesce(active_positions.active_positions, 0) as active_positions,
                case
                    when trade_stats_30d.total_volume_30d > 0 then pnl_30d.pnl_30d / trade_stats_30d.total_volume_30d
                    else null
                end as roi_30d,
                window_pnl.total_pnl,
                window_trade_rows.volume,
                window_win_rate.win_rate,
                coalesce(top_sectors.top_sectors, array[]::text[]) as top_sectors
            from polymarket_current_profit_leaderboard_view lb
            left join window_pnl
                on window_pnl.proxy_wallet = lb.proxy_wallet
            left join window_trade_rows
                on window_trade_rows.proxy_wallet = lb.proxy_wallet
            left join total_positions
                on total_positions.proxy_wallet = lb.proxy_wallet
            left join active_positions
                on active_positions.proxy_wallet = lb.proxy_wallet
            left join window_win_rate
                on window_win_rate.proxy_wallet = lb.proxy_wallet
            left join pnl_30d
                on pnl_30d.proxy_wallet = lb.proxy_wallet
            left join trade_stats_30d
                on trade_stats_30d.proxy_wallet = lb.proxy_wallet
            left join top_sectors
                on top_sectors.proxy_wallet = lb.proxy_wallet
            where window_pnl.total_pnl is not null
               or window_trade_rows.volume is not null
            """
        )
        rows = (await self.db.execute(sql)).fetchall()
        items = [
            {
                "rank": 0,
                "address": row.proxy_wallet,
                "alias": _alias_from_row(row),
                "window": window,
                "total_positions": int(row.total_positions or 0),
                "active_positions": int(row.active_positions or 0),
                "roi_30d": _to_float(row.roi_30d),
                "total_pnl": _to_float(row.total_pnl),
                "volume": _to_float(row.volume),
                "win_rate": _to_float(row.win_rate),
                "top_sectors": list(row.top_sectors or []),
                "followers": None,
                "aum": None,
                "risk_level": _risk_level(row.recent_fill_count),
            }
            for row in rows
        ]

        items.sort(
            key=lambda item: (
                item["roi_30d"] if item["roi_30d"] is not None else float("-inf"),
                item["total_pnl"] if item["total_pnl"] is not None else float("-inf"),
                item["volume"] if item["volume"] is not None else float("-inf"),
            ),
            reverse=True,
        )

        for index, item in enumerate(items, start=1):
            item["rank"] = index

        return items if limit is None else items[:limit]

    async def get_summary(self, *, window: SmartWindow, entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        rows = entries if entries is not None else await self.list_entries(window=window, limit=None)
        roi_values = [item["roi_30d"] for item in rows if item["roi_30d"] is not None]
        win_rates = [item["win_rate"] for item in rows if item["win_rate"] is not None]
        pnl_values = [item["total_pnl"] for item in rows if item["total_pnl"] is not None]
        return {
            "trader_count": len(rows),
            "total_followers": None,
            "avg_win_rate": round(sum(win_rates) / len(win_rates), 4) if win_rates else None,
            "avg_roi_30d": round(sum(roi_values) / len(roi_values), 4) if roi_values else None,
            "avg_total_pnl": round(sum(pnl_values) / len(pnl_values), 4) if pnl_values else None,
        }

    async def collect_entries_by_window(
        self,
        *,
        windows: tuple[SmartWindow, ...] = SMART_WINDOWS,
    ) -> dict[SmartWindow, list[dict[str, Any]]]:
        snapshots: dict[SmartWindow, list[dict[str, Any]]] = {}
        for window in windows:
            snapshots[window] = await self.list_entries(window=window, limit=None)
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
                kelly_total_positions_1d = :kelly_total_positions_1d,
                kelly_total_positions_7d = :kelly_total_positions_7d,
                kelly_total_positions_30d = :kelly_total_positions_30d,
                kelly_active_positions_1d = :kelly_active_positions_1d,
                kelly_active_positions_7d = :kelly_active_positions_7d,
                kelly_active_positions_30d = :kelly_active_positions_30d,
                kelly_volume_1d = :kelly_volume_1d,
                kelly_volume_7d = :kelly_volume_7d,
                kelly_volume_30d = :kelly_volume_30d,
                kelly_rank_1d = :kelly_rank_1d,
                kelly_rank_7d = :kelly_rank_7d,
                kelly_rank_30d = :kelly_rank_30d,
                kelly_top_sectors_1d = cast(:kelly_top_sectors_1d as jsonb),
                kelly_top_sectors_7d = cast(:kelly_top_sectors_7d as jsonb),
                kelly_top_sectors_30d = cast(:kelly_top_sectors_30d as jsonb),
                kelly_roi_30d = :kelly_roi_30d,
                kelly_total_pnl_1d = coalesce(:kelly_total_pnl_1d, kelly_total_pnl_1d),
                kelly_total_pnl_7d = coalesce(:kelly_total_pnl_7d, kelly_total_pnl_7d),
                kelly_total_pnl_30d = coalesce(:kelly_total_pnl_30d, kelly_total_pnl_30d),
                kelly_win_rate_1d = coalesce(:kelly_win_rate_1d, kelly_win_rate_1d),
                kelly_win_rate_7d = coalesce(:kelly_win_rate_7d, kelly_win_rate_7d),
                kelly_win_rate_30d = coalesce(:kelly_win_rate_30d, kelly_win_rate_30d),
                kelly_risk_level = coalesce(:kelly_risk_level, kelly_risk_level),
                kelly_metrics_updated_at = :kelly_metrics_updated_at
            where proxy_wallet = :proxy_wallet
            """
        )
        await self.db.execute(sql, payloads)
        await self.db.commit()
        return len(payloads)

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
                        "kelly_total_positions_1d": None,
                        "kelly_total_positions_7d": None,
                        "kelly_total_positions_30d": None,
                        "kelly_active_positions_1d": None,
                        "kelly_active_positions_7d": None,
                        "kelly_active_positions_30d": None,
                        "kelly_volume_1d": None,
                        "kelly_volume_7d": None,
                        "kelly_volume_30d": None,
                        "kelly_rank_1d": None,
                        "kelly_rank_7d": None,
                        "kelly_rank_30d": None,
                        "kelly_top_sectors_1d": json.dumps([]),
                        "kelly_top_sectors_7d": json.dumps([]),
                        "kelly_top_sectors_30d": json.dumps([]),
                        "kelly_roi_30d": None,
                        "kelly_total_pnl_1d": None,
                        "kelly_total_pnl_7d": None,
                        "kelly_total_pnl_30d": None,
                        "kelly_win_rate_1d": None,
                        "kelly_win_rate_7d": None,
                        "kelly_win_rate_30d": None,
                        "kelly_risk_level": None,
                        "kelly_metrics_updated_at": updated_at,
                    },
                )
                suffix = window.lower()
                profile[f"kelly_total_positions_{suffix}"] = item.get("total_positions")
                profile[f"kelly_active_positions_{suffix}"] = item.get("active_positions")
                profile[f"kelly_volume_{suffix}"] = item.get("volume")
                profile[f"kelly_rank_{suffix}"] = item.get("rank")
                profile[f"kelly_top_sectors_{suffix}"] = json.dumps(item.get("top_sectors") or [], ensure_ascii=False)
                profile["kelly_roi_30d"] = item.get("roi_30d")
                profile[f"kelly_total_pnl_{suffix}"] = item.get("total_pnl")
                profile[f"kelly_win_rate_{suffix}"] = item.get("win_rate")
                profile["kelly_risk_level"] = item.get("risk_level")
        return list(profile_map.values())


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _risk_level(recent_fill_count: int | None) -> str | None:
    if recent_fill_count is None:
        return None
    if recent_fill_count >= 20:
        return "high"
    if recent_fill_count >= 5:
        return "medium"
    return "low"


def _alias_from_row(row: Any) -> str:
    return row.user_name or row.x_username or row.proxy_wallet
