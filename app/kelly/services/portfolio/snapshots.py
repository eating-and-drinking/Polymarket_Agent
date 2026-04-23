"""Portfolio summary snapshot aggregation helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.kelly.models.wallet import KellyPolymarketAccount
from app.kelly.models.portfolio import KellyPortfolioSnapshot, KellyTaskPosition
from app.kelly.models.task import KellyCopyTask


class KellyPortfolioSnapshotAggregator:
    """Aggregate portfolio summary truth data from tasks and task positions."""

    _ACTIVE_STATUSES = {"running", "active"}
    _PAUSED_STATUSES = {"paused", "stopped"}
    _STOPPED_STATUSES = {"stopped"}
    _OPEN_POSITION_STATUSES = {"open"}

    def __init__(self, db: AsyncSession):
        self.db = db

    async def build_snapshot(
        self,
        user_id: int,
        *,
        captured_at: datetime | None = None,
        snapshot_source: str = "task_positions",
    ) -> KellyPortfolioSnapshot:
        tasks = await self._load_tasks(user_id)
        positions = await self._load_positions(user_id)
        account = await self._load_polymarket_account(user_id)

        active_tasks_count = self._count_tasks(tasks, self._ACTIVE_STATUSES)
        paused_tasks_count = self._count_tasks(tasks, self._PAUSED_STATUSES)
        stopped_tasks_count = self._count_tasks(tasks, self._STOPPED_STATUSES)

        effective_positions = self._effective_positions(positions)
        allocated_capital_usdc = self._sum_decimal(effective_positions, "cost_basis_usdc")
        positions_value_usdc = self._sum_decimal(effective_positions, "position_value_usdc")
        unrealized_pnl_usdc = self._sum_decimal(effective_positions, "unrealized_pnl_usdc")
        realized_pnl_usdc = self._sum_decimal(effective_positions, "realized_pnl_usdc")
        total_pnl_usdc = unrealized_pnl_usdc + realized_pnl_usdc
        available_usdc_balance = self._decimal_or_none(
            None if account is None else getattr(account, "collateral_ready_amount", None)
        )
        account_value_usdc = positions_value_usdc + (available_usdc_balance or Decimal("0"))

        snapshot = KellyPortfolioSnapshot(
            user_id=user_id,
            active_tasks_count=active_tasks_count,
            paused_tasks_count=paused_tasks_count,
            stopped_tasks_count=stopped_tasks_count,
            positions_count=len(effective_positions),
            allocated_capital_usdc=allocated_capital_usdc,
            positions_value_usdc=positions_value_usdc,
            available_usdc_balance=available_usdc_balance,
            account_value_usdc=account_value_usdc,
            unrealized_pnl_usdc=unrealized_pnl_usdc,
            realized_pnl_usdc=realized_pnl_usdc,
            total_pnl_usdc=total_pnl_usdc,
            roi_pct=None,
            snapshot_source=snapshot_source,
            snapshot_payload=self._build_snapshot_payload(tasks, positions),
            captured_at=captured_at or self._derive_captured_at(tasks, positions),
        )
        return snapshot

    async def persist_snapshot(
        self,
        user_id: int,
        *,
        captured_at: datetime | None = None,
        snapshot_source: str = "task_positions",
    ) -> KellyPortfolioSnapshot:
        snapshot = await self.build_snapshot(
            user_id,
            captured_at=captured_at,
            snapshot_source=snapshot_source,
        )
        self.db.add(snapshot)
        await self.db.flush()
        return snapshot

    async def _load_tasks(self, user_id: int) -> list[KellyCopyTask]:
        result = await self.db.execute(
            select(KellyCopyTask).where(KellyCopyTask.user_id == user_id)
        )
        return list(result.scalars().all())

    async def _load_positions(self, user_id: int) -> list[KellyTaskPosition]:
        result = await self.db.execute(
            select(KellyTaskPosition).where(KellyTaskPosition.user_id == user_id)
        )
        return list(result.scalars().all())

    async def _load_polymarket_account(self, user_id: int) -> KellyPolymarketAccount | None:
        result = await self.db.execute(
            select(KellyPolymarketAccount)
            .where(KellyPolymarketAccount.user_id == user_id)
            .order_by(KellyPolymarketAccount.updated_at.desc(), KellyPolymarketAccount.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    def _count_tasks(self, tasks: list[KellyCopyTask], statuses: set[str]) -> int:
        normalized_statuses = {status.lower() for status in statuses}
        return sum(1 for task in tasks if str(task.task_status or "").lower() in normalized_statuses)

    def _effective_positions(self, positions: list[KellyTaskPosition]) -> list[KellyTaskPosition]:
        open_positions = [
            position
            for position in positions
            if str(position.position_status or "").lower() in self._OPEN_POSITION_STATUSES
        ]
        return open_positions or positions

    def _sum_decimal(self, positions: list[KellyTaskPosition], field: str) -> Decimal:
        total = Decimal("0")
        for position in positions:
            value = getattr(position, field, None)
            if value in (None, ""):
                continue
            total += Decimal(str(value))
        return total

    @staticmethod
    def _decimal_or_none(value: Any) -> Decimal | None:
        if value in (None, ""):
            return None
        return Decimal(str(value))

    def _derive_captured_at(
        self,
        tasks: list[KellyCopyTask],
        positions: list[KellyTaskPosition],
    ) -> datetime:
        candidates = [
            timestamp
            for timestamp in (
                *(task.updated_at or task.created_at for task in tasks),
                *(position.updated_at for position in positions),
            )
            if timestamp is not None
        ]
        if candidates:
            return max(candidates)
        return datetime.now(UTC)

    def _build_snapshot_payload(
        self,
        tasks: list[KellyCopyTask],
        positions: list[KellyTaskPosition],
    ) -> dict[str, Any]:
        return {
            "task_ids": [int(task.id) for task in tasks if getattr(task, "id", None) is not None],
            "position_ids": [int(position.id) for position in positions if getattr(position, "id", None) is not None],
            "task_count": len(tasks),
            "position_count": len(positions),
        }
