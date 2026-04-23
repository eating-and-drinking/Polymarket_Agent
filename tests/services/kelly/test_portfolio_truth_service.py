"""Tests for Kelly portfolio truth orchestration service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.kelly.services.portfolio.truth import (
    AggregatingPortfolioSnapshotTruthBuilder,
    AggregatingTaskPositionTruthBuilder,
    KellyPortfolioTruthService,
    PortfolioSnapshotTruthRecord,
    TaskPositionTruthRecord,
)


@dataclass
class FakeTaskPositionBuilder:
    records: list[TaskPositionTruthRecord]

    async def build_task_positions(self, session, user_id: int, *, captured_at: datetime):
        del session, user_id, captured_at
        return self.records


@dataclass
class FakePortfolioSnapshotBuilder:
    record: PortfolioSnapshotTruthRecord | None

    async def build_portfolio_snapshot(self, session, user_id: int, *, captured_at: datetime):
        del session, user_id, captured_at
        return self.record


class FakeTaskPositionStore:
    def __init__(self) -> None:
        self.calls: list[tuple[int, list[TaskPositionTruthRecord]]] = []

    async def replace_for_user(self, session, user_id: int, positions):
        del session
        copied = list(positions)
        self.calls.append((user_id, copied))
        return len(copied)


class FakePortfolioSnapshotStore:
    def __init__(self) -> None:
        self.calls: list[PortfolioSnapshotTruthRecord] = []

    async def write_snapshot(self, session, snapshot: PortfolioSnapshotTruthRecord):
        del session
        self.calls.append(snapshot)
        return SimpleNamespace(id=901)


def _position_record() -> TaskPositionTruthRecord:
    return TaskPositionTruthRecord(
        task_id=77,
        user_id=42,
        target_type="wallet",
        target_id="0xabc123",
        condition_id="cond-1",
        token_id="tok-1",
        market_title="Trump Election 2028",
        outcome="YES",
        position_size=10,
        avg_entry_price=0.62,
        mark_price=0.68,
        position_value_usdc=6.8,
        unrealized_pnl_usdc=0.6,
        valuation_source="mark",
    )


def _snapshot_record(captured_at: datetime) -> PortfolioSnapshotTruthRecord:
    return PortfolioSnapshotTruthRecord(
        user_id=42,
        captured_at=captured_at,
        active_tasks_count=3,
        paused_tasks_count=1,
        allocated_capital_usdc=28.4,
        positions_value_usdc=12.8,
        available_usdc_balance=15.6,
        account_value_usdc=28.4,
        unrealized_pnl_usdc=4.3,
        total_pnl_usdc=4.3,
        snapshot_source="task_positions",
    )


@pytest.mark.asyncio
async def test_rebuild_task_positions_for_user_persists_builder_output():
    captured_at = datetime(2026, 4, 21, 12, 0, tzinfo=UTC)
    session = AsyncMock()
    store = FakeTaskPositionStore()
    service = KellyPortfolioTruthService(
        db=session,
        task_position_builder=FakeTaskPositionBuilder([_position_record()]),
        task_position_store=store,
    )

    result = await service.rebuild_task_positions_for_user(42, captured_at=captured_at)

    assert result["positions_written"] == 1
    assert result["captured_at"] == captured_at
    assert result["builder"] == "FakeTaskPositionBuilder"
    assert store.calls[0][0] == 42
    assert store.calls[0][1][0].market_title == "Trump Election 2028"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rebuild_portfolio_snapshot_for_user_skips_empty_builder_result():
    captured_at = datetime(2026, 4, 21, 12, 5, tzinfo=UTC)
    session = AsyncMock()
    store = FakePortfolioSnapshotStore()
    service = KellyPortfolioTruthService(
        db=session,
        portfolio_snapshot_builder=FakePortfolioSnapshotBuilder(None),
        portfolio_snapshot_store=store,
    )

    result = await service.rebuild_portfolio_snapshot_for_user(42, captured_at=captured_at)

    assert result["snapshot_written"] is False
    assert result["captured_at"] == captured_at
    assert store.calls == []
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_rebuild_portfolio_truth_for_user_runs_positions_then_snapshot_with_same_timestamp():
    captured_at = datetime(2026, 4, 21, 12, 10, tzinfo=UTC)
    session = AsyncMock()
    position_store = FakeTaskPositionStore()
    snapshot_store = FakePortfolioSnapshotStore()
    service = KellyPortfolioTruthService(
        db=session,
        task_position_builder=FakeTaskPositionBuilder([_position_record(), _position_record()]),
        portfolio_snapshot_builder=FakePortfolioSnapshotBuilder(_snapshot_record(captured_at)),
        task_position_store=position_store,
        portfolio_snapshot_store=snapshot_store,
    )

    result = await service.rebuild_portfolio_truth_for_user(42, captured_at=captured_at)

    assert result["captured_at"] == captured_at
    assert result["task_positions"]["positions_written"] == 2
    assert result["portfolio_snapshot"]["snapshot_written"] is True
    assert result["portfolio_snapshot"]["snapshot_id"] == 901
    assert position_store.calls[0][1][0].user_id == 42
    assert snapshot_store.calls[0].captured_at == captured_at
    assert session.commit.await_count == 2


@pytest.mark.asyncio
async def test_default_truth_service_uses_real_aggregating_builders():
    service = KellyPortfolioTruthService(db=AsyncMock())

    assert isinstance(service.task_position_builder, AggregatingTaskPositionTruthBuilder)
    assert isinstance(service.portfolio_snapshot_builder, AggregatingPortfolioSnapshotTruthBuilder)
