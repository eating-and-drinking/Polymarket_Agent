"""Tests for KellyPortfolioService task-layer logic."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.portfolio.portfolio import KellyPortfolioService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _scalars_result(values):
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    return result


def _task(**overrides):
    data = {
        "id": 77,
        "user_id": 42,
        "target_type": "wallet",
        "target_id": "0xabc123",
        "task_status": "running",
        "config_snapshot": {
            "copy_mode": "fixed_amount",
            "conviction_filter": "standard",
            "min_per_trade": 0.1,
            "max_per_trade": 2.5,
            "buy_cost_cap": 15.0,
            "max_price_deviation": 5.0,
            "price_range_min": 0.01,
            "price_range_max": 1.0,
            "copy_sell": True,
            "auto_tpsl": False,
            "no_auto_sell": False,
        },
        "config_source": "user_default",
        "created_at": datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        "updated_at": datetime(2026, 4, 18, 0, 25, tzinfo=UTC),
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
        "payload": {"market": "Trump Election 2028"},
        "created_at": datetime(2026, 4, 18, 0, 25, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _position(**overrides):
    data = {
        "id": 11,
        "task_id": 77,
        "user_id": 42,
        "market_id": "mkt-1",
        "condition_id": "cond-1",
        "token_id": "tok-1",
        "market_title": "Trump Election 2028",
        "market_slug": "trump-election-2028",
        "event_slug": "election-2028",
        "category": "Politics",
        "outcome": "YES",
        "side": "BUY",
        "position_size": 10,
        "avg_entry_price": 0.62,
        "last_trade_price": 0.62,
        "mark_price": 0.68,
        "cost_basis_usdc": 6.2,
        "position_value_usdc": 6.8,
        "unrealized_pnl_usdc": 0.6,
        "realized_pnl_usdc": 0.0,
        "opened_at": datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        "last_trade_at": datetime(2026, 4, 18, 0, 25, tzinfo=UTC),
        "closed_at": None,
        "position_status": "open",
        "valuation_source": "mark",
        "updated_at": datetime(2026, 4, 18, 0, 25, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _snapshot(**overrides):
    data = {
        "id": 1,
        "user_id": 42,
        "allocated_capital_usdc": 28.4,
        "positions_value_usdc": 12.8,
        "available_usdc_balance": 15.6,
        "account_value_usdc": 28.4,
        "unrealized_pnl_usdc": 4.3,
        "total_pnl_usdc": 4.3,
        "snapshot_source": "task_positions",
        "captured_at": datetime(2026, 4, 18, 0, 30, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _account(**overrides):
    data = {
        "id": 301,
        "user_id": 42,
        "updated_at": datetime(2026, 4, 18, 0, 30, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_get_portfolio_summary_view_counts_running_and_paused_tasks():
    db = AsyncMock()
    db.scalar = AsyncMock(side_effect=[3, 2])
    db.execute = AsyncMock(return_value=_scalar_result(_snapshot()))
    service = KellyPortfolioService(db=db)
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)

    payload = await service.get_portfolio_summary_view(42)

    assert payload["active_tasks_count"] == 3
    assert payload["paused_tasks_count"] == 2
    assert payload["allocated_capital"] == 28.4
    assert payload["unrealized_pnl"] == 4.3
    assert payload["usdc_balance"] == 15.6
    assert payload["field_support"]["allocated_capital"] == "direct"
    assert payload["field_support"]["usdc_balance"] == "direct"


@pytest.mark.asyncio
async def test_get_portfolio_task_view_builds_task_payload():
    db = AsyncMock()
    task = _task()
    latest_event = _event()
    position = _position()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalars_result([latest_event]),
            _scalars_result([position]),
        ]
    )
    service = KellyPortfolioService(db=db)
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)
    service._get_target_wallet_metrics_map = AsyncMock(
        return_value={
            "0xabc123": {
                "user_name": "AlphaTrader",
                "x_username": "alpha",
                "profile_image": "https://img/alpha.png",
                "roi_30d_pct": 0.42,
                "win_rate": 0.67,
                "metric_source": "profile_metrics",
            }
        }
    )

    payload = await service.get_portfolio_task_view(42, 77)

    assert payload["task_id"] == 77
    assert payload["target"]["target_id"] == "0xabc123"
    assert payload["target"]["display_name"] == "AlphaTrader"
    assert payload["target"]["avatar_url"] == "https://img/alpha.png"
    assert payload["metrics"]["position_value"] == 6.8
    assert payload["metrics"]["task_pnl"] == 0.6
    assert payload["metrics"]["roi_30d_pct"] == 0.42
    assert payload["metrics"]["win_rate_pct"] == 0.67
    assert payload["metrics"]["open_positions_count"] == 1
    assert payload["metrics"]["recent_activity"]["event_type"] == "copy_trade.executed"
    assert payload["config"]["copy_mode"] == "fixed_amount"
    assert payload["positions"][0]["market_title"] == "Trump Election 2028"
    assert payload["field_support"]["position_value"] == "direct"
    assert payload["field_support"]["roi_30d_pct"] == "direct"
    assert payload["field_support"]["win_rate_pct"] == "direct"


@pytest.mark.asyncio
async def test_get_portfolio_events_returns_paginated_items():
    db = AsyncMock()
    event = _event()
    db.scalar = AsyncMock(return_value=1)
    db.execute = AsyncMock(return_value=_scalars_result([event]))
    service = KellyPortfolioService(db=db)

    payload = await service.get_portfolio_events(42, page=1, page_size=20, window="all")

    assert payload["pagination"]["total"] == 1
    assert payload["items"][0]["event_type"] == "copy_trade.executed"


@pytest.mark.asyncio
async def test_update_portfolio_task_updates_config_snapshot():
    db = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    task = _task()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyPortfolioService(db=db)

    payload = await service.update_portfolio_task(42, 77, {"config_snapshot": {"copy_mode": "nav_adjusted"}})

    assert payload == {"task_id": 77, "updated": True, "config_snapshot": {"copy_mode": "nav_adjusted"}}
    assert task.config_snapshot == {"copy_mode": "nav_adjusted"}


@pytest.mark.asyncio
async def test_update_portfolio_task_syncs_uk_task_when_provider_is_uk():
    db = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    task = _task(
        execution_provider="uk_polymarket",
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
    )
    db.execute = AsyncMock(return_value=_scalar_result(task))
    task_sync_service = MagicMock()
    task_sync_service.sync_task = AsyncMock(
        return_value={"execution_task_id": "uk_task_001", "execution_status": "synced"}
    )
    service = KellyPortfolioService(db=db, task_sync_service=task_sync_service)

    payload = await service.update_portfolio_task(42, 77, {"config_snapshot": {"copy_mode": "nav_adjusted"}})

    assert payload["updated"] is True
    task_sync_service.sync_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_portfolio_task_does_not_persist_local_config_when_uk_sync_fails():
    db = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.rollback = AsyncMock()
    task = _task(
        execution_provider="uk_polymarket",
        execution_account_id="uk_acc_001",
        execution_task_id="uk_task_001",
    )
    original_snapshot = dict(task.config_snapshot)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    task_sync_service = MagicMock()
    task_sync_service.sync_task = AsyncMock(side_effect=RuntimeError("uk sync failed"))
    service = KellyPortfolioService(db=db, task_sync_service=task_sync_service)

    with pytest.raises(RuntimeError, match="uk sync failed"):
        await service.update_portfolio_task(42, 77, {"config_snapshot": {"copy_mode": "nav_adjusted"}})

    assert task.config_snapshot == original_snapshot
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_portfolio_task_returns_positions_closed_missing():
    db = AsyncMock()
    db.commit = AsyncMock()
    task = _task()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyPortfolioService(db=db)

    payload = await service.delete_portfolio_task(42, 77)

    assert payload["deleted"] is True
    assert payload["positions_closed"] is False
    assert payload["field_support"]["positions_closed"] == "missing"


@pytest.mark.asyncio
async def test_delete_portfolio_task_decommissions_remote_task_before_local_delete():
    db = AsyncMock()
    db.commit = AsyncMock()
    task = _task(execution_provider="uk_polymarket", execution_task_id="uk_task_001", execution_account_id="uk_acc_001")
    db.execute = AsyncMock(return_value=_scalar_result(task))
    command_service = MagicMock()
    command_service.decommission_task = AsyncMock(return_value={"accepted": True, "execution_status": "terminated"})
    service = KellyPortfolioService(db=db, execution_command_service=command_service)

    payload = await service.delete_portfolio_task(42, 77)

    assert payload["deleted"] is True
    command_service.decommission_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_portfolio_task_requires_close_positions_when_open_positions_exist():
    db = AsyncMock()
    task = _task()
    position = _position()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyPortfolioService(db=db)
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)
    service._get_task_positions = AsyncMock(return_value=[position])

    with pytest.raises(ValueError, match="Open positions exist"):
        await service.delete_portfolio_task(42, 77, close_positions=False)


@pytest.mark.asyncio
async def test_delete_portfolio_task_reports_close_submission_not_closed_positions():
    db = AsyncMock()
    db.commit = AsyncMock()
    task = _task()
    position = _position()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyPortfolioService(db=db)
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)
    service._get_task_positions = AsyncMock(return_value=[position])
    service._sell_portfolio_position = AsyncMock(
        return_value={
            "task_id": 77,
            "position_id": 11,
            "submitted": True,
            "order_id": "ord-1",
            "tx_hash": "0xabc",
            "field_support": {"submitted": "direct"},
        }
    )

    payload = await service.delete_portfolio_task(42, 77, close_positions=True)

    assert payload["deleted"] is True
    assert payload["positions_closed"] is False
    assert payload["field_support"]["positions_closed"] == "partial"
    assert payload["positions_close_submitted"] is True
    assert payload["positions_close_submission_count"] == 1


@pytest.mark.asyncio
async def test_sell_portfolio_position_executes_real_sell_order():
    db = AsyncMock()
    task = _task()
    position = _position()
    account = _account()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(position),
            _scalar_result(account),
        ]
    )
    wallet_service = MagicMock()
    order_execution_service = MagicMock()
    order_execution_service.execute_task_order = AsyncMock(
        return_value={"orderID": "ord-1", "transaction_hash": "0xabc"}
    )
    service = KellyPortfolioService(
        db=db,
        wallet_service=wallet_service,
        order_execution_service=order_execution_service,
    )
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)

    payload = await service.sell_portfolio_position(42, 77, 11, {"price": None, "size": None})

    assert payload["submitted"] is True
    assert payload["order_id"] == "ord-1"
    assert payload["tx_hash"] == "0xabc"
    order_execution_service.execute_task_order.assert_awaited_once_with(
        77,
        polymarket_account_id=301,
        token_id="tok-1",
        price=0.68,
        size=10.0,
        side="SELL",
        market="Trump Election 2028",
        outcome="YES",
        source="PORTFOLIO_POSITION(11)",
    )


@pytest.mark.asyncio
async def test_sell_portfolio_position_routes_uk_provider_to_execution_command_service():
    db = AsyncMock()
    task = _task(
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
    )
    position = _position()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(position),
        ]
    )
    command_service = MagicMock()
    command_service.submit_order = AsyncMock(return_value={"accepted": True, "execution_status": "accepted"})
    service = KellyPortfolioService(
        db=db,
        execution_command_service=command_service,
    )
    service._portfolio_truth_tables_available = AsyncMock(return_value=True)

    payload = await service.sell_portfolio_position(42, 77, 11, {"price": None, "size": None})

    assert payload["submitted"] is True
    assert payload["order_id"] is None
    assert payload["tx_hash"] is None
    command_service.submit_order.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifecycle_actions_delegate_to_wallet_service():
    wallet_service = MagicMock()
    wallet_service.stop_copy_task = AsyncMock(
        return_value={"task_id": 77, "task_status": "stopped", "last_event_type": "copy_task.stopped", "last_event_status": "stopped", "updated_at": None}
    )
    wallet_service.start_copy_task = AsyncMock(
        return_value={"task_id": 77, "task_status": "running", "last_event_type": "copy_task.started", "last_event_status": "running", "updated_at": None}
    )
    service = KellyPortfolioService(db=AsyncMock(), wallet_service=wallet_service)

    paused = await service.pause_portfolio_task(42, 77)
    resumed = await service.resume_portfolio_task(42, 77)
    restarted = await service.restart_portfolio_task(42, 77)

    assert paused["task_status"] == "stopped"
    assert resumed["task_status"] == "running"
    assert restarted["task_status"] == "running"
