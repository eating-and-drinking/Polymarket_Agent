"""Read-only Kelly data access backed by Polymarket PostgreSQL tables/views."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


RECOMMENDED_PROMPTS: list[dict[str, str]] = [
    {
        "id": "prompt_market_scan",
        "title": "扫描今日值得跟单的钱包",
        "prompt": "帮我筛选最近 7 天在 Polymarket 胜率和收益都靠前的钱包，并说明原因。",
        "category": "discovery",
    },
    {
        "id": "prompt_risk_review",
        "title": "检查我的跟单风险",
        "prompt": "请审查我当前的跟单任务，指出仓位过大、集中度过高或市场相关性过强的问题。",
        "category": "risk",
    },
    {
        "id": "prompt_watchlist_build",
        "title": "生成观察列表",
        "prompt": "根据首页热门 trader 和我现有持仓，生成一个优先级清晰的 watchlist。",
        "category": "workflow",
    },
]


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


class PolymarketReadService:
    """Kelly read model built from Polymarket monitoring tables."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_recommended_prompts(self) -> list[dict[str, str]]:
        return RECOMMENDED_PROMPTS

    async def _fetch_leaderboard_rows(self, *, limit: int = 50, address: str | None = None) -> Sequence[Any]:
        base_sql = """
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
                lb.proxy_wallet,
                lb.user_name,
                lb.x_username,
                lb.verified_badge,
                lb.profile_image,
                lb.leaderboard_rank_all_pnl,
                lb.leaderboard_pnl_all,
                lb.leaderboard_volume_all,
                lb.recent_fill_count,
                lb.last_seen_active_at,
                lb.trade_archive_count,
                lb.trades_truncated,
                lb.first_qualified_at,
                lb.last_qualified_at,
                lb.summary,
                stats.distinct_markets,
                stats.trade_rows,
                pnl_30d.pnl_30d
            from polymarket_current_profit_leaderboard_view lb
            left join polymarket_user_trade_stats_view stats
                on stats.proxy_wallet = lb.proxy_wallet
            left join pnl_30d
                on pnl_30d.proxy_wallet = lb.proxy_wallet
        """
        if address is None:
            sql = text(
                base_sql
                + """
                order by lb.leaderboard_rank_all_pnl asc nulls last, lb.leaderboard_pnl_all desc nulls last
                limit :limit
                """
            )
            params = {"limit": limit}
        else:
            sql = text(
                base_sql
                + """
                where lb.proxy_wallet = :address
                order by lb.leaderboard_rank_all_pnl asc nulls last, lb.leaderboard_pnl_all desc nulls last
                limit :limit
                """
            )
            params = {"limit": limit, "address": address}
        result = await self.db.execute(sql, params)
        return result.fetchall()

    async def list_leaderboard(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self._fetch_leaderboard_rows(limit=limit)
        return [self._build_leaderboard_entry(row) for row in rows]

    async def get_leaderboard_summary(self) -> dict[str, Any]:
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
                count(*) as trader_count,
                avg(pnl_30d.pnl_30d) as avg_pnl_30d
            from polymarket_current_profit_leaderboard_view lb
            left join pnl_30d on pnl_30d.proxy_wallet = lb.proxy_wallet
            """
        )
        row = (await self.db.execute(sql)).one()
        return {
            "trader_count": row.trader_count,
            "total_followers": None,
            "avg_win_rate": None,
            "avg_roi_30d": None,
            "avg_pnl_30d": _to_float(row.avg_pnl_30d),
        }

    async def get_leaderboard_address(self, address: str) -> dict[str, Any] | None:
        rows = await self._fetch_leaderboard_rows(limit=1, address=address)
        if not rows:
            return None
        detail = self._build_leaderboard_entry(rows[0])
        detail["positions"] = await self.get_leaderboard_positions(address)
        return detail

    async def get_leaderboard_positions(self, address: str, *, limit: int = 20) -> list[dict[str, Any]]:
        sql = text(
            """
            select
                coalesce(nullif(slug, ''), nullif(event_slug, ''), condition_id) as market_slug,
                outcome,
                lower(side) as side,
                sum(size) as size,
                avg(price) as avg_price,
                max(trade_timestamp) as last_trade_at
            from polymarket_user_trades
            where proxy_wallet = :address
            group by coalesce(nullif(slug, ''), nullif(event_slug, ''), condition_id), outcome, lower(side)
            order by last_trade_at desc
            limit :limit
            """
        )
        rows = (await self.db.execute(sql, {"address": address, "limit": limit})).fetchall()
        return [
            {
                "market_slug": row.market_slug,
                "outcome": row.outcome or "Unknown",
                "side": row.side if row.side in {"buy", "sell"} else "buy",
                "size": float(row.size or 0),
                "avg_price": _to_float(row.avg_price),
                "mark_price": None,
                "unrealized_pnl": None,
            }
            for row in rows
        ]

    async def list_smart_wallets(self, *, limit: int = 6) -> list[dict[str, Any]]:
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
                lb.proxy_wallet,
                lb.user_name,
                lb.x_username,
                lb.recent_fill_count,
                stats.distinct_markets,
                pnl_30d.pnl_30d
            from polymarket_current_profit_leaderboard_view lb
            left join polymarket_user_trade_stats_view stats
                on stats.proxy_wallet = lb.proxy_wallet
            left join pnl_30d
                on pnl_30d.proxy_wallet = lb.proxy_wallet
            order by lb.recent_fill_count desc nulls last, lb.leaderboard_rank_all_pnl asc nulls last
            limit :limit
            """
        )
        rows = (await self.db.execute(sql, {"limit": limit})).fetchall()
        return [
            {
                "address": row.proxy_wallet,
                "alias": _alias_from_row(row),
                "win_rate": None,
                "pnl_30d": _to_float(row.pnl_30d),
                "followers": None,
                "markets_traded": int(row.distinct_markets or 0),
                "risk_level": _risk_level(row.recent_fill_count),
            }
            for row in rows
        ]

    async def get_smart_summary(self) -> dict[str, Any]:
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

    async def search_watchlist_candidates(self, q: str, *, limit: int = 20) -> list[dict[str, Any]]:
        sql = text(
            """
            select
                proxy_wallet,
                user_name,
                x_username
            from polymarket_current_profit_leaderboard_view
            where
                proxy_wallet ilike :pattern
                or coalesce(user_name, '') ilike :pattern
                or coalesce(x_username, '') ilike :pattern
            order by leaderboard_rank_all_pnl asc nulls last, leaderboard_pnl_all desc nulls last
            limit :limit
            """
        )
        rows = (await self.db.execute(sql, {"pattern": f"%{q}%", "limit": limit})).fetchall()
        return [
            {
                "address": row.proxy_wallet,
                "alias": row.user_name or row.x_username or row.proxy_wallet,
                "source": "polymarket_leaderboard",
            }
            for row in rows
        ]

    async def get_home_payload(self, user_id: int) -> dict[str, Any]:
        del user_id
        recommended_prompts = await self.list_recommended_prompts()
        smart_summary = await self.get_smart_summary()
        smart_wallets = await self.list_smart_wallets(limit=6)
        leaderboard_summary = await self.get_leaderboard_summary()
        leaderboard = await self.list_leaderboard(limit=10)

        return {
            "recommended_prompts": recommended_prompts,
            "smart_summary": smart_summary,
            "smart_wallets": smart_wallets,
            "leaderboard_summary": leaderboard_summary,
            "leaderboard": leaderboard,
            "watchlist_summary": {
                "entity_count": 0,
                "with_alerts_count": 0,
                "sources": [],
            },
            "watchlist": [],
            "portfolio_summary": {
                "task_count": 0,
                "running_count": 0,
                "paused_count": 0,
                "total_realized_pnl": 0.0,
                "active_capital": 0.0,
            },
            "portfolio": [],
        }

    def _build_leaderboard_entry(self, row: Any) -> dict[str, Any]:
        return {
            "rank": row.leaderboard_rank_all_pnl or 0,
            "address": row.proxy_wallet,
            "alias": _alias_from_row(row),
            "win_rate": None,
            "roi_30d": None,
            "pnl_30d": _to_float(row.pnl_30d),
            "followers": None,
            "aum": _to_float(row.leaderboard_volume_all),
            "risk_level": _risk_level(row.recent_fill_count),
        }
