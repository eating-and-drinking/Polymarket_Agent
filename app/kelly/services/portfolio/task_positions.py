"""Aggregate Kelly copy-task events into task position truth records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.portfolio import KellyTaskPosition
from app.kelly.models.task import KellyCopyTask, KellyCopyTaskEvent


_DECIMAL_ZERO = Decimal("0")


@dataclass
class _PositionAccumulator:
    task_id: int
    user_id: int
    target_type: str
    target_id: str
    market_id: str | None
    condition_id: str | None
    token_id: str | None
    market_title: str | None
    market_slug: str | None
    event_slug: str | None
    category: str | None
    outcome: str | None
    side: str | None
    position_size: Decimal = _DECIMAL_ZERO
    avg_entry_price: Decimal | None = None
    last_trade_price: Decimal | None = None
    cost_basis_usdc: Decimal | None = None
    position_value_usdc: Decimal | None = None
    unrealized_pnl_usdc: Decimal | None = None
    realized_pnl_usdc: Decimal = _DECIMAL_ZERO
    opened_at: datetime | None = None
    last_trade_at: datetime | None = None
    closed_at: datetime | None = None
    position_status: str = "open"
    snapshot_payload: dict[str, Any] | None = None

    def apply_buy(self, *, size: Decimal, price: Decimal, occurred_at: datetime, payload: dict[str, Any]) -> None:
        cost_before = self.position_size * (self.avg_entry_price or _DECIMAL_ZERO)
        cost_after = cost_before + (size * price)
        self.position_size += size
        self.avg_entry_price = cost_after / self.position_size if self.position_size > _DECIMAL_ZERO else None
        self.cost_basis_usdc = self.position_size * self.avg_entry_price if self.avg_entry_price is not None else None
        self.last_trade_price = price
        self.position_value_usdc = self.position_size * price
        self.unrealized_pnl_usdc = (
            self.position_size * (price - self.avg_entry_price) if self.avg_entry_price is not None else None
        )
        self.position_status = "open"
        self.closed_at = None
        self.last_trade_at = occurred_at
        if self.opened_at is None:
            self.opened_at = occurred_at
        self.snapshot_payload = payload

    def apply_sell(self, *, size: Decimal, price: Decimal, occurred_at: datetime, payload: dict[str, Any]) -> None:
        if self.position_size <= _DECIMAL_ZERO or self.avg_entry_price is None:
            return
        sold_size = min(self.position_size, size)
        self.realized_pnl_usdc += sold_size * (price - self.avg_entry_price)
        self.position_size -= sold_size
        self.last_trade_price = price
        self.last_trade_at = occurred_at
        self.snapshot_payload = payload
        if self.position_size <= _DECIMAL_ZERO:
            self.position_size = _DECIMAL_ZERO
            self.cost_basis_usdc = _DECIMAL_ZERO
            self.position_value_usdc = _DECIMAL_ZERO
            self.unrealized_pnl_usdc = _DECIMAL_ZERO
            self.position_status = "closed"
            self.closed_at = occurred_at
            return
        self.position_value_usdc = self.position_size * price
        self.cost_basis_usdc = self.position_size * self.avg_entry_price
        self.unrealized_pnl_usdc = self.position_size * (price - self.avg_entry_price)
        self.position_status = "open"
        self.closed_at = None

    def to_record(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "user_id": self.user_id,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "market_id": self.market_id,
            "condition_id": self.condition_id,
            "token_id": self.token_id,
            "market_title": self.market_title,
            "market_slug": self.market_slug,
            "event_slug": self.event_slug,
            "category": self.category,
            "outcome": self.outcome,
            "side": self.side,
            "position_size": self.position_size,
            "avg_entry_price": self.avg_entry_price,
            "last_trade_price": self.last_trade_price,
            "cost_basis_usdc": self.cost_basis_usdc,
            "position_value_usdc": self.position_value_usdc,
            "unrealized_pnl_usdc": self.unrealized_pnl_usdc,
            "realized_pnl_usdc": self.realized_pnl_usdc,
            "opened_at": self.opened_at,
            "last_trade_at": self.last_trade_at,
            "closed_at": self.closed_at,
            "position_status": self.position_status,
            "valuation_source": "last_trade",
            "snapshot_payload": self.snapshot_payload,
        }


class KellyTaskPositionsAggregator:
    """Build minimal current task-position truth from executed copy-trade events."""

    _EXECUTED_EVENT_TYPES = {"copy_trade.executed"}
    _SUCCESS_STATUSES = {"completed", "success", "succeeded"}

    def __init__(self, db: AsyncSession | None = None):
        self.db = db

    async def rebuild_for_user(self, user_id: int, *, persist: bool = True) -> list[KellyTaskPosition]:
        if self.db is not None:
            return await self._rebuild_for_user(self.db, user_id, persist=persist)
        async with AsyncSessionLocal() as session:
            return await self._rebuild_for_user(session, user_id, persist=persist)

    async def rebuild_for_task(self, user_id: int, task_id: int, *, persist: bool = True) -> list[KellyTaskPosition]:
        if self.db is not None:
            return await self._rebuild_for_task(self.db, user_id, task_id, persist=persist)
        async with AsyncSessionLocal() as session:
            return await self._rebuild_for_task(session, user_id, task_id, persist=persist)

    async def _rebuild_for_user(self, session: AsyncSession, user_id: int, *, persist: bool) -> list[KellyTaskPosition]:
        tasks = await self._load_tasks(session, user_id)
        return await self._rebuild(session, tasks, persist=persist)

    async def _rebuild_for_task(
        self,
        session: AsyncSession,
        user_id: int,
        task_id: int,
        *,
        persist: bool,
    ) -> list[KellyTaskPosition]:
        tasks = await self._load_tasks(session, user_id, task_id=task_id)
        return await self._rebuild(session, tasks, persist=persist)

    async def _rebuild(
        self,
        session: AsyncSession,
        tasks: list[KellyCopyTask],
        *,
        persist: bool,
    ) -> list[KellyTaskPosition]:
        if not tasks:
            return []
        task_ids = [int(task.id) for task in tasks]
        events = await self._load_events(session, task_ids)
        records = self.aggregate_positions(tasks, events)
        positions = [KellyTaskPosition(**record) for record in records]
        if not persist:
            return positions

        await session.execute(delete(KellyTaskPosition).where(KellyTaskPosition.task_id.in_(task_ids)))
        session.add_all(positions)
        await session.commit()
        for position in positions:
            await session.refresh(position)
        return positions

    def aggregate_positions(
        self,
        tasks: Iterable[KellyCopyTask],
        events: Iterable[KellyCopyTaskEvent],
        *,
        include_closed: bool = True,
    ) -> list[dict[str, Any]]:
        task_map = {int(task.id): task for task in tasks}
        accumulators: dict[tuple[int, str, str, str, str], _PositionAccumulator] = {}

        sorted_events = sorted(
            (event for event in events if self._should_apply_event(event)),
            key=lambda item: (
                getattr(item, "occurred_at", None) or item.created_at or datetime.min,
                item.created_at or datetime.min,
                int(item.id),
            ),
        )

        for event in sorted_events:
            task = task_map.get(int(event.task_id))
            if task is None:
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            side = self._normalized_side(payload)
            if side not in {"BUY", "SELL"}:
                continue
            size = self._extract_decimal(payload, "size", "shares", "filled_size", "amount")
            price = self._extract_decimal(payload, "price", "avg_price", "average_price", "executed_price")
            if size is None or price is None or size <= _DECIMAL_ZERO or price < _DECIMAL_ZERO:
                continue

            key = self._position_identity(int(task.id), payload)
            accumulator = accumulators.get(key)
            if accumulator is None:
                accumulator = _PositionAccumulator(
                    task_id=int(task.id),
                    user_id=int(task.user_id),
                    target_type=str(task.target_type),
                    target_id=str(task.target_id),
                    market_id=self._extract_string(payload, "market_id", "marketId"),
                    condition_id=self._extract_string(payload, "condition_id", "conditionId"),
                    token_id=self._extract_string(payload, "token_id", "tokenId"),
                    market_title=self._extract_string(payload, "market", "market_name", "question", "title"),
                    market_slug=self._extract_string(payload, "market_slug", "marketSlug", "slug"),
                    event_slug=self._extract_string(payload, "event_slug", "eventSlug"),
                    category=self._extract_string(payload, "category"),
                    outcome=self._extract_string(payload, "outcome", "side_label"),
                    side=side,
                )
                accumulators[key] = accumulator

            occurred_at = getattr(event, "occurred_at", None) or event.created_at or datetime.utcnow()
            if side == "BUY":
                accumulator.apply_buy(size=size, price=price, occurred_at=occurred_at, payload=payload)
            else:
                accumulator.apply_sell(size=size, price=price, occurred_at=occurred_at, payload=payload)

        records = [item.to_record() for item in accumulators.values()]
        if include_closed:
            return records
        return [record for record in records if record["position_status"] == "open"]

    async def _load_tasks(self, session: AsyncSession, user_id: int, *, task_id: int | None = None) -> list[KellyCopyTask]:
        stmt = select(KellyCopyTask).where(KellyCopyTask.user_id == user_id)
        if task_id is not None:
            stmt = stmt.where(KellyCopyTask.id == task_id)
        result = await session.execute(stmt.order_by(KellyCopyTask.id.asc()))
        return list(result.scalars().all())

    async def _load_events(self, session: AsyncSession, task_ids: list[int]) -> list[KellyCopyTaskEvent]:
        result = await session.execute(
            select(KellyCopyTaskEvent)
            .where(KellyCopyTaskEvent.task_id.in_(task_ids))
            .order_by(
                KellyCopyTaskEvent.occurred_at.asc(),
                KellyCopyTaskEvent.created_at.asc(),
                KellyCopyTaskEvent.id.asc(),
            )
        )
        return list(result.scalars().all())

    def _should_apply_event(self, event: KellyCopyTaskEvent) -> bool:
        if str(event.event_type) not in self._EXECUTED_EVENT_TYPES:
            return False
        return str(event.event_status).lower() in self._SUCCESS_STATUSES

    @staticmethod
    def _position_identity(task_id: int, payload: dict[str, Any]) -> tuple[int, str, str, str, str]:
        condition_id = KellyTaskPositionsAggregator._extract_string(payload, "condition_id", "conditionId") or ""
        token_id = KellyTaskPositionsAggregator._extract_string(payload, "token_id", "tokenId") or ""
        outcome = KellyTaskPositionsAggregator._extract_string(payload, "outcome", "side_label") or ""
        market = KellyTaskPositionsAggregator._extract_string(payload, "market", "market_name", "question", "title") or ""
        return (task_id, condition_id, token_id, outcome, market)

    @staticmethod
    def _normalized_side(payload: dict[str, Any]) -> str | None:
        side = payload.get("side")
        if side in (None, ""):
            return None
        return str(side).upper()

    @staticmethod
    def _extract_string(payload: dict[str, Any], *keys: str) -> str | None:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return str(value)
        return None

    @staticmethod
    def _extract_decimal(payload: dict[str, Any], *keys: str) -> Decimal | None:
        for key in keys:
            value = payload.get(key)
            if value in (None, ""):
                continue
            try:
                return value if isinstance(value, Decimal) else Decimal(str(value))
            except (InvalidOperation, ValueError):
                continue
        return None
