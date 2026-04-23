"""Portfolio truth-layer orchestration entrypoints.

This module provides a narrow orchestration surface for rebuilding the
truth-layer tables without coupling callers to the eventual aggregation logic.
The initial version intentionally relies on injectable builders/stores so other
lanes can implement the real aggregation logic in parallel.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol, Sequence

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.portfolio import KellyPortfolioSnapshot, KellyTaskPosition
from app.kelly.services.portfolio.snapshots import KellyPortfolioSnapshotAggregator
from app.kelly.services.portfolio.task_positions import KellyTaskPositionsAggregator


@dataclass(slots=True)
class TaskPositionTruthRecord:
    """Normalized task-position truth payload ready for persistence."""

    task_id: int
    user_id: int
    target_type: str
    target_id: str
    market_id: str | None = None
    condition_id: str | None = None
    token_id: str | None = None
    market_title: str | None = None
    market_slug: str | None = None
    event_slug: str | None = None
    category: str | None = None
    outcome: str | None = None
    side: str | None = None
    position_size: Decimal | float | int = Decimal("0")
    avg_entry_price: Decimal | float | int | None = None
    last_trade_price: Decimal | float | int | None = None
    mark_price: Decimal | float | int | None = None
    cost_basis_usdc: Decimal | float | int | None = None
    position_value_usdc: Decimal | float | int | None = None
    unrealized_pnl_usdc: Decimal | float | int | None = None
    realized_pnl_usdc: Decimal | float | int | None = None
    opened_at: datetime | None = None
    last_trade_at: datetime | None = None
    closed_at: datetime | None = None
    position_status: str = "open"
    valuation_source: str | None = None
    snapshot_payload: dict[str, Any] | None = None


@dataclass(slots=True)
class PortfolioSnapshotTruthRecord:
    """Normalized portfolio summary truth payload ready for persistence."""

    user_id: int
    captured_at: datetime
    active_tasks_count: int = 0
    paused_tasks_count: int = 0
    stopped_tasks_count: int | None = None
    positions_count: int | None = None
    allocated_capital_usdc: Decimal | float | int | None = None
    positions_value_usdc: Decimal | float | int | None = None
    available_usdc_balance: Decimal | float | int | None = None
    account_value_usdc: Decimal | float | int | None = None
    unrealized_pnl_usdc: Decimal | float | int | None = None
    realized_pnl_usdc: Decimal | float | int | None = None
    total_pnl_usdc: Decimal | float | int | None = None
    roi_pct: Decimal | float | int | None = None
    snapshot_source: str | None = None
    snapshot_payload: dict[str, Any] | None = None


class TaskPositionTruthBuilderProtocol(Protocol):
    async def build_task_positions(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> Sequence[TaskPositionTruthRecord]: ...


class PortfolioSnapshotTruthBuilderProtocol(Protocol):
    async def build_portfolio_snapshot(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> PortfolioSnapshotTruthRecord | None: ...


class TaskPositionTruthStoreProtocol(Protocol):
    async def replace_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        positions: Sequence[TaskPositionTruthRecord],
    ) -> int: ...


class PortfolioSnapshotTruthStoreProtocol(Protocol):
    async def write_snapshot(
        self,
        session: AsyncSession,
        snapshot: PortfolioSnapshotTruthRecord,
    ) -> KellyPortfolioSnapshot: ...


class PlaceholderTaskPositionTruthBuilder:
    """Default no-op builder until the real aggregation logic lands."""

    async def build_task_positions(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> Sequence[TaskPositionTruthRecord]:
        del session, user_id, captured_at
        return []


class PlaceholderPortfolioSnapshotTruthBuilder:
    """Default no-op snapshot builder until the real aggregation logic lands."""

    async def build_portfolio_snapshot(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> PortfolioSnapshotTruthRecord | None:
        del session, user_id, captured_at
        return None


class AggregatingTaskPositionTruthBuilder:
    """Adapter that reuses the task-position aggregator for truth rebuilds."""

    async def build_task_positions(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> Sequence[TaskPositionTruthRecord]:
        del captured_at
        aggregator = KellyTaskPositionsAggregator(db=session)
        positions = await aggregator.rebuild_for_user(user_id, persist=False)
        return [
            TaskPositionTruthRecord(
                task_id=int(position.task_id),
                user_id=int(position.user_id),
                target_type=str(position.target_type),
                target_id=str(position.target_id),
                market_id=position.market_id,
                condition_id=position.condition_id,
                token_id=position.token_id,
                market_title=position.market_title,
                market_slug=position.market_slug,
                event_slug=position.event_slug,
                category=position.category,
                outcome=position.outcome,
                side=position.side,
                position_size=position.position_size,
                avg_entry_price=position.avg_entry_price,
                last_trade_price=position.last_trade_price,
                mark_price=position.mark_price,
                cost_basis_usdc=position.cost_basis_usdc,
                position_value_usdc=position.position_value_usdc,
                unrealized_pnl_usdc=position.unrealized_pnl_usdc,
                realized_pnl_usdc=position.realized_pnl_usdc,
                opened_at=position.opened_at,
                last_trade_at=position.last_trade_at,
                closed_at=position.closed_at,
                position_status=str(position.position_status),
                valuation_source=position.valuation_source,
                snapshot_payload=position.snapshot_payload,
            )
            for position in positions
        ]


class AggregatingPortfolioSnapshotTruthBuilder:
    """Adapter that reuses the snapshot aggregator for truth rebuilds."""

    async def build_portfolio_snapshot(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> PortfolioSnapshotTruthRecord | None:
        aggregator = KellyPortfolioSnapshotAggregator(db=session)
        snapshot = await aggregator.build_snapshot(
            user_id,
            captured_at=captured_at,
            snapshot_source="task_positions",
        )
        return PortfolioSnapshotTruthRecord(
            user_id=int(snapshot.user_id),
            captured_at=snapshot.captured_at,
            active_tasks_count=int(snapshot.active_tasks_count or 0),
            paused_tasks_count=int(snapshot.paused_tasks_count or 0),
            stopped_tasks_count=None if snapshot.stopped_tasks_count is None else int(snapshot.stopped_tasks_count),
            positions_count=None if snapshot.positions_count is None else int(snapshot.positions_count),
            allocated_capital_usdc=snapshot.allocated_capital_usdc,
            positions_value_usdc=snapshot.positions_value_usdc,
            available_usdc_balance=snapshot.available_usdc_balance,
            account_value_usdc=snapshot.account_value_usdc,
            unrealized_pnl_usdc=snapshot.unrealized_pnl_usdc,
            realized_pnl_usdc=snapshot.realized_pnl_usdc,
            total_pnl_usdc=snapshot.total_pnl_usdc,
            roi_pct=snapshot.roi_pct,
            snapshot_source=snapshot.snapshot_source,
            snapshot_payload=snapshot.snapshot_payload,
        )


class SQLAlchemyTaskPositionTruthStore:
    """Replace task-position truth rows for a user in one transaction."""

    async def replace_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        positions: Sequence[TaskPositionTruthRecord],
    ) -> int:
        await session.execute(delete(KellyTaskPosition).where(KellyTaskPosition.user_id == user_id))
        for position in positions:
            session.add(KellyTaskPosition(**asdict(position)))
        await session.flush()
        return len(positions)


class SQLAlchemyPortfolioSnapshotTruthStore:
    """Append a captured portfolio snapshot row."""

    async def write_snapshot(
        self,
        session: AsyncSession,
        snapshot: PortfolioSnapshotTruthRecord,
    ) -> KellyPortfolioSnapshot:
        model = KellyPortfolioSnapshot(**asdict(snapshot))
        session.add(model)
        await session.flush()
        return model


class KellyPortfolioTruthService:
    """Coordinate rebuilding the portfolio truth layer."""

    def __init__(
        self,
        db: AsyncSession | None = None,
        *,
        task_position_builder: TaskPositionTruthBuilderProtocol | None = None,
        portfolio_snapshot_builder: PortfolioSnapshotTruthBuilderProtocol | None = None,
        task_position_store: TaskPositionTruthStoreProtocol | None = None,
        portfolio_snapshot_store: PortfolioSnapshotTruthStoreProtocol | None = None,
    ) -> None:
        self.db = db
        self.task_position_builder = task_position_builder or AggregatingTaskPositionTruthBuilder()
        self.portfolio_snapshot_builder = portfolio_snapshot_builder or AggregatingPortfolioSnapshotTruthBuilder()
        self.task_position_store = task_position_store or SQLAlchemyTaskPositionTruthStore()
        self.portfolio_snapshot_store = portfolio_snapshot_store or SQLAlchemyPortfolioSnapshotTruthStore()

    async def rebuild_task_positions_for_user(
        self,
        user_id: int,
        *,
        captured_at: datetime | None = None,
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._rebuild_task_positions_for_user(self.db, user_id, captured_at=captured_at)
        async with AsyncSessionLocal() as session:
            return await self._rebuild_task_positions_for_user(session, user_id, captured_at=captured_at)

    async def rebuild_portfolio_snapshot_for_user(
        self,
        user_id: int,
        *,
        captured_at: datetime | None = None,
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._rebuild_portfolio_snapshot_for_user(self.db, user_id, captured_at=captured_at)
        async with AsyncSessionLocal() as session:
            return await self._rebuild_portfolio_snapshot_for_user(session, user_id, captured_at=captured_at)

    async def rebuild_portfolio_truth_for_user(
        self,
        user_id: int,
        *,
        captured_at: datetime | None = None,
    ) -> dict[str, Any]:
        effective_captured_at = captured_at or datetime.now(UTC)
        if self.db is not None:
            return await self._rebuild_portfolio_truth_for_user(self.db, user_id, captured_at=effective_captured_at)
        async with AsyncSessionLocal() as session:
            return await self._rebuild_portfolio_truth_for_user(session, user_id, captured_at=effective_captured_at)

    async def _rebuild_task_positions_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime | None,
    ) -> dict[str, Any]:
        effective_captured_at = captured_at or datetime.now(UTC)
        positions = list(
            await self.task_position_builder.build_task_positions(
                session,
                user_id,
                captured_at=effective_captured_at,
            )
        )
        written = await self.task_position_store.replace_for_user(session, user_id, positions)
        await session.commit()
        return {
            "user_id": user_id,
            "captured_at": effective_captured_at,
            "positions_written": written,
            "builder": self.task_position_builder.__class__.__name__,
            "store": self.task_position_store.__class__.__name__,
        }

    async def _rebuild_portfolio_snapshot_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime | None,
    ) -> dict[str, Any]:
        effective_captured_at = captured_at or datetime.now(UTC)
        snapshot = await self.portfolio_snapshot_builder.build_portfolio_snapshot(
            session,
            user_id,
            captured_at=effective_captured_at,
        )
        if snapshot is None:
            return {
                "user_id": user_id,
                "captured_at": effective_captured_at,
                "snapshot_written": False,
                "builder": self.portfolio_snapshot_builder.__class__.__name__,
                "store": self.portfolio_snapshot_store.__class__.__name__,
            }
        model = await self.portfolio_snapshot_store.write_snapshot(session, snapshot)
        await session.commit()
        return {
            "user_id": user_id,
            "captured_at": effective_captured_at,
            "snapshot_written": True,
            "snapshot_id": getattr(model, "id", None),
            "builder": self.portfolio_snapshot_builder.__class__.__name__,
            "store": self.portfolio_snapshot_store.__class__.__name__,
        }

    async def _rebuild_portfolio_truth_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        captured_at: datetime,
    ) -> dict[str, Any]:
        positions_result = await self._rebuild_task_positions_for_user(session, user_id, captured_at=captured_at)
        snapshot_result = await self._rebuild_portfolio_snapshot_for_user(session, user_id, captured_at=captured_at)
        return {
            "user_id": user_id,
            "captured_at": captured_at,
            "task_positions": positions_result,
            "portfolio_snapshot": snapshot_result,
        }
