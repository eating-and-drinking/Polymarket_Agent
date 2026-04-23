"""Tests for Kelly task-position truth aggregation."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.kelly.services.portfolio.task_positions import KellyTaskPositionsAggregator



def _task(**overrides):
    data = {
        "id": 77,
        "user_id": 42,
        "target_type": "wallet",
        "target_id": "0xabc123",
    }
    data.update(overrides)
    return SimpleNamespace(**data)



def _event(**overrides):
    data = {
        "id": 1,
        "task_id": 77,
        "user_id": 42,
        "event_type": "copy_trade.executed",
        "event_status": "completed",
        "payload": {
            "side": "BUY",
            "market": "Trump Election 2028",
            "outcome": "YES",
            "condition_id": "cond-1",
            "token_id": "tok-1",
            "price": "0.62",
            "size": "10",
            "market_slug": "trump-election-2028",
            "event_slug": "election-2028",
            "category": "Politics",
        },
        "created_at": datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)



def test_aggregate_positions_builds_open_position_from_buys_and_sell():
    aggregator = KellyTaskPositionsAggregator()
    task = _task()
    events = [
        _event(id=1, payload={**_event().payload, "price": "0.62", "size": "10", "side": "BUY"}),
        _event(id=2, created_at=datetime(2026, 4, 18, 0, 25, tzinfo=UTC), payload={**_event().payload, "price": "0.70", "size": "5", "side": "BUY"}),
        _event(id=3, created_at=datetime(2026, 4, 18, 0, 30, tzinfo=UTC), payload={**_event().payload, "price": "0.80", "size": "6", "side": "SELL"}),
    ]

    positions = aggregator.aggregate_positions([task], events)

    assert len(positions) == 1
    position = positions[0]
    assert position["task_id"] == 77
    assert position["user_id"] == 42
    assert position["target_type"] == "wallet"
    assert position["target_id"] == "0xabc123"
    assert position["condition_id"] == "cond-1"
    assert position["token_id"] == "tok-1"
    assert position["market_title"] == "Trump Election 2028"
    assert position["outcome"] == "YES"
    assert position["position_size"] == Decimal("9")
    assert position["avg_entry_price"] == Decimal("0.6466666666666666666666666667")
    assert position["cost_basis_usdc"] == Decimal("5.820000000000000000000000000")
    assert position["last_trade_price"] == Decimal("0.80")
    assert position["position_value_usdc"] == Decimal("7.20")
    assert position["unrealized_pnl_usdc"] == Decimal("1.380000000000000000000000000")
    assert position["position_status"] == "open"
    assert position["updated_at"] if "updated_at" in position else True


def test_aggregate_positions_prefers_occurred_at_over_created_at():
    aggregator = KellyTaskPositionsAggregator()
    task = _task()
    earlier_fill = _event(
        id=2,
        created_at=datetime(2026, 4, 22, 10, 35, tzinfo=UTC),
        occurred_at=datetime(2026, 4, 22, 10, 31, tzinfo=UTC),
        payload={**_event().payload, "price": "0.40", "size": "5", "side": "BUY"},
    )
    later_fill = _event(
        id=1,
        created_at=datetime(2026, 4, 22, 10, 32, tzinfo=UTC),
        occurred_at=datetime(2026, 4, 22, 10, 32, tzinfo=UTC),
        payload={**_event().payload, "price": "0.60", "size": "5", "side": "BUY"},
    )

    positions = aggregator.aggregate_positions([task], [later_fill, earlier_fill])

    assert positions[0]["avg_entry_price"] == Decimal("0.5")



def test_aggregate_positions_marks_flattened_position_closed():
    aggregator = KellyTaskPositionsAggregator()
    task = _task()
    events = [
        _event(id=1, payload={**_event().payload, "price": "0.50", "size": "4", "side": "BUY"}),
        _event(id=2, created_at=datetime(2026, 4, 18, 0, 22, tzinfo=UTC), payload={**_event().payload, "price": "0.75", "size": "4", "side": "SELL"}),
    ]

    positions = aggregator.aggregate_positions([task], events)

    assert len(positions) == 1
    position = positions[0]
    assert position["position_size"] == Decimal("0")
    assert position["cost_basis_usdc"] == Decimal("0")
    assert position["position_value_usdc"] == Decimal("0")
    assert position["unrealized_pnl_usdc"] == Decimal("0")
    assert position["position_status"] == "closed"
    assert position["closed_at"] == datetime(2026, 4, 18, 0, 22, tzinfo=UTC)



def test_aggregate_positions_ignores_non_executed_and_invalid_events():
    aggregator = KellyTaskPositionsAggregator()
    task = _task()
    events = [
        _event(id=1, event_type="copy_trade.queued", payload={**_event().payload, "size": "10"}),
        _event(id=2, event_status="failed", payload={**_event().payload, "size": "10"}),
        _event(id=3, payload={**_event().payload, "size": ""}),
        _event(id=4, payload={**_event().payload, "price": "bad", "size": "10"}),
    ]

    positions = aggregator.aggregate_positions([task], events)

    assert positions == []


@pytest.mark.asyncio
async def test_rebuild_for_task_persists_positions_into_truth_table():
    db = type("FakeDB", (), {})()
    task = _task()
    events = [
        _event(id=1, payload={**_event().payload, "price": "0.62", "size": "10", "side": "BUY"}),
    ]

    execute_calls = []
    refreshed = []
    added = []

    async def _execute(stmt):
        execute_calls.append(stmt)
        index = len(execute_calls)
        if index == 1:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [task]))
        if index == 2:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: events))
        return SimpleNamespace()

    async def _commit():
        return None

    async def _refresh(item):
        refreshed.append(item)

    def _add_all(items):
        added.extend(items)

    db.execute = _execute
    db.commit = _commit
    db.refresh = _refresh
    db.add_all = _add_all

    aggregator = KellyTaskPositionsAggregator(db=db)
    positions = await aggregator.rebuild_for_task(42, 77, persist=True)

    assert len(positions) == 1
    assert len(added) == 1
    assert added[0].task_id == 77
    assert added[0].position_status == "open"
    assert refreshed == positions
