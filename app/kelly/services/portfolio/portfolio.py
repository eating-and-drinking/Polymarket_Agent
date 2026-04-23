"""Kelly portfolio task-layer service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.portfolio import KellyPortfolioSnapshot, KellyTaskPosition
from app.kelly.models.task import KellyCopyTask, KellyCopyTaskEvent
from app.kelly.models.wallet import KellyPolymarketAccount
from app.kelly.services.execution.commands import KellyExecutionCommandService
from app.kelly.services.execution.task_sync import KellyExecutionTaskSyncService
from app.kelly.services.execution.order import KellyOrderExecutionService
from app.kelly.services.wallet.wallet import KellyWalletService


class KellyPortfolioService:
    """Expose Portfolio task-management views without pretending asset valuation truth exists."""

    _SUPPORTED_SORT_FIELDS = {
        "created_at": KellyCopyTask.created_at,
        "updated_at": KellyCopyTask.updated_at,
    }
    _SUPPORTED_SORT_ORDERS = {"asc", "desc"}
    _PORTFOLIO_TRUTH_TABLES = ("kelly_task_positions", "kelly_portfolio_snapshots")
    _POLYMARKET_SCHEMA_CANDIDATES = ("public", "polymarket_import")

    def __init__(
        self,
        db: AsyncSession | None = None,
        wallet_service: KellyWalletService | None = None,
        order_execution_service: KellyOrderExecutionService | None = None,
        task_sync_service: KellyExecutionTaskSyncService | None = None,
        execution_command_service: KellyExecutionCommandService | None = None,
    ):
        self.db = db
        self.wallet_service = wallet_service
        self.order_execution_service = order_execution_service
        self.task_sync_service = task_sync_service
        self.execution_command_service = execution_command_service

    async def get_portfolio_view(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        status: str = "all",
        window: str = "all",
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_portfolio_view(
                self.db,
                user_id,
                page=page,
                page_size=page_size,
                status=status,
                window=window,
                sort_by=sort_by,
                sort_order=sort_order,
            )
        async with AsyncSessionLocal() as session:
            return await self._get_portfolio_view(
                session,
                user_id,
                page=page,
                page_size=page_size,
                status=status,
                window=window,
                sort_by=sort_by,
                sort_order=sort_order,
            )

    async def get_portfolio_summary_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_portfolio_summary_view(self.db, user_id)
        async with AsyncSessionLocal() as session:
            return await self._get_portfolio_summary_view(session, user_id)

    async def get_portfolio_task_view(self, user_id: int, task_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_portfolio_task_view(self.db, user_id, task_id)
        async with AsyncSessionLocal() as session:
            return await self._get_portfolio_task_view(session, user_id, task_id)

    async def create_portfolio_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        service = self._wallet_service_for(self.db)
        return await service.create_copy_task(user_id, payload)

    async def update_portfolio_task(self, user_id: int, task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._update_portfolio_task(self.db, user_id, task_id, payload)
        async with AsyncSessionLocal() as session:
            return await self._update_portfolio_task(session, user_id, task_id, payload)

    async def delete_portfolio_task(self, user_id: int, task_id: int, *, close_positions: bool = False) -> dict[str, Any]:
        if self.db is not None:
            return await self._delete_portfolio_task(self.db, user_id, task_id, close_positions=close_positions)
        async with AsyncSessionLocal() as session:
            return await self._delete_portfolio_task(session, user_id, task_id, close_positions=close_positions)

    async def pause_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]:
        service = self._wallet_service_for(self.db)
        return await service.stop_copy_task(user_id, task_id)

    async def resume_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]:
        service = self._wallet_service_for(self.db)
        return await service.start_copy_task(user_id, task_id)

    async def restart_portfolio_task(self, user_id: int, task_id: int) -> dict[str, Any]:
        service = self._wallet_service_for(self.db)
        try:
            await service.stop_copy_task(user_id, task_id)
        except Exception:
            pass
        return await service.start_copy_task(user_id, task_id)

    async def get_portfolio_task_history(self, user_id: int, task_id: int) -> dict[str, Any]:
        service = self._wallet_service_for(self.db)
        history = await service.get_copy_task_events_view(user_id, task_id)
        return {"task_id": task_id, "items": history["items"]}

    async def sell_portfolio_position(
        self,
        user_id: int,
        task_id: int,
        position_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._sell_portfolio_position(self.db, user_id, task_id, position_id, payload)
        async with AsyncSessionLocal() as session:
            return await self._sell_portfolio_position(session, user_id, task_id, position_id, payload)

    async def get_portfolio_events(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        window: str = "all",
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_portfolio_events(self.db, user_id, page=page, page_size=page_size, window=window)
        async with AsyncSessionLocal() as session:
            return await self._get_portfolio_events(session, user_id, page=page, page_size=page_size, window=window)

    async def _get_portfolio_view(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        page: int,
        page_size: int,
        status: str,
        window: str,
        sort_by: str,
        sort_order: str,
    ) -> dict[str, Any]:
        total = await self._count_tasks(session, user_id, status=status)
        summary = await self._get_portfolio_summary_view(session, user_id)
        tasks = await self._list_tasks(
            session,
            user_id,
            status=status,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        latest_events = await self._get_latest_events_map(session, [int(task.id) for task in tasks], window=window)
        truth_available = await self._portfolio_truth_tables_available(session)
        positions_map = (
            await self._get_task_positions_map(session, [int(task.id) for task in tasks])
            if truth_available
            else {}
        )
        target_metrics = await self._get_target_wallet_metrics_map(
            session,
            [str(task.target_id) for task in tasks if str(task.target_type) == "wallet"],
        )

        return {
            "summary": summary,
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
            },
            "tasks": [
                self._build_task_payload(
                    task,
                    latest_events.get(int(task.id)),
                    positions_map.get(int(task.id), []),
                    target_metrics.get(str(task.target_id)),
                )
                for task in tasks
            ],
        }

    async def _get_portfolio_summary_view(self, session: AsyncSession, user_id: int) -> dict[str, Any]:
        running = await session.scalar(
            select(func.count(KellyCopyTask.id)).where(
                KellyCopyTask.user_id == user_id,
                KellyCopyTask.task_status == "running",
            )
        )
        paused = await session.scalar(
            select(func.count(KellyCopyTask.id)).where(
                KellyCopyTask.user_id == user_id,
                KellyCopyTask.task_status.in_(["stopped", "paused"]),
            )
        )
        snapshot = (
            await self._get_latest_portfolio_snapshot(session, user_id)
            if await self._portfolio_truth_tables_available(session)
            else None
        )
        return {
            "active_tasks_count": int(running or 0),
            "paused_tasks_count": int(paused or 0),
            "allocated_capital": self._optional_float(None if snapshot is None else snapshot.allocated_capital_usdc),
            "unrealized_pnl": self._optional_float(None if snapshot is None else snapshot.unrealized_pnl_usdc),
            "positions": self._optional_float(None if snapshot is None else snapshot.positions_value_usdc),
            "usdc_balance": self._optional_float(None if snapshot is None else snapshot.available_usdc_balance),
            "account_value": self._optional_float(None if snapshot is None else snapshot.account_value_usdc),
            "total_pnl": self._optional_float(None if snapshot is None else snapshot.total_pnl_usdc),
            "truth_snapshot_source": None if snapshot is None else snapshot.snapshot_source,
            "truth_captured_at": None if snapshot is None else snapshot.captured_at,
            "field_support": {
                "active_tasks_count": "direct",
                "paused_tasks_count": "direct",
                "allocated_capital": self._snapshot_field_support(snapshot, "allocated_capital_usdc"),
                "unrealized_pnl": self._snapshot_field_support(snapshot, "unrealized_pnl_usdc"),
                "positions": self._snapshot_field_support(snapshot, "positions_value_usdc"),
                "usdc_balance": self._snapshot_field_support(snapshot, "available_usdc_balance"),
                "account_value": self._snapshot_field_support(snapshot, "account_value_usdc"),
                "total_pnl": self._snapshot_field_support(snapshot, "total_pnl_usdc"),
            },
        }

    async def _get_portfolio_task_view(self, session: AsyncSession, user_id: int, task_id: int) -> dict[str, Any]:
        task = await self._get_task(session, user_id, task_id)
        latest_events = await self._get_latest_events_map(session, [task_id], window="all")
        positions = (
            await self._get_task_positions(session, task_id)
            if await self._portfolio_truth_tables_available(session)
            else []
        )
        target_metrics = await self._get_target_wallet_metrics_map(
            session,
            [str(task.target_id)] if str(task.target_type) == "wallet" else [],
        )
        return self._build_task_payload(task, latest_events.get(task_id), positions, target_metrics.get(str(task.target_id)))

    async def _update_portfolio_task(
        self, session: AsyncSession, user_id: int, task_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        task = await self._get_task(session, user_id, task_id)
        original_snapshot = task.config_snapshot if isinstance(task.config_snapshot, dict) else task.config_snapshot
        task.config_snapshot = payload["config_snapshot"]
        if self._is_uk_execution_provider(task) and task.execution_account_id:
            try:
                sync_result = await self._task_sync_service_for(session).sync_task(
                    task=task,
                    execution_account_id=str(task.execution_account_id),
                )
            except Exception:
                task.config_snapshot = original_snapshot
                await session.rollback()
                raise
            task.execution_task_id = sync_result.get("execution_task_id", task.execution_task_id)
            task.execution_status = sync_result.get("execution_status", getattr(task, "execution_status", None))
            task.execution_last_synced_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(task)
        return {
            "task_id": int(task.id),
            "updated": True,
            "config_snapshot": task.config_snapshot if isinstance(task.config_snapshot, dict) else {},
        }

    async def _delete_portfolio_task(
        self,
        session: AsyncSession,
        user_id: int,
        task_id: int,
        *,
        close_positions: bool = False,
    ) -> dict[str, Any]:
        task = await self._get_task(session, user_id, task_id)
        positions = (
            await self._get_task_positions(session, task_id)
            if await self._portfolio_truth_tables_available(session)
            else []
        )
        open_positions = [p for p in positions if str(p.position_status or "").lower() == "open"]
        positions_close_submission_count = 0
        if open_positions and not close_positions:
            raise ValueError("Open positions exist; retry delete with close_positions=true")
        if close_positions and open_positions:
            for position in open_positions:
                await self._sell_portfolio_position(
                    session,
                    user_id,
                    task_id,
                    int(position.id),
                    {"price": None, "size": None},
                )
                positions_close_submission_count += 1
        if self._is_uk_execution_provider(task) and task.execution_task_id:
            await self._execution_command_service_for(session).decommission_task(
                task=task,
                user_id=user_id,
                close_positions_requested=close_positions,
            )
        await session.delete(task)
        await session.commit()
        return {
            "task_id": task_id,
            "deleted": True,
            "positions_closed": False,
            "positions_close_submitted": positions_close_submission_count > 0,
            "positions_close_submission_count": positions_close_submission_count,
            "field_support": {
                "positions_closed": (
                    "partial" if positions_close_submission_count > 0 else ("missing" if not close_positions else "direct")
                )
            },
        }

    async def _sell_portfolio_position(
        self,
        session: AsyncSession,
        user_id: int,
        task_id: int,
        position_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        task = await self._get_task(session, user_id, task_id)
        if not await self._portfolio_truth_tables_available(session):
            raise ValueError("Portfolio truth layer is unavailable")

        position = (
            await session.execute(
                select(KellyTaskPosition).where(
                    KellyTaskPosition.id == position_id,
                    KellyTaskPosition.task_id == task_id,
                    KellyTaskPosition.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if position is None:
            raise ValueError("Portfolio position not found")
        if str(position.position_status or "").lower() != "open":
            raise ValueError("Portfolio position is not open")

        token_id = position.token_id
        if not token_id:
            raise ValueError("Portfolio position is missing token_id")

        size = payload.get("size")
        size_value = float(size) if size not in (None, "") else self._optional_float(position.position_size)
        if size_value is None or size_value <= 0:
            raise ValueError("Portfolio position size is invalid")
        if position.position_size is not None and size_value > float(position.position_size):
            raise ValueError("Requested sell size exceeds current position size")

        price = payload.get("price")
        fallback_price = (
            self._optional_float(position.mark_price)
            or self._optional_float(position.last_trade_price)
            or self._optional_float(position.avg_entry_price)
        )
        price_value = float(price) if price not in (None, "") else fallback_price
        if price_value is None or price_value <= 0:
            raise ValueError("Portfolio position price is unavailable")

        if self._is_uk_execution_provider(task):
            await self._execution_command_service_for(session).submit_order(
                task=task,
                user_id=user_id,
                order_payload={
                    "token_id": str(token_id),
                    "price": float(price_value),
                    "size": float(size_value),
                    "side": "SELL",
                    "market": position.market_title,
                    "market_id": position.market_id,
                    "condition_id": position.condition_id,
                    "outcome": position.outcome,
                    "source": f"PORTFOLIO_POSITION({position_id})",
                },
            )
            result: dict[str, Any] = {}
        else:
            account = await self._get_polymarket_account(session, user_id)
            if account is None:
                raise ValueError("No Kelly Polymarket account is available for this user")

            result = await self._order_execution_service_for(session).execute_task_order(
                task_id,
                polymarket_account_id=int(account.id),
                token_id=str(token_id),
                price=float(price_value),
                size=float(size_value),
                side="SELL",
                market=position.market_title,
                outcome=position.outcome,
                source=f"PORTFOLIO_POSITION({position_id})",
            )
        return {
            "task_id": task_id,
            "position_id": position_id,
            "submitted": True,
            "order_id": None if result.get("orderID") is None else str(result.get("orderID")),
            "tx_hash": result.get("transaction_hash") or result.get("tx_hash"),
            "field_support": {"submitted": "direct"},
        }

    async def _get_portfolio_events(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        page: int,
        page_size: int,
        window: str,
    ) -> dict[str, Any]:
        stmt = select(KellyCopyTaskEvent).where(KellyCopyTaskEvent.user_id == user_id)
        cutoff = self._window_cutoff(window)
        if cutoff is not None:
            stmt = stmt.where(KellyCopyTaskEvent.created_at >= cutoff)

        total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
        events = (
            await session.execute(
                stmt.order_by(KellyCopyTaskEvent.created_at.desc(), KellyCopyTaskEvent.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return {
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": int(total or 0),
            },
            "items": [self._build_history_item(event) for event in events],
        }

    async def _get_polymarket_account(
        self, session: AsyncSession, user_id: int
    ) -> KellyPolymarketAccount | None:
        return (
            await session.execute(
                select(KellyPolymarketAccount)
                .where(KellyPolymarketAccount.user_id == user_id)
                .order_by(KellyPolymarketAccount.updated_at.desc(), KellyPolymarketAccount.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _count_tasks(self, session: AsyncSession, user_id: int, *, status: str) -> int:
        stmt = select(func.count(KellyCopyTask.id)).where(KellyCopyTask.user_id == user_id)
        if status != "all":
            stmt = stmt.where(KellyCopyTask.task_status == status)
        total = await session.scalar(stmt)
        return int(total or 0)

    async def _list_tasks(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        status: str,
        page: int,
        page_size: int,
        sort_by: str,
        sort_order: str,
    ) -> list[KellyCopyTask]:
        sort_column = self._SUPPORTED_SORT_FIELDS.get(sort_by)
        if sort_column is None:
            raise ValueError(f"unsupported sort_by: {sort_by}")
        if sort_order.lower() not in self._SUPPORTED_SORT_ORDERS:
            raise ValueError(f"unsupported sort_order: {sort_order}")

        stmt = select(KellyCopyTask).where(KellyCopyTask.user_id == user_id)
        if status != "all":
            stmt = stmt.where(KellyCopyTask.task_status == status)

        ordered = sort_column.asc() if sort_order.lower() == "asc" else sort_column.desc()
        result = await session.execute(
            stmt.order_by(ordered, KellyCopyTask.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all())

    async def _get_task(self, session: AsyncSession, user_id: int, task_id: int) -> KellyCopyTask:
        task = (
            await session.execute(
                select(KellyCopyTask).where(
                    KellyCopyTask.id == task_id,
                    KellyCopyTask.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if task is None:
            raise ValueError(f"Kelly copy task {task_id} not found")
        return task

    async def _get_latest_events_map(
        self, session: AsyncSession, task_ids: list[int], *, window: str
    ) -> dict[int, KellyCopyTaskEvent]:
        if not task_ids:
            return {}
        stmt = select(KellyCopyTaskEvent).where(KellyCopyTaskEvent.task_id.in_(task_ids))
        cutoff = self._window_cutoff(window)
        if cutoff is not None:
            stmt = stmt.where(KellyCopyTaskEvent.created_at >= cutoff)
        events = (
            await session.execute(
                stmt.order_by(KellyCopyTaskEvent.created_at.desc(), KellyCopyTaskEvent.id.desc())
            )
        ).scalars().all()
        latest: dict[int, KellyCopyTaskEvent] = {}
        for event in events:
            latest.setdefault(int(event.task_id), event)
        return latest

    async def _get_latest_portfolio_snapshot(
        self, session: AsyncSession, user_id: int
    ) -> KellyPortfolioSnapshot | None:
        try:
            return (
                await session.execute(
                    select(KellyPortfolioSnapshot)
                    .where(KellyPortfolioSnapshot.user_id == user_id)
                    .order_by(KellyPortfolioSnapshot.captured_at.desc(), KellyPortfolioSnapshot.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        except ProgrammingError:
            await session.rollback()
            return None

    async def _get_task_positions_map(
        self, session: AsyncSession, task_ids: list[int]
    ) -> dict[int, list[KellyTaskPosition]]:
        if not task_ids:
            return {}
        try:
            positions = (
                await session.execute(
                    select(KellyTaskPosition)
                    .where(KellyTaskPosition.task_id.in_(task_ids))
                    .order_by(KellyTaskPosition.updated_at.desc(), KellyTaskPosition.id.desc())
                )
            ).scalars().all()
        except ProgrammingError:
            await session.rollback()
            return {}
        mapping: dict[int, list[KellyTaskPosition]] = {}
        for position in positions:
            mapping.setdefault(int(position.task_id), []).append(position)
        return mapping

    async def _get_task_positions(
        self, session: AsyncSession, task_id: int
    ) -> list[KellyTaskPosition]:
        try:
            return list(
                (
                    await session.execute(
                        select(KellyTaskPosition)
                        .where(KellyTaskPosition.task_id == task_id)
                        .order_by(KellyTaskPosition.updated_at.desc(), KellyTaskPosition.id.desc())
                    )
                ).scalars().all()
            )
        except ProgrammingError:
            await session.rollback()
            return []

    async def _portfolio_truth_tables_available(self, session: AsyncSession) -> bool:
        rows = (
            await session.execute(
                text(
                    """
                    select table_name
                    from information_schema.tables
                    where table_schema = 'public'
                      and table_name = any(:tables)
                    """
                ),
                {"tables": list(self._PORTFOLIO_TRUTH_TABLES)},
            )
        ).all()
        return {row[0] for row in rows} == set(self._PORTFOLIO_TRUTH_TABLES)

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

    async def _get_target_wallet_metrics_map(
        self,
        session: AsyncSession,
        wallets: list[str],
    ) -> dict[str, dict[str, Any]]:
        if not wallets:
            return {}
        schema = await self._detect_polymarket_schema(session)
        if not schema:
            return {}
        profile_metric_columns = await self._profile_metric_columns_available(session, schema)
        if profile_metric_columns:
            rows = (
                await session.execute(
                    text(
                        f"""
                        select
                            proxy_wallet,
                            user_name,
                            x_username,
                            profile_image,
                            coalesce(verified_badge, false) as verified_badge,
                            kelly_roi_30d as roi_30d_pct,
                            kelly_win_rate_30d as win_rate
                        from {schema}.polymarket_user_profiles
                        where proxy_wallet = any(:wallets)
                        """
                    ),
                    {"wallets": wallets},
                )
            ).mappings().all()
            return {
                str(row["proxy_wallet"]): {**dict(row), "metric_source": "profile_metrics"}
                for row in rows
            }
        try:
            rows = (
                await session.execute(
                    text(
                        f"""
                        with target_wallets as (
                            select unnest(:wallets::text[]) as proxy_wallet
                        ),
                        pnl_window as (
                            select
                                proxy_wallet,
                                max(case when rn_desc = 1 then pnl_value end) -
                                max(case when rn_asc = 1 then pnl_value end) as pnl_30d
                            from (
                                select
                                    proxy_wallet,
                                    pnl_value,
                                    row_number() over (partition by proxy_wallet order by point_at desc) as rn_desc,
                                    row_number() over (partition by proxy_wallet order by point_at asc) as rn_asc
                                from {schema}.polymarket_user_pnl_points
                                where time_range = '1M'
                                  and proxy_wallet = any(:wallets)
                            ) points
                            group by proxy_wallet
                        ),
                        trade_stats_30d as (
                            select
                                proxy_wallet,
                                sum(size * price) as total_volume_30d
                            from {schema}.polymarket_user_trades
                            where trade_timestamp >= now() - interval '30 days'
                              and proxy_wallet = any(:wallets)
                            group by proxy_wallet
                        ),
                        window_points as (
                            select
                                proxy_wallet,
                                point_at,
                                pnl_value
                            from {schema}.polymarket_user_pnl_points
                            where time_range = '1M'
                              and proxy_wallet = any(:wallets)
                              and point_at >= now() - interval '30 days'
                        ),
                        window_returns as (
                            select
                                proxy_wallet,
                                case
                                    when lag(pnl_value) over w is null then null
                                    when abs(lag(pnl_value) over w) < 1e-9 then null
                                    else (pnl_value - lag(pnl_value) over w)
                                         / nullif(abs(lag(pnl_value) over w), 0)
                                end as return_rate
                            from window_points
                            window w as (partition by proxy_wallet order by point_at)
                        ),
                        window_win_rate as (
                            select
                                proxy_wallet,
                                avg(case when return_rate > 0 then 1.0 else 0.0 end) as win_rate
                            from window_returns
                            where return_rate is not null
                            group by proxy_wallet
                        )
                        select
                            t.proxy_wallet,
                            p.user_name,
                            p.x_username,
                            p.profile_image,
                            coalesce(p.verified_badge, false) as verified_badge,
                            case
                                when ts.total_volume_30d > 0 then pw.pnl_30d / ts.total_volume_30d
                                else null
                            end as roi_30d_pct,
                            wr.win_rate
                        from target_wallets t
                        left join {schema}.polymarket_user_profiles p
                            on p.proxy_wallet = t.proxy_wallet
                        left join pnl_window pw
                            on pw.proxy_wallet = t.proxy_wallet
                        left join trade_stats_30d ts
                            on ts.proxy_wallet = t.proxy_wallet
                        left join window_win_rate wr
                            on wr.proxy_wallet = t.proxy_wallet
                        """
                    ),
                    {"wallets": wallets},
                )
            ).mappings().all()
        except ProgrammingError:
            await session.rollback()
            return {}
        return {
            str(row["proxy_wallet"]): {**dict(row), "metric_source": "approx_wallet_window"}
            for row in rows
        }

    async def _profile_metric_columns_available(self, session: AsyncSession, schema: str) -> bool:
        rows = (
            await session.execute(
                text(
                    """
                    select column_name
                    from information_schema.columns
                    where table_schema = :schema
                      and table_name = 'polymarket_user_profiles'
                      and column_name in ('kelly_roi_30d', 'kelly_win_rate_30d')
                    """
                ),
                {"schema": schema},
            )
        ).all()
        return {row[0] for row in rows} == {"kelly_roi_30d", "kelly_win_rate_30d"}

    def _build_task_payload(
        self,
        task: KellyCopyTask,
        latest_event: KellyCopyTaskEvent | None,
        positions: list[KellyTaskPosition],
        target_metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        config_snapshot = task.config_snapshot if isinstance(task.config_snapshot, dict) else {}
        task_truth = self._build_task_truth_snapshot(positions)
        target_metrics = target_metrics or {}
        display_name = (
            self._string_or_none(target_metrics.get("user_name"))
            or self._string_or_none(target_metrics.get("x_username"))
            or str(task.target_id)
        )
        roi_30d_pct = self._optional_float(target_metrics.get("roi_30d_pct"))
        win_rate_pct = self._optional_float(target_metrics.get("win_rate"))
        metric_source = self._string_or_none(target_metrics.get("metric_source"))
        return {
            "task_id": int(task.id),
            "target": {
                "target_type": str(task.target_type),
                "target_id": str(task.target_id),
                "display_name": display_name if str(task.target_type) == "wallet" else None,
                "ens_name": None,
                "avatar_url": self._string_or_none(target_metrics.get("profile_image")) if str(task.target_type) == "wallet" else None,
            },
            "task_status": str(task.task_status),
            "created_at": task.created_at,
            "updated_at": task.updated_at or task.created_at,
            "metrics": {
                "position_value": task_truth["position_value"],
                "task_pnl": task_truth["task_pnl"],
                "roi_30d_pct": roi_30d_pct,
                "win_rate_pct": win_rate_pct,
                "open_positions_count": task_truth["open_positions_count"],
                "recent_activity": None
                if latest_event is None
                else {
                    "event_type": str(latest_event.event_type),
                    "event_status": str(latest_event.event_status),
                    "text": None,
                    "occurred_at": latest_event.created_at,
                },
            },
            "config": {
                "copy_mode": config_snapshot.get("copy_mode"),
                "conviction_filter": config_snapshot.get("conviction_filter"),
                "min_per_trade": self._optional_float(config_snapshot.get("min_per_trade")),
                "max_per_trade": self._optional_float(config_snapshot.get("max_per_trade")),
                "buy_cost_cap": self._optional_float(config_snapshot.get("buy_cost_cap")),
                "max_price_deviation": self._optional_float(config_snapshot.get("max_price_deviation")),
                "price_range_min": self._optional_float(config_snapshot.get("price_range_min")),
                "price_range_max": self._optional_float(config_snapshot.get("price_range_max")),
                "copy_sell": config_snapshot.get("copy_sell"),
                "auto_tpsl": config_snapshot.get("auto_tpsl"),
                "no_auto_sell": config_snapshot.get("no_auto_sell"),
            },
            "truth_snapshot": task_truth,
            "positions": [self._build_position_payload(position) for position in positions],
            "field_support": {
                "position_value": "missing" if task_truth["source"] is None else "direct",
                "task_pnl": "missing" if task_truth["source"] is None else "direct",
                "roi_30d_pct": self._metric_field_support(roi_30d_pct, metric_source),
                "win_rate_pct": self._metric_field_support(win_rate_pct, metric_source),
                "open_positions_count": "missing" if task_truth["source"] is None else "direct",
                "recent_activity": "partial",
                "positions": "missing" if task_truth["source"] is None else "direct",
            },
        }

    def _build_task_truth_snapshot(self, positions: list[KellyTaskPosition]) -> dict[str, Any]:
        if not positions:
            return {
                "position_value": None,
                "task_pnl": None,
                "open_positions_count": None,
                "source": None,
                "captured_at": None,
            }

        open_positions = [p for p in positions if str(p.position_status or "").lower() == "open"]
        effective_positions = open_positions or positions
        position_value = sum(float(p.position_value_usdc or 0) for p in effective_positions)
        task_pnl = sum(float(p.unrealized_pnl_usdc or 0) for p in effective_positions)
        captured_at = max((p.updated_at for p in effective_positions if p.updated_at is not None), default=None)
        return {
            "position_value": position_value,
            "task_pnl": task_pnl,
            "open_positions_count": len(open_positions),
            "source": "task_positions",
            "captured_at": captured_at,
        }

    def _snapshot_field_support(self, snapshot: KellyPortfolioSnapshot | None, field_name: str) -> str:
        if snapshot is None:
            return "missing"
        return "direct" if getattr(snapshot, field_name, None) is not None else "missing"

    def _metric_field_support(self, value: float | None, source: str | None) -> str:
        if value is None:
            return "missing"
        if source == "profile_metrics":
            return "direct"
        return "partial"

    def _build_position_payload(self, position: KellyTaskPosition) -> dict[str, Any]:
        return {
            "position_id": int(position.id),
            "market_id": position.market_id,
            "condition_id": position.condition_id,
            "token_id": position.token_id,
            "market_title": position.market_title,
            "market_slug": position.market_slug,
            "event_slug": position.event_slug,
            "category": position.category,
            "outcome": position.outcome,
            "side": position.side,
            "position_size": self._optional_float(position.position_size),
            "avg_entry_price": self._optional_float(position.avg_entry_price),
            "last_trade_price": self._optional_float(position.last_trade_price),
            "mark_price": self._optional_float(position.mark_price),
            "cost_basis_usdc": self._optional_float(position.cost_basis_usdc),
            "position_value_usdc": self._optional_float(position.position_value_usdc),
            "unrealized_pnl_usdc": self._optional_float(position.unrealized_pnl_usdc),
            "realized_pnl_usdc": self._optional_float(position.realized_pnl_usdc),
            "opened_at": position.opened_at,
            "last_trade_at": position.last_trade_at,
            "closed_at": position.closed_at,
            "position_status": position.position_status,
            "valuation_source": position.valuation_source,
        }

    def _build_history_item(self, event: KellyCopyTaskEvent) -> dict[str, Any]:
        return {
            "id": int(event.id),
            "event_type": str(event.event_type),
            "event_status": str(event.event_status),
            "payload": event.payload if isinstance(event.payload, dict) else {},
            "created_at": event.created_at,
        }

    def _window_cutoff(self, window: str) -> datetime | None:
        now = datetime.now(UTC)
        normalized = (window or "all").lower()
        if normalized == "24h":
            return now - timedelta(hours=24)
        if normalized == "7d":
            return now - timedelta(days=7)
        if normalized == "30d":
            return now - timedelta(days=30)
        return None

    def _wallet_service_for(self, db: AsyncSession | None) -> KellyWalletService:
        if self.wallet_service is not None:
            return self.wallet_service
        return KellyWalletService(db=db)

    def _task_sync_service_for(self, db: AsyncSession | None) -> KellyExecutionTaskSyncService:
        if self.task_sync_service is not None:
            return self.task_sync_service
        return KellyExecutionTaskSyncService()

    def _execution_command_service_for(self, db: AsyncSession | None) -> KellyExecutionCommandService:
        if self.execution_command_service is not None:
            return self.execution_command_service
        return KellyExecutionCommandService()

    def _order_execution_service_for(self, db: AsyncSession | None) -> KellyOrderExecutionService:
        if self.order_execution_service is not None:
            return self.order_execution_service
        return KellyOrderExecutionService(wallet_service=self._wallet_service_for(db))

    @staticmethod
    def _is_uk_execution_provider(task: KellyCopyTask | Any) -> bool:
        return str(getattr(task, "execution_provider", "local") or "local") == "uk_polymarket"

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value in (None, ""):
            return None
        return str(value)

    @staticmethod
    def _optional_float(value: Any) -> float | None:
        if value in (None, ""):
            return None
        return float(value)
