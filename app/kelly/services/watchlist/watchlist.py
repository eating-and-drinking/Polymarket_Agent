"""Kelly watchlist service."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import HLUser  # noqa: F401 - register hl_users table for FK resolution
from app.kelly.models.watchlist import KellyWatchlistAlertRule, KellyWatchlistItem


class KellyWatchlistService:
    """Provide Kelly watchlist reads/writes while enriching from Polymarket facts when available."""

    _SUPPORTED_ALERT_TYPES = (
        "large_trade",
        "new_position",
        "position_closed",
        "win_rate_change",
        "pnl_change",
    )
    _SUPPORTED_CHANNELS = ("in_app", "telegram")
    _SUPPORTED_SORT_FIELDS = {
        "created_at": "w.created_at",
        "total_pnl_all": "total_pnl_all",
        "last_seen_active_at": "last_seen_active_at",
    }
    _SUPPORTED_SORT_ORDERS = {"asc", "desc"}
    _POLYMARKET_SCHEMA_CANDIDATES = ("public", "polymarket_import")

    def __init__(self, db: AsyncSession | None = None):
        self.db = db

    async def get_watchlist_view(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> dict[str, Any]:
        sort_key = self._SUPPORTED_SORT_FIELDS.get(sort_by)
        if sort_key is None:
            raise ValueError(f"unsupported sort_by: {sort_by}")
        if sort_order.lower() not in self._SUPPORTED_SORT_ORDERS:
            raise ValueError(f"unsupported sort_order: {sort_order}")

        if self.db is not None:
            return await self._get_watchlist_view(
                self.db,
                user_id,
                page=page,
                page_size=page_size,
                sort_key=sort_key,
                sort_order=sort_order.lower(),
            )

        async with AsyncSessionLocal() as session:
            return await self._get_watchlist_view(
                session,
                user_id,
                page=page,
                page_size=page_size,
                sort_key=sort_key,
                sort_order=sort_order.lower(),
            )

    async def get_watchlist_summary_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_watchlist_summary_view(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._get_watchlist_summary_view(session, user_id)

    async def create_watchlist_item(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        proxy_wallet = self._normalize_wallet(payload.get("proxy_wallet"))
        if self.db is not None:
            return await self._create_watchlist_item(self.db, user_id, proxy_wallet)

        async with AsyncSessionLocal() as session:
            return await self._create_watchlist_item(session, user_id, proxy_wallet)

    async def delete_watchlist_item(self, user_id: int, watchlist_item_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._delete_watchlist_item(self.db, user_id, watchlist_item_id)

        async with AsyncSessionLocal() as session:
            return await self._delete_watchlist_item(session, user_id, watchlist_item_id)

    async def search_watchlist_candidates(
        self,
        user_id: int,
        *,
        query: str,
        limit: int = 20,
    ) -> dict[str, Any]:
        q = query.strip()
        if not q:
            raise ValueError("query is required")

        if self.db is not None:
            return await self._search_watchlist_candidates(self.db, user_id, q, limit)

        async with AsyncSessionLocal() as session:
            return await self._search_watchlist_candidates(session, user_id, q, limit)

    async def get_watchlist_alerts_view(self, user_id: int, watchlist_item_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_watchlist_alerts_view(self.db, user_id, watchlist_item_id)

        async with AsyncSessionLocal() as session:
            return await self._get_watchlist_alerts_view(session, user_id, watchlist_item_id)

    async def update_watchlist_alerts(
        self,
        user_id: int,
        watchlist_item_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._update_watchlist_alerts(self.db, user_id, watchlist_item_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._update_watchlist_alerts(session, user_id, watchlist_item_id, payload)

    async def _get_watchlist_view(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        page: int,
        page_size: int,
        sort_key: str,
        sort_order: str,
    ) -> dict[str, Any]:
        total = await session.scalar(
            select(func.count(KellyWatchlistItem.id)).where(KellyWatchlistItem.user_id == user_id)
        )
        total = int(total or 0)

        schema = await self._detect_polymarket_schema(session)
        offset = (page - 1) * page_size

        base_items = (
            await session.execute(
                select(KellyWatchlistItem)
                .where(KellyWatchlistItem.user_id == user_id)
                .order_by(KellyWatchlistItem.created_at.desc(), KellyWatchlistItem.id.desc())
                .offset(offset)
                .limit(page_size)
            )
        ).scalars().all()

        alert_summary_by_id = await self._get_alert_summary_map(
            session, [item.id for item in base_items]
        )

        enrichment = await self._get_polymarket_enrichment_for_wallets(
            session, schema, [item.proxy_wallet for item in base_items], sort_key=sort_key, sort_order=sort_order
        )

        items = []
        enriched_order = sorted(
            base_items,
            key=lambda item: self._sort_value(enrichment.get(item.proxy_wallet), sort_key, sort_order, item),
            reverse=sort_order == "desc",
        )
        for item in enriched_order:
            row = enrichment.get(item.proxy_wallet, {})
            items.append(
                self._build_watchlist_item_payload(
                    item,
                    row,
                    alert_summary_by_id.get(item.id, {"has_any_alert": False, "enabled_alert_count": 0}),
                )
            )

        return {
            "summary": {"tracked_entities_count": total},
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
            },
            "items": items,
        }

    async def _get_watchlist_summary_view(self, session: AsyncSession, user_id: int) -> dict[str, Any]:
        total = await session.scalar(
            select(func.count(KellyWatchlistItem.id)).where(KellyWatchlistItem.user_id == user_id)
        )
        return {
            "tracked_entities_count": int(total or 0),
            "supported_fields": {
                "address": "direct",
                "total_pnl_all": "direct",
                "trades_count": "direct",
                "roi_30d_pct": "missing",
                "win_rate_pct": "missing",
                "smart_score": "missing",
                "tags": "missing",
                "sim_100": "missing",
            },
        }

    async def _create_watchlist_item(
        self, session: AsyncSession, user_id: int, proxy_wallet: str
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                select(KellyWatchlistItem).where(
                    KellyWatchlistItem.user_id == user_id,
                    KellyWatchlistItem.proxy_wallet == proxy_wallet,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {
                "watchlist_item_id": existing.id,
                "proxy_wallet": existing.proxy_wallet,
                "created": False,
            }

        item = KellyWatchlistItem(user_id=user_id, proxy_wallet=proxy_wallet)
        session.add(item)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            existing = (
                await session.execute(
                    select(KellyWatchlistItem).where(
                        KellyWatchlistItem.user_id == user_id,
                        KellyWatchlistItem.proxy_wallet == proxy_wallet,
                    )
                )
            ).scalar_one()
            return {
                "watchlist_item_id": existing.id,
                "proxy_wallet": existing.proxy_wallet,
                "created": False,
            }
        await session.refresh(item)
        return {
            "watchlist_item_id": item.id,
            "proxy_wallet": item.proxy_wallet,
            "created": True,
        }

    async def _delete_watchlist_item(
        self, session: AsyncSession, user_id: int, watchlist_item_id: int
    ) -> dict[str, Any]:
        item = (
            await session.execute(
                select(KellyWatchlistItem).where(
                    KellyWatchlistItem.id == watchlist_item_id,
                    KellyWatchlistItem.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise ValueError("watchlist item not found")

        await session.delete(item)
        await session.commit()
        return {
            "watchlist_item_id": watchlist_item_id,
            "deleted": True,
        }

    async def _search_watchlist_candidates(
        self, session: AsyncSession, user_id: int, query: str, limit: int
    ) -> dict[str, Any]:
        schema = await self._detect_polymarket_schema(session)
        if schema is None:
            return {
                "query": query,
                "supported_search_types": ["polymarket_username", "wallet_address"],
                "unsupported_search_types": ["ens_name"],
                "items": [],
            }

        like_q = f"%{query.lower()}%"
        query_sql = text(
            f"""
            select
                p.proxy_wallet,
                p.user_name,
                p.x_username,
                p.profile_image,
                coalesce(p.verified_badge, false) as verified_badge,
                s.leaderboard_pnl_all as total_pnl_all,
                s.trade_archive_count as trades_count,
                coalesce(s.recent_fill_count, a.recent_fill_count) as recent_fill_count
            from {schema}.polymarket_user_profiles p
            left join {schema}.polymarket_user_profit_states s
                on s.proxy_wallet = p.proxy_wallet
            left join {schema}.polymarket_active_user_states a
                on a.proxy_wallet = p.proxy_wallet
            where lower(p.proxy_wallet) like :like_q
               or lower(coalesce(p.user_name, '')) like :like_q
            order by s.leaderboard_pnl_all desc nulls last, p.last_seen_at desc nulls last
            limit :limit
            """
        )
        rows = (await session.execute(query_sql, {"like_q": like_q, "limit": limit})).mappings().all()

        watched_wallets = set(
            (
                await session.execute(
                    select(KellyWatchlistItem.proxy_wallet).where(KellyWatchlistItem.user_id == user_id)
                )
            ).scalars().all()
        )

        items = []
        for row in rows:
            items.append(
                {
                    "entity": self._build_entity_payload(row),
                    "metrics": self._build_metrics_payload(row),
                    "field_support": self._build_field_support_payload(),
                    "already_in_watchlist": row["proxy_wallet"] in watched_wallets,
                }
            )

        return {
            "query": query,
            "supported_search_types": ["polymarket_username", "wallet_address"],
            "unsupported_search_types": ["ens_name"],
            "items": items,
        }

    async def _get_watchlist_alerts_view(
        self, session: AsyncSession, user_id: int, watchlist_item_id: int
    ) -> dict[str, Any]:
        item = await self._get_owned_watchlist_item(session, user_id, watchlist_item_id)
        rules = (
            await session.execute(
                select(KellyWatchlistAlertRule).where(
                    KellyWatchlistAlertRule.watchlist_item_id == watchlist_item_id
                )
            )
        ).scalars().all()

        alerts = {alert_type: self._default_alert_rule_payload() for alert_type in self._SUPPORTED_ALERT_TYPES}
        channels = {channel: {"enabled": False, "field_support": "missing"} for channel in self._SUPPORTED_CHANNELS}

        for rule in rules:
            alerts[rule.alert_type] = self._build_alert_rule_payload(rule)
            for channel, value in (rule.channel_json or {}).items():
                if channel in channels:
                    channels[channel] = {"enabled": bool((value or {}).get("enabled", False)), "field_support": "missing"}

        return {
            "watchlist_item_id": item.id,
            "target": {
                "proxy_wallet": item.proxy_wallet,
                "display_name": None,
                "ens_name": None,
                "user_name": None,
                "x_username": None,
                "profile_image": None,
                "verified_badge": False,
            },
            "alerts": alerts,
            "channels": channels,
        }

    async def _update_watchlist_alerts(
        self,
        session: AsyncSession,
        user_id: int,
        watchlist_item_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        item = await self._get_owned_watchlist_item(session, user_id, watchlist_item_id)
        alerts_payload = payload.get("alerts") or {}
        channels_payload = payload.get("channels") or {}

        existing_rules = {
            rule.alert_type: rule
            for rule in (
                await session.execute(
                    select(KellyWatchlistAlertRule).where(
                        KellyWatchlistAlertRule.watchlist_item_id == watchlist_item_id
                    )
                )
            ).scalars().all()
        }

        for alert_type in self._SUPPORTED_ALERT_TYPES:
            alert_data = alerts_payload.get(alert_type)
            if alert_data is None:
                continue

            threshold_json: dict[str, Any] = {}
            if "threshold_amount" in alert_data:
                threshold_json["amount"] = alert_data.get("threshold_amount")
            if "threshold_pct" in alert_data:
                threshold_json["threshold_pct"] = alert_data.get("threshold_pct")

            rule = existing_rules.get(alert_type)
            if rule is None:
                rule = KellyWatchlistAlertRule(
                    watchlist_item_id=item.id,
                    alert_type=alert_type,
                )
                session.add(rule)
                existing_rules[alert_type] = rule

            rule.enabled = bool(alert_data.get("enabled", False))
            rule.threshold_json = threshold_json or None
            rule.channel_json = self._normalize_channels_payload(channels_payload)

        await session.commit()
        return {
            "watchlist_item_id": item.id,
            "saved": True,
        }

    async def _get_owned_watchlist_item(
        self, session: AsyncSession, user_id: int, watchlist_item_id: int
    ) -> KellyWatchlistItem:
        item = (
            await session.execute(
                select(KellyWatchlistItem).where(
                    KellyWatchlistItem.id == watchlist_item_id,
                    KellyWatchlistItem.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise ValueError("watchlist item not found")
        return item

    async def _get_alert_summary_map(
        self, session: AsyncSession, item_ids: Iterable[int]
    ) -> dict[int, dict[str, Any]]:
        item_ids = list(item_ids)
        if not item_ids:
            return {}

        rows = (
            await session.execute(
                text(
                    """
                    select
                        watchlist_item_id,
                        bool_or(enabled) as has_any_alert,
                        count(*) filter (where enabled = true) as enabled_alert_count
                    from watchlist_alert_rules
                    where watchlist_item_id = any(:item_ids)
                    group by watchlist_item_id
                    """
                ),
                {"item_ids": item_ids},
            )
        ).mappings().all()
        return {
            int(row["watchlist_item_id"]): {
                "has_any_alert": bool(row["has_any_alert"]),
                "enabled_alert_count": int(row["enabled_alert_count"] or 0),
            }
            for row in rows
        }

    async def _detect_polymarket_schema(self, session: AsyncSession) -> str | None:
        for schema in self._POLYMARKET_SCHEMA_CANDIDATES:
            exists = await session.scalar(
                text(
                    """
                    select exists (
                        select 1
                        from information_schema.tables
                        where table_schema = :schema
                          and table_name = 'polymarket_user_profiles'
                    )
                    """
                ),
                {"schema": schema},
            )
            if exists:
                return schema
        return None

    async def _get_polymarket_enrichment_for_wallets(
        self,
        session: AsyncSession,
        schema: str | None,
        wallets: list[str],
        *,
        sort_key: str,
        sort_order: str,
    ) -> dict[str, dict[str, Any]]:
        if not schema or not wallets:
            return {}

        try:
            rows = (
                await session.execute(
                    text(
                        f"""
                        select
                            p.proxy_wallet,
                            p.user_name,
                            p.x_username,
                            p.profile_image,
                            coalesce(p.verified_badge, false) as verified_badge,
                            s.leaderboard_pnl_all as total_pnl_all,
                            s.trade_archive_count as trades_count,
                            coalesce(s.recent_fill_count, a.recent_fill_count) as recent_fill_count,
                            s.leaderboard_rank_all_pnl,
                            s.leaderboard_volume_all,
                            s.trades_truncated,
                            coalesce(s.last_seen_active_at, a.last_seen_active_at) as last_seen_active_at
                        from {schema}.polymarket_user_profiles p
                        left join {schema}.polymarket_user_profit_states s
                            on s.proxy_wallet = p.proxy_wallet
                        left join {schema}.polymarket_active_user_states a
                            on a.proxy_wallet = p.proxy_wallet
                        where p.proxy_wallet = any(:wallets)
                        """
                    ),
                    {"wallets": wallets},
                )
            ).mappings().all()
        except ProgrammingError:
            await session.rollback()
            return {}

        enrichment = {row["proxy_wallet"]: dict(row) for row in rows}
        if schema:
            pnl_change = await self._get_pnl_change_30d(session, schema, wallets)
            for wallet, delta in pnl_change.items():
                enrichment.setdefault(wallet, {})["pnl_change_30d"] = delta
        return enrichment

    async def _get_pnl_change_30d(
        self, session: AsyncSession, schema: str, wallets: list[str]
    ) -> dict[str, float | None]:
        try:
            rows = (
                await session.execute(
                    text(
                        f"""
                        with ranked_points as (
                            select
                                proxy_wallet,
                                pnl_value,
                                row_number() over (partition by proxy_wallet order by point_at asc) as rn_asc,
                                row_number() over (partition by proxy_wallet order by point_at desc) as rn_desc
                            from {schema}.polymarket_user_pnl_points
                            where proxy_wallet = any(:wallets)
                              and time_range = '1M'
                        )
                        select
                            proxy_wallet,
                            max(case when rn_desc = 1 then pnl_value end) as latest_pnl,
                            max(case when rn_asc = 1 then pnl_value end) as earliest_pnl
                        from ranked_points
                        group by proxy_wallet
                        """
                    ),
                    {"wallets": wallets},
                )
            ).mappings().all()
        except ProgrammingError:
            await session.rollback()
            return {}

        result: dict[str, float | None] = {}
        for row in rows:
            latest = row["latest_pnl"]
            earliest = row["earliest_pnl"]
            result[row["proxy_wallet"]] = float(latest - earliest) if latest is not None and earliest is not None else None
        return result

    def _build_watchlist_item_payload(
        self,
        item: KellyWatchlistItem,
        row: dict[str, Any],
        alert_summary: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "watchlist_item_id": item.id,
            "entity": self._build_entity_payload({**row, "proxy_wallet": item.proxy_wallet}),
            "metrics": self._build_metrics_payload(row),
            "field_support": self._build_field_support_payload(),
            "alert_summary": {
                "has_any_alert": bool(alert_summary.get("has_any_alert", False)),
                "enabled_alert_count": int(alert_summary.get("enabled_alert_count", 0)),
            },
            "actions": {
                "can_remove": True,
                "can_manage_alerts": True,
            },
        }

    def _build_entity_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        proxy_wallet = row.get("proxy_wallet") or ""
        user_name = self._normalize_optional_string(row.get("user_name"))
        x_username = self._normalize_optional_string(row.get("x_username"))
        display_name = user_name or x_username or proxy_wallet
        return {
            "proxy_wallet": proxy_wallet,
            "display_name": display_name,
            "ens_name": None,
            "user_name": user_name,
            "x_username": x_username,
            "profile_image": self._normalize_optional_string(row.get("profile_image")),
            "verified_badge": bool(row.get("verified_badge", False)),
        }

    def _build_metrics_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "smart_score": None,
            "tags": [],
            "roi_30d_pct": None,
            "pnl_change_30d": self._to_float(row.get("pnl_change_30d")),
            "total_pnl_all": self._to_float(row.get("total_pnl_all")),
            "win_rate_pct": None,
            "trades_count": self._to_int(row.get("trades_count")),
            "sim_100": None,
            "recent_fill_count": self._to_int(row.get("recent_fill_count")),
            "leaderboard_rank_all_pnl": self._to_int(row.get("leaderboard_rank_all_pnl")),
            "leaderboard_volume_all": self._to_float(row.get("leaderboard_volume_all")),
            "trades_truncated": row.get("trades_truncated"),
            "last_seen_active_at": row.get("last_seen_active_at"),
        }

    def _build_field_support_payload(self) -> dict[str, str]:
        return {
            "smart_score": "missing",
            "tags": "missing",
            "roi_30d_pct": "missing",
            "pnl_change_30d": "partial",
            "total_pnl_all": "direct",
            "win_rate_pct": "missing",
            "trades_count": "direct",
            "sim_100": "missing",
        }

    def _default_alert_rule_payload(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "threshold_amount": None,
            "threshold_pct": None,
            "field_support": "missing",
        }

    def _build_alert_rule_payload(self, rule: KellyWatchlistAlertRule) -> dict[str, Any]:
        threshold_json = rule.threshold_json or {}
        return {
            "enabled": bool(rule.enabled),
            "threshold_amount": self._to_float(threshold_json.get("amount")),
            "threshold_pct": self._to_float(threshold_json.get("threshold_pct")),
            "field_support": "missing",
        }

    def _normalize_channels_payload(self, channels_payload: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for channel in self._SUPPORTED_CHANNELS:
            channel_data = channels_payload.get(channel) or {}
            normalized[channel] = {"enabled": bool(channel_data.get("enabled", False))}
        return normalized

    def _sort_value(
        self,
        row: dict[str, Any] | None,
        sort_key: str,
        sort_order: str,
        item: KellyWatchlistItem,
    ) -> tuple[int, Any]:
        row = row or {}
        if sort_key == "w.created_at":
            value = item.created_at
        elif sort_key == "total_pnl_all":
            value = row.get("total_pnl_all")
        else:
            value = row.get("last_seen_active_at")
        return (0 if value is not None else 1, value)

    def _normalize_wallet(self, value: Any) -> str:
        wallet = str(value or "").strip().lower()
        if not wallet.startswith("0x"):
            raise ValueError("proxy_wallet must be a valid 0x address")
        return wallet

    def _normalize_optional_string(self, value: Any) -> str | None:
        if value is None:
            return None
        stringified = str(value).strip()
        return stringified or None

    def _to_float(self, value: Any) -> float | None:
        return float(value) if value is not None else None

    def _to_int(self, value: Any) -> int | None:
        return int(value) if value is not None else None
