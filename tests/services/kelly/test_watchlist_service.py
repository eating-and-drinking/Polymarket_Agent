"""Tests for KellyWatchlistService core logic."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.kelly.services.watchlist.watchlist import KellyWatchlistService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _scalars_result(values):
    result = MagicMock()
    result.scalars.return_value.all.return_value = values
    return result


def _mappings_result(values):
    result = MagicMock()
    result.mappings.return_value.all.return_value = values
    return result


def _watchlist_item(**overrides):
    data = {
        "id": 1,
        "user_id": 42,
        "proxy_wallet": "0xabc",
        "source": "manual_search",
        "note": None,
        "created_at": datetime(2026, 4, 20, 0, 0, tzinfo=UTC),
        "updated_at": datetime(2026, 4, 20, 0, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _alert_rule(**overrides):
    data = {
        "id": 1,
        "watchlist_item_id": 1,
        "alert_type": "large_trade",
        "enabled": True,
        "threshold_json": {"amount": 1000},
        "channel_json": {"in_app": {"enabled": True}, "telegram": {"enabled": False}},
        "created_at": datetime(2026, 4, 20, 0, 0, tzinfo=UTC),
        "updated_at": datetime(2026, 4, 20, 0, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_get_watchlist_summary_view_returns_expected_supported_fields():
    db = AsyncMock()
    db.scalar = AsyncMock(return_value=3)

    service = KellyWatchlistService(db)

    payload = await service.get_watchlist_summary_view(42)

    assert payload["tracked_entities_count"] == 3
    assert payload["supported_fields"]["address"] == "direct"
    assert payload["supported_fields"]["roi_30d_pct"] == "missing"


@pytest.mark.asyncio
async def test_create_watchlist_item_returns_existing_when_duplicate_found():
    existing = _watchlist_item(id=7, proxy_wallet="0xabc")
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(existing))

    service = KellyWatchlistService(db)

    payload = await service.create_watchlist_item(42, {"proxy_wallet": "0xAbC"})

    assert payload == {
        "watchlist_item_id": 7,
        "proxy_wallet": "0xabc",
        "created": False,
    }
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_delete_watchlist_item_raises_when_not_found():
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    service = KellyWatchlistService(db)

    with pytest.raises(ValueError, match="watchlist item not found"):
        await service.delete_watchlist_item(42, 99)


@pytest.mark.asyncio
async def test_get_watchlist_alerts_view_merges_saved_rules_into_defaults():
    item = _watchlist_item(id=1, proxy_wallet="0xabc")
    large_trade_rule = _alert_rule()
    pnl_change_rule = _alert_rule(
        id=2,
        alert_type="pnl_change",
        enabled=False,
        threshold_json={"amount": 500},
        channel_json={"in_app": {"enabled": True}, "telegram": {"enabled": True}},
    )
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(item),
            _scalars_result([large_trade_rule, pnl_change_rule]),
        ]
    )

    service = KellyWatchlistService(db)

    payload = await service.get_watchlist_alerts_view(42, 1)

    assert payload["watchlist_item_id"] == 1
    assert payload["target"]["proxy_wallet"] == "0xabc"
    assert payload["target"]["display_name"] is None
    assert payload["target"]["ens_name"] is None
    assert payload["alerts"]["large_trade"]["enabled"] is True
    assert payload["alerts"]["large_trade"]["threshold_amount"] == 1000.0
    assert payload["alerts"]["new_position"]["enabled"] is False
    assert payload["channels"]["in_app"]["enabled"] is True
    assert payload["channels"]["telegram"]["enabled"] is True


@pytest.mark.asyncio
async def test_build_watchlist_item_payload_preserves_missing_fields_and_direct_metrics():
    service = KellyWatchlistService()
    item = _watchlist_item(proxy_wallet="0xabc")
    row = {
        "proxy_wallet": "0xabc",
        "user_name": "Alpha",
        "x_username": "",
        "profile_image": "",
        "verified_badge": False,
        "total_pnl_all": Decimal("14705.36418769"),
        "trades_count": 908,
        "recent_fill_count": 20,
        "leaderboard_rank_all_pnl": 8032,
        "leaderboard_volume_all": Decimal("528406.34919000"),
        "trades_truncated": False,
        "last_seen_active_at": datetime(2026, 4, 15, 4, 15, 6, tzinfo=UTC),
        "pnl_change_30d": Decimal("123.45"),
    }

    payload = service._build_watchlist_item_payload(
        item,
        row,
        {"has_any_alert": True, "enabled_alert_count": 2},
    )

    assert payload["entity"]["display_name"] == "Alpha"
    assert payload["entity"]["ens_name"] is None
    assert payload["metrics"]["total_pnl_all"] == 14705.36418769
    assert payload["metrics"]["roi_30d_pct"] is None
    assert payload["metrics"]["pnl_change_30d"] == 123.45
    assert payload["field_support"]["total_pnl_all"] == "direct"
    assert payload["field_support"]["roi_30d_pct"] == "missing"
    assert payload["alert_summary"]["enabled_alert_count"] == 2


@pytest.mark.asyncio
async def test_update_watchlist_alerts_creates_missing_rules_and_commits():
    item = _watchlist_item(id=1, proxy_wallet="0xabc")
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(item),
            _scalars_result([]),
        ]
    )
    db.commit = AsyncMock()

    service = KellyWatchlistService(db)

    payload = await service.update_watchlist_alerts(
        42,
        1,
        {
            "alerts": {
                "large_trade": {"enabled": True, "threshold_amount": 1000},
                "pnl_change": {"enabled": True, "threshold_amount": 500},
            },
            "channels": {
                "in_app": {"enabled": True},
                "telegram": {"enabled": False},
            },
        },
    )

    assert payload == {"watchlist_item_id": 1, "saved": True}
    assert db.add.call_count == 2
    db.commit.assert_awaited_once()
