"""Tests for portfolio summary snapshot aggregation."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.portfolio.snapshots import KellyPortfolioSnapshotAggregator


def _scalars_result(values):
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    return result


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _task(**overrides):
    data = {
        "id": 1,
        "user_id": 42,
        "task_status": "running",
        "created_at": datetime(2026, 4, 20, 8, 0, tzinfo=UTC),
        "updated_at": datetime(2026, 4, 20, 8, 30, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _position(**overrides):
    data = {
        "id": 11,
        "task_id": 1,
        "user_id": 42,
        "position_status": "open",
        "cost_basis_usdc": Decimal("6.20"),
        "position_value_usdc": Decimal("6.80"),
        "unrealized_pnl_usdc": Decimal("0.60"),
        "realized_pnl_usdc": Decimal("0.20"),
        "updated_at": datetime(2026, 4, 20, 9, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _account(**overrides):
    data = {
        "id": 901,
        "user_id": 42,
        "collateral_ready_amount": Decimal("15.60"),
        "updated_at": datetime(2026, 4, 20, 9, 10, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_build_snapshot_aggregates_task_and_position_truth():
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalars_result(
                [
                    _task(id=1, task_status="running"),
                    _task(id=2, task_status="paused"),
                    _task(id=3, task_status="stopped"),
                ]
            ),
            _scalars_result(
                [
                    _position(id=11, position_status="open", cost_basis_usdc=Decimal("6.20"), position_value_usdc=Decimal("6.80"), unrealized_pnl_usdc=Decimal("0.60"), realized_pnl_usdc=Decimal("0.20")),
                    _position(id=12, position_status="open", cost_basis_usdc=Decimal("3.80"), position_value_usdc=Decimal("5.10"), unrealized_pnl_usdc=Decimal("1.30"), realized_pnl_usdc=Decimal("0.00")),
                    _position(id=13, position_status="closed", cost_basis_usdc=Decimal("9.00"), position_value_usdc=Decimal("0.00"), unrealized_pnl_usdc=Decimal("0.00"), realized_pnl_usdc=Decimal("2.50")),
                ]
            ),
            _scalar_result(_account()),
        ]
    )
    aggregator = KellyPortfolioSnapshotAggregator(db)

    snapshot = await aggregator.build_snapshot(42, snapshot_source="task_positions")

    assert snapshot.user_id == 42
    assert snapshot.active_tasks_count == 1
    assert snapshot.paused_tasks_count == 2
    assert snapshot.stopped_tasks_count == 1
    assert snapshot.positions_count == 2
    assert snapshot.allocated_capital_usdc == Decimal("10.00")
    assert snapshot.positions_value_usdc == Decimal("11.90")
    assert snapshot.unrealized_pnl_usdc == Decimal("1.90")
    assert snapshot.total_pnl_usdc == Decimal("2.10")
    assert snapshot.available_usdc_balance == Decimal("15.60")
    assert snapshot.account_value_usdc == Decimal("27.50")
    assert snapshot.snapshot_source == "task_positions"
    assert snapshot.captured_at == datetime(2026, 4, 20, 9, 0, tzinfo=UTC)
    assert snapshot.snapshot_payload == {
        "task_ids": [1, 2, 3],
        "position_ids": [11, 12, 13],
        "task_count": 3,
        "position_count": 3,
    }


@pytest.mark.asyncio
async def test_build_snapshot_falls_back_to_closed_positions_when_no_open_positions():
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalars_result([_task(id=1, task_status="running")]),
            _scalars_result(
                [
                    _position(
                        id=21,
                        position_status="closed",
                        cost_basis_usdc=Decimal("4.00"),
                        position_value_usdc=Decimal("0.00"),
                        unrealized_pnl_usdc=Decimal("0.00"),
                        realized_pnl_usdc=Decimal("1.20"),
                    )
                ]
            ),
            _scalar_result(None),
        ]
    )
    aggregator = KellyPortfolioSnapshotAggregator(db)

    snapshot = await aggregator.build_snapshot(42)

    assert snapshot.positions_count == 1
    assert snapshot.allocated_capital_usdc == Decimal("4.00")
    assert snapshot.positions_value_usdc == Decimal("0.00")
    assert snapshot.unrealized_pnl_usdc == Decimal("0.00")
    assert snapshot.total_pnl_usdc == Decimal("1.20")


@pytest.mark.asyncio
async def test_persist_snapshot_adds_and_flushes_snapshot():
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalars_result([_task(id=1, task_status="running")]),
            _scalars_result([_position(id=11)]),
            _scalar_result(_account()),
        ]
    )
    db.add = MagicMock()
    db.flush = AsyncMock()
    aggregator = KellyPortfolioSnapshotAggregator(db)

    snapshot = await aggregator.persist_snapshot(42)

    db.add.assert_called_once_with(snapshot)
    db.flush.assert_awaited_once()
    assert snapshot.user_id == 42
