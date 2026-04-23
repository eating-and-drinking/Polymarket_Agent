"""Task 3-5 tests for Kelly wallet creation and onboarding scheduling."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects import postgresql

from app.api.endpoints import hyperliquid_privy_auth as privy_auth_endpoint
from app.kelly.enums import KellyExecutionAuthStatus, KellyTradeReadyStatus, KellyWalletStatus
from app.kelly.errors import KellyCopyTaskTransitionError
from app.kelly.models.notification import KellyNotification, KellyNotificationDelivery
from app.kelly.services.wallet.wallet import KellyWalletService


def _scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _binding(**overrides):
    data = {
        "id": 11,
        "user_id": 42,
        "domain": "kelly",
        "purpose": "polymarket_trading",
        "wallet_provider": "privy",
        "wallet_kind": "embedded_evm",
        "privy_wallet_id": "privy-wallet-42",
        "wallet_address": "0xabc123",
        "chain_id": 1,
        "wallet_status": KellyWalletStatus.WALLET_READY.value,
        "is_active": True,
        "created_at": datetime(2026, 4, 18, 0, 0, tzinfo=UTC),
        "updated_at": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.asyncio
async def test_ensure_wallet_binding_creates_new_kelly_binding_when_missing():
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda binding: setattr(binding, "id", 99))

    privy_wallet_service = MagicMock()
    privy_wallet_service.create_wallet = AsyncMock(
        return_value={
            "id": "privy-wallet-42",
            "address": "0xABC123",
            "chain_type": "ethereum",
        }
    )

    service = KellyWalletService(db=db, privy_wallet_service=privy_wallet_service)

    binding = await service.ensure_wallet_binding(42)

    assert binding.id == 99
    assert binding.user_id == 42
    assert binding.privy_wallet_id == "privy-wallet-42"
    assert binding.wallet_address == "0xabc123"
    assert binding.wallet_status == KellyWalletStatus.WALLET_READY.value
    assert binding.is_active is True
    privy_wallet_service.create_wallet.assert_awaited_once_with(
        external_id="kelly-user-42-polymarket_trading",
        display_name="Kelly Wallet 42",
        chain_type="ethereum",
        idempotency_key="kelly-wallet-create-42-polymarket_trading",
    )
    db.add.assert_called_once()
    db.flush.assert_awaited_once()
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_ensure_wallet_binding_reuses_existing_active_binding():
    existing_binding = _binding(id=15, privy_wallet_id="privy-existing", wallet_address="0xready")

    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(return_value=_scalar_result(existing_binding))
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    privy_wallet_service = MagicMock()
    privy_wallet_service.create_wallet = AsyncMock()

    service = KellyWalletService(db=db, privy_wallet_service=privy_wallet_service)

    binding = await service.ensure_wallet_binding(42)

    assert binding is existing_binding
    privy_wallet_service.create_wallet.assert_not_awaited()
    db.add.assert_not_called()
    db.flush.assert_not_awaited()
    db.commit.assert_not_awaited()
    db.refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_ensure_wallet_binding_avoids_duplicate_active_wallets_on_conflict():
    existing_binding = _binding(id=16, privy_wallet_id="privy-existing", wallet_address="0xexisting")

    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(None),
            _scalar_result(existing_binding),
        ]
    )
    db.flush = AsyncMock(
        side_effect=IntegrityError(
            statement="INSERT INTO kelly_wallet_bindings ...",
            params={},
            orig=Exception("uq_kelly_wallet_binding_active"),
        )
    )
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.rollback = AsyncMock()

    privy_wallet_service = MagicMock()
    privy_wallet_service.create_wallet = AsyncMock(
        return_value={
            "id": "privy-wallet-42",
            "address": "0xABC123",
            "chain_type": "ethereum",
        }
    )

    service = KellyWalletService(db=db, privy_wallet_service=privy_wallet_service)

    binding = await service.ensure_wallet_binding(42)

    assert binding is existing_binding
    privy_wallet_service.create_wallet.assert_awaited_once()
    db.add.assert_called_once()
    db.flush.assert_awaited_once()
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()
    db.refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_ensure_wallet_binding_persists_wallet_failed_without_blocking_future_active_wallet():
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(None), _scalar_result(None)])
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda binding: setattr(binding, "id", 23))

    privy_wallet_service = MagicMock()
    privy_wallet_service.create_wallet = AsyncMock(side_effect=ValueError("privy unavailable"))

    service = KellyWalletService(db=db, privy_wallet_service=privy_wallet_service)

    with pytest.raises(ValueError, match="privy unavailable"):
        await service.ensure_wallet_binding(42)

    failed_binding = db.add.call_args.args[0]
    assert failed_binding.user_id == 42
    assert failed_binding.wallet_status == KellyWalletStatus.WALLET_FAILED.value
    assert failed_binding.is_active is False
    assert failed_binding.privy_wallet_id == "failed-kelly-user-42-polymarket_trading"
    assert failed_binding.wallet_address == "0x0000000000000000000000000000000000000000"
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_task4_views_return_stable_empty_projections_before_account_exists():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    service._get_active_binding = AsyncMock(return_value=None)
    service._get_wallet_bindings = AsyncMock(return_value=[])
    service._get_polymarket_account = AsyncMock(return_value=None)
    service._get_polymarket_accounts = AsyncMock(return_value={})

    onboarding = await service.get_onboarding_view(42)
    assets = await service.get_assets_view(42)

    assert onboarding["frontend_status"] == "creating"
    assert onboarding["wallet_status"] == KellyWalletStatus.WALLET_MISSING.value
    assert onboarding["enabled_status"] is None
    assert onboarding["funding_status"] is None
    assert onboarding["trade_ready_status"] is None

    assert assets["frontend_status"] == "creating"
    assert assets["available_balance"] is None
    assert assets["total_value"] is None
    assert assets["unrealized_pnl"] == 0.0
    assert assets["active_positions_count"] == 0
    assert assets["last_synced_at"] is None


@pytest.mark.asyncio
async def test_get_general_settings_view_returns_defaults_when_missing():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))

    async def _refresh(settings):
        settings.language = "en"
        settings.theme = "dark"
        settings.slippage_tolerance = "medium"
        settings.amount_per_transaction = 10
        settings.minimum_limit_usdc = 1000
        settings.slippage_value = 0.5
        settings.daily_trade_limit_usdc = 5000
        settings.max_drawdown_percent = 10
        settings.global_kill_switch = False

    db.refresh.side_effect = _refresh

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.get_general_settings_view(42)

    assert payload == {
        "language": "en",
        "theme": "dark",
        "slippage_tolerance": "medium",
        "amount_per_transaction": 10.0,
        "minimum_limit_usdc": 1000.0,
        "slippage_value": 0.5,
        "daily_trade_limit_usdc": 5000.0,
        "max_drawdown_percent": 10.0,
        "global_kill_switch": False,
    }


@pytest.mark.asyncio
async def test_update_general_settings_updates_existing_record():
    settings = SimpleNamespace(
        user_id=42,
        language="en",
        theme="dark",
        slippage_tolerance="medium",
        amount_per_transaction=10,
        minimum_limit_usdc=1000,
        slippage_value=0.5,
        daily_trade_limit_usdc=5000,
        max_drawdown_percent=10,
        global_kill_switch=False,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(settings))

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    payload = await service.update_general_settings(
        42,
        {
            "language": "zh",
            "theme": "light",
            "slippage_tolerance": "low",
            "amount_per_transaction": 5.0,
            "minimum_limit_usdc": 500.0,
            "slippage_value": 0.3,
            "daily_trade_limit_usdc": 3000.0,
            "max_drawdown_percent": 8.0,
            "global_kill_switch": True,
        },
    )

    assert payload["language"] == "zh"
    assert payload["theme"] == "light"
    assert payload["slippage_tolerance"] == "low"
    assert payload["amount_per_transaction"] == 5.0
    assert payload["minimum_limit_usdc"] == 500.0
    assert payload["slippage_value"] == 0.3
    assert payload["daily_trade_limit_usdc"] == 3000.0
    assert payload["max_drawdown_percent"] == 8.0
    assert payload["global_kill_switch"] is True


@pytest.mark.asyncio
async def test_get_telegram_binding_view_returns_unbound_state_when_missing():
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.get_telegram_binding_view(42)

    assert payload == {
        "is_bound": False,
        "telegram_chat_id": None,
        "telegram_user_id": None,
        "telegram_username": None,
        "binding_status": None,
        "bound_at": None,
    }


@pytest.mark.asyncio
async def test_start_telegram_binding_returns_bind_token_and_deep_link():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.start_telegram_binding(42, {"redirect_url": None})

    assert payload["bind_token"]
    assert payload["bot_username"] == "kelly_agent_bot"
    assert payload["deep_link"].startswith("https://t.me/kelly_agent_bot?start=")


@pytest.mark.asyncio
async def test_confirm_telegram_binding_marks_token_used_and_returns_binding():
    token = SimpleNamespace(
        user_id=42,
        bind_token="bind-token-123",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        used_at=None,
    )
    binding = None
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(token), _scalar_result(binding)])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.confirm_telegram_binding(
        42,
        {
            "bind_token": "bind-token-123",
            "telegram_chat_id": "123456",
            "telegram_user_id": "7890",
            "telegram_username": "kelly_user",
        },
    )

    assert payload["is_bound"] is True
    assert payload["telegram_chat_id"] == "123456"


@pytest.mark.asyncio
async def test_get_and_update_telegram_preferences_roundtrip():
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=True,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="22:00",
        quiet_hours_to="08:00",
        rate_limit="5/min",
        notify_deposit=True,
        notify_trade_ready=True,
        notify_order_placed=True,
        notify_trade_matched=True,
        notify_order_canceled=True,
        notify_withdraw=True,
        notify_errors=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(prefs))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    view = await service.get_telegram_preferences_view(42)
    assert view["trade_alerts"] is True
    assert view["quiet_hours_from"] == "22:00"

    updated = await service.update_telegram_preferences(
        42,
        {
            "trade_alerts": False,
            "risk_alerts": True,
            "market_updates": True,
            "session_summaries": True,
            "quiet_hours_from": "23:00",
            "quiet_hours_to": "07:00",
            "rate_limit": "10/min",
        },
    )
    assert updated["trade_alerts"] is False
    assert updated["market_updates"] is True
    assert updated["quiet_hours_from"] == "23:00"
    assert updated["rate_limit"] == "10/min"


@pytest.mark.asyncio
async def test_get_copy_config_view_returns_defaults_when_missing():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(None))

    async def _refresh(config):
        config.copy_mode = "fixed_amount"
        config.conviction_filter = "standard"
        config.min_per_trade = 0.1
        config.max_per_trade = 2.5
        config.buy_cost_cap = 15
        config.max_price_deviation = 5
        config.price_range_min = 0.01
        config.price_range_max = 1
        config.copy_sell = True
        config.auto_tpsl = False
        config.no_auto_sell = False
        config.authorization_period_days = 30
        config.auto_renew_authorization = False
        config.remind_before_authorization_expire = True

    db.refresh.side_effect = _refresh

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    payload = await service.get_copy_config_view(42)

    assert payload["copy_mode"] == "fixed_amount"
    assert payload["conviction_filter"] == "standard"
    assert payload["min_per_trade"] == 0.1
    assert payload["copy_sell"] is True
    assert payload["authorization_period_days"] == 30
    assert payload["auto_renew_authorization"] is False
    assert payload["remind_before_authorization_expire"] is True


@pytest.mark.asyncio
async def test_update_copy_config_updates_existing_record():
    config = SimpleNamespace(
        user_id=42,
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(config))

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    payload = await service.update_copy_config(
        42,
        {
            "copy_mode": "nav_adjusted",
            "conviction_filter": "strict",
            "min_per_trade": 0.2,
            "max_per_trade": 1.5,
            "buy_cost_cap": 10.0,
            "max_price_deviation": 3.0,
            "price_range_min": 0.05,
            "price_range_max": 0.95,
            "copy_sell": False,
            "auto_tpsl": True,
            "no_auto_sell": True,
            "authorization_period_days": 60,
            "auto_renew_authorization": True,
            "remind_before_authorization_expire": False,
        },
    )

    assert payload["copy_mode"] == "nav_adjusted"
    assert payload["conviction_filter"] == "strict"
    assert payload["copy_sell"] is False
    assert payload["auto_tpsl"] is True
    assert payload["authorization_period_days"] == 60
    assert payload["auto_renew_authorization"] is True
    assert payload["remind_before_authorization_expire"] is False


@pytest.mark.asyncio
async def test_get_copy_runtime_view_returns_latest_task_snapshot():
    task = SimpleNamespace(
        id=77,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        event_type="copy_task.created",
        event_status="completed",
        payload={"target_id": "0xabc123"},
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(event)])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.get_copy_runtime_view(42)

    assert payload["active_task_id"] == 77
    assert payload["active_task_status"] == "running"
    assert payload["config_snapshot"] == {"copy_mode": "fixed_amount"}
    assert payload["last_event_type"] == "copy_task.created"
    assert payload["last_event_status"] == "completed"


@pytest.mark.asyncio
async def test_get_copy_runtime_view_orders_by_fallback_event_timestamp():
    task = SimpleNamespace(
        id=77,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        event_type="copy_task.created",
        event_status="completed",
        payload={"target_id": "0xabc123"},
        occurred_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(event)])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    await service.get_copy_runtime_view(42)

    event_query = db.execute.await_args_list[1].args[0]
    compiled = str(event_query.compile(dialect=postgresql.dialect()))

    assert "coalesce(kelly_copy_task_events.occurred_at, kelly_copy_task_events.created_at) DESC" in compiled


@pytest.mark.asyncio
async def test_get_copy_config_recommendation_view_returns_default_based_recommendation():
    config = SimpleNamespace(
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(config))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.get_copy_config_recommendation_view(42)

    assert payload["recommended_config"]["copy_mode"] == "fixed_amount"
    assert payload["rationale"]


@pytest.mark.asyncio
async def test_create_copy_task_captures_default_config_snapshot():
    config = SimpleNamespace(
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda task: setattr(task, "id", 88))
    db.execute = AsyncMock(return_value=_scalar_result(config))
    execution_account_resolver = MagicMock()
    execution_account_resolver.resolve_active_execution_account = AsyncMock(return_value=None)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service.execution_account_resolver = execution_account_resolver

    payload = await service.create_copy_task(
        42,
        {
            "target_type": "wallet",
            "target_id": "0xabc123",
            "config_source": "user_default",
        },
    )

    assert payload["task_id"] == 88
    assert payload["target_type"] == "wallet"
    assert payload["config_source"] == "user_default"
    assert payload["config_snapshot"]["copy_mode"] == "fixed_amount"
    event_types = [call.args[0].event_type for call in db.add.call_args_list if hasattr(call.args[0], "event_type")]
    assert event_types == ["copy_task.created"]


@pytest.mark.asyncio
async def test_create_copy_task_triggers_portfolio_truth_refresh():
    config = SimpleNamespace(
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda task: setattr(task, "id", 88))
    db.execute = AsyncMock(return_value=_scalar_result(config))
    execution_account_resolver = MagicMock()
    execution_account_resolver.resolve_active_execution_account = AsyncMock(return_value=None)
    portfolio_truth_service = MagicMock()
    portfolio_truth_service.rebuild_portfolio_truth_for_user = AsyncMock(return_value={"ok": True})
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        portfolio_truth_service=portfolio_truth_service,
    )
    service.execution_account_resolver = execution_account_resolver

    await service.create_copy_task(
        42,
        {
            "target_type": "wallet",
            "target_id": "0xabc123",
            "config_source": "user_default",
        },
    )

    portfolio_truth_service.rebuild_portfolio_truth_for_user.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_create_copy_task_syncs_uk_execution_task_for_uk_provider():
    config = SimpleNamespace(
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda task: setattr(task, "id", 77))
    db.execute = AsyncMock(return_value=_scalar_result(config))
    execution_account_resolver = MagicMock()
    execution_account_resolver.resolve_active_execution_account = AsyncMock(
        return_value=SimpleNamespace(
            execution_account_id="uk_acc_001",
            execution_provider="uk_polymarket",
            execution_region="uk",
        )
    )
    task_sync_service = MagicMock()
    task_sync_service.sync_task = AsyncMock(
        return_value={"execution_task_id": "uk_task_001", "execution_status": "synced"}
    )
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        task_sync_service=task_sync_service,
        execution_account_resolver=execution_account_resolver,
    )

    payload = await service.create_copy_task(
        42,
        {
            "target_type": "wallet",
            "target_id": "0xabc123",
            "config_source": "user_default",
        },
    )

    assert payload["task_id"] == 77
    assert payload["execution_provider"] == "uk_polymarket"
    assert payload["execution_account_id"] == "uk_acc_001"
    assert payload["execution_task_id"] == "uk_task_001"
    task_sync_service.sync_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_copy_task_does_not_persist_local_task_when_uk_sync_fails():
    config = SimpleNamespace(
        copy_mode="fixed_amount",
        conviction_filter="standard",
        min_per_trade=0.1,
        max_per_trade=2.5,
        buy_cost_cap=15,
        max_price_deviation=5,
        price_range_min=0.01,
        price_range_max=1,
        copy_sell=True,
        auto_tpsl=False,
        no_auto_sell=False,
        authorization_period_days=30,
        auto_renew_authorization=False,
        remind_before_authorization_expire=True,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock(side_effect=lambda task: setattr(task, "id", 77))
    db.rollback = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(config))
    execution_account_resolver = MagicMock()
    execution_account_resolver.resolve_active_execution_account = AsyncMock(
        return_value=SimpleNamespace(
            execution_account_id="uk_acc_001",
            execution_provider="uk_polymarket",
            execution_region="uk",
        )
    )
    task_sync_service = MagicMock()
    task_sync_service.sync_task = AsyncMock(side_effect=RuntimeError("uk sync failed"))
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        task_sync_service=task_sync_service,
        execution_account_resolver=execution_account_resolver,
    )

    with pytest.raises(RuntimeError, match="uk sync failed"):
        await service.create_copy_task(
            42,
            {
                "target_type": "wallet",
                "target_id": "0xabc123",
                "config_source": "user_default",
            },
        )

    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_record_copy_task_event_updates_runtime_summary():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1"},
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(task), _scalar_result(event)])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1"},
    )

    assert payload["active_task_id"] == 77
    assert payload["active_task_status"] == "draft"
    assert payload["last_event_type"] == "copy_trade.executed"
    assert payload["last_event_status"] == "completed"
    assert payload["last_event_payload"] == {"order_id": "ord-1"}


@pytest.mark.asyncio
async def test_record_copy_task_event_triggers_portfolio_truth_refresh():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1"},
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(task), _scalar_result(event)])
    portfolio_truth_service = MagicMock()
    portfolio_truth_service.rebuild_portfolio_truth_for_user = AsyncMock(return_value={"ok": True})
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        portfolio_truth_service=portfolio_truth_service,
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1"},
    )

    portfolio_truth_service.rebuild_portfolio_truth_for_user.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_record_copy_task_event_creates_notification_for_copy_trade_executed():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=501,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.flush = AsyncMock(side_effect=lambda: None)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="22:00",
            quiet_hours_to="08:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    notification_types = [
        call.args[0].notification_type
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert notification_types == ["portfolio.trade_executed"]


@pytest.mark.asyncio
async def test_record_copy_task_event_bounds_notification_source_and_dedupe_for_long_reason():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    async def flush_side_effect():
        for call in db.add.call_args_list:
            obj = call.args[0]
            if hasattr(obj, "event_type") and getattr(obj, "id", None) is None:
                obj.id = 1001

    db.flush = AsyncMock(side_effect=flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="22:00",
            quiet_hours_to="08:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.failed",
            "last_event_status": "failed",
            "last_event_payload": {"reason": "x" * 2000},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.failed",
        event_status="failed",
        payload={"reason": "x" * 2000},
    )

    notifications = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert len(notifications) == 1
    assert len(notifications[0].source_id) <= 255
    assert len(notifications[0].dedupe_key) <= 255


@pytest.mark.asyncio
async def test_record_copy_task_event_uses_unique_dedupe_key_per_event_occurrence():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    event_ids = iter([1001, 1002])

    async def flush_side_effect():
        for call in db.add.call_args_list:
            obj = call.args[0]
            if hasattr(obj, "event_type") and getattr(obj, "id", None) is None:
                obj.id = next(event_ids)

    db.flush = AsyncMock(side_effect=flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="22:00",
            quiet_hours_to="08:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_task.started",
            "last_event_status": "running",
            "last_event_payload": {"target_id": "0xabc123"},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_task.started",
        event_status="running",
        payload={"target_id": "0xabc123"},
    )
    task.task_status = "stopped"
    await service.record_copy_task_event(
        77,
        event_type="copy_task.started",
        event_status="running",
        payload={"target_id": "0xabc123"},
    )

    dedupe_keys = [
        call.args[0].dedupe_key
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert len(dedupe_keys) == 2
    assert dedupe_keys[0] != dedupe_keys[1]
    assert "1001" in dedupe_keys[0]
    assert "1002" in dedupe_keys[1]


@pytest.mark.asyncio
async def test_record_copy_task_event_creates_in_app_and_skipped_telegram_deliveries_when_unbound():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=501,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=True,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="22:00",
        quiet_hours_to="08:00",
        rate_limit="5/min",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    def _flush_side_effect():
        for call in db.add.call_args_list:
            obj = call.args[0]
            if isinstance(obj, KellyNotification) and getattr(obj, "id", None) is None:
                obj.id = 901

    db.flush = AsyncMock(side_effect=_flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(return_value=prefs)
    service._get_telegram_binding = AsyncMock(return_value=None)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    deliveries = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotificationDelivery)
    ]
    assert [item.channel for item in deliveries] == ["in_app", "telegram"]
    assert [item.delivery_status for item in deliveries] == ["delivered", "skipped"]
    assert deliveries[1].status_reason == "telegram_unbound"


@pytest.mark.asyncio
async def test_record_copy_task_event_skips_telegram_delivery_when_trade_alerts_disabled():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=501,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=False,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="22:00",
        quiet_hours_to="08:00",
        rate_limit="5/min",
    )
    binding = SimpleNamespace(
        telegram_chat_id="123456",
        telegram_user_id="7890",
        telegram_username="kelly_user",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    def _flush_side_effect():
        for call in db.add.call_args_list:
            obj = call.args[0]
            if isinstance(obj, KellyNotification) and getattr(obj, "id", None) is None:
                obj.id = 902

    db.flush = AsyncMock(side_effect=_flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(return_value=prefs)
    service._get_telegram_binding = AsyncMock(return_value=binding)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    deliveries = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotificationDelivery)
    ]
    assert [item.channel for item in deliveries] == ["in_app", "telegram"]
    assert deliveries[1].delivery_status == "skipped"
    assert deliveries[1].status_reason == "preference_disabled"


@pytest.mark.asyncio
async def test_record_copy_task_event_queues_telegram_delivery_when_bound_and_enabled():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=True,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="00:00",
        quiet_hours_to="00:00",
        rate_limit="5/min",
    )
    binding = SimpleNamespace(
        telegram_chat_id="123456",
        telegram_user_id="7890",
        telegram_username="kelly_user",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    def _flush_side_effect():
        notification_id = 903
        delivery_id = 1903
        for call in db.add.call_args_list:
            obj = call.args[0]
            if isinstance(obj, KellyNotification) and getattr(obj, "id", None) is None:
                obj.id = notification_id
            if isinstance(obj, KellyNotificationDelivery) and getattr(obj, "id", None) is None:
                obj.id = delivery_id
                delivery_id += 1

    db.flush = AsyncMock(side_effect=_flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    telegram_dispatch_service = MagicMock()
    telegram_dispatch_service.send_notification = AsyncMock()
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        notification_dispatch_service=telegram_dispatch_service,
    )
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(return_value=prefs)
    service._get_telegram_binding = AsyncMock(return_value=binding)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    deliveries = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotificationDelivery)
    ]
    assert [item.channel for item in deliveries] == ["in_app", "telegram"]
    assert deliveries[1].delivery_status == "pending"
    assert deliveries[1].provider_message_id is None
    assert deliveries[1].attempt_count == 0
    telegram_dispatch_service.send_notification.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_copy_task_event_does_not_dispatch_or_fail_telegram_inside_transaction():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=True,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="00:00",
        quiet_hours_to="00:00",
        rate_limit="5/min",
    )
    binding = SimpleNamespace(
        telegram_chat_id="123456",
        telegram_user_id="7890",
        telegram_username="kelly_user",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    def _flush_side_effect():
        next_notification_id = 1000
        next_delivery_id = 2000
        for call in db.add.call_args_list:
            obj = call.args[0]
            if isinstance(obj, KellyNotification) and getattr(obj, "id", None) is None:
                obj.id = next_notification_id
                next_notification_id += 1
            if isinstance(obj, KellyNotificationDelivery) and getattr(obj, "id", None) is None:
                obj.id = next_delivery_id
                next_delivery_id += 1

    db.flush = AsyncMock(side_effect=_flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    telegram_dispatch_service = MagicMock()
    telegram_dispatch_service.send_notification = AsyncMock(side_effect=RuntimeError("telegram api down"))
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        notification_dispatch_service=telegram_dispatch_service,
    )
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(return_value=prefs)
    service._get_telegram_binding = AsyncMock(return_value=binding)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    deliveries = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotificationDelivery)
    ]
    notification_types = [
        call.args[0].notification_type
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert deliveries[1].delivery_status == "pending"
    assert deliveries[1].attempt_count == 0
    assert deliveries[1].status_reason is None
    assert deliveries[1].next_retry_at is None
    assert "notification.delivery_failed" not in notification_types
    telegram_dispatch_service.send_notification.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_copy_task_event_does_not_create_delivery_failed_notification_before_worker_dispatch():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    prefs = SimpleNamespace(
        user_id=42,
        trade_alerts=True,
        risk_alerts=True,
        market_updates=False,
        session_summaries=False,
        quiet_hours_from="00:00",
        quiet_hours_to="00:00",
        rate_limit="5/min",
    )
    binding = SimpleNamespace(
        telegram_chat_id="123456",
        telegram_user_id="7890",
        telegram_username="kelly_user",
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()

    def _flush_side_effect():
        next_notification_id = 1100
        next_delivery_id = 2100
        for call in db.add.call_args_list:
            obj = call.args[0]
            if isinstance(obj, KellyNotification) and getattr(obj, "id", None) is None:
                obj.id = next_notification_id
                next_notification_id += 1
            if isinstance(obj, KellyNotificationDelivery) and getattr(obj, "id", None) is None:
                obj.id = next_delivery_id
                next_delivery_id += 1

    db.flush = AsyncMock(side_effect=_flush_side_effect)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    telegram_dispatch_service = MagicMock()
    telegram_dispatch_service.send_notification = AsyncMock(side_effect=RuntimeError("telegram api down"))
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        notification_dispatch_service=telegram_dispatch_service,
    )
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(return_value=prefs)
    service._get_telegram_binding = AsyncMock(return_value=binding)
    service._get_copy_runtime_view = AsyncMock(
        return_value={
            "active_task_id": 77,
            "active_task_status": "draft",
            "last_event_type": "copy_trade.executed",
            "last_event_status": "completed",
            "last_event_payload": {"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
            "updated_at": None,
        }
    )

    await service.record_copy_task_event(
        77,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={"order_id": "ord-1", "side": "BUY", "amount_usdc": 250},
    )

    delivery_failed_notifications = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
        and call.args[0].notification_type == "notification.delivery_failed"
    ]
    assert delivery_failed_notifications == []
    telegram_dispatch_service.send_notification.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_copy_task_event_invalid_lifecycle_transition_does_not_emit_notification():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.flush = AsyncMock(side_effect=lambda: None)
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())
    service._notifications_table_available = AsyncMock(return_value=True)
    service._get_notification_preferences_for_delivery = AsyncMock(
        return_value=SimpleNamespace(
            user_id=42,
            trade_alerts=True,
            risk_alerts=True,
            market_updates=False,
            session_summaries=False,
            quiet_hours_from="22:00",
            quiet_hours_to="08:00",
            rate_limit="5/min",
        )
    )
    service._get_telegram_binding = AsyncMock(return_value=None)

    with pytest.raises(KellyCopyTaskTransitionError, match="cannot transition"):
        await service.record_copy_task_event(
            77,
            event_type="copy_task.failed",
            event_status="failed",
            payload={"reason": "runtime failed"},
        )

    notifications = [
        call.args[0]
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert notifications == []


@pytest.mark.asyncio
async def test_get_copy_task_events_view_returns_event_items():
    task = SimpleNamespace(id=77, user_id=42)
    event = SimpleNamespace(
        id=1,
        task_id=77,
        event_type="copy_task.created",
        event_status="completed",
        payload={"target_id": "0xabc123"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
    )
    events_result = MagicMock()
    events_result.scalars.return_value.all.return_value = [event]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), events_result])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.get_copy_task_events_view(42, 77)

    assert payload["items"][0]["event_type"] == "copy_task.created"
    assert payload["items"][0]["task_id"] == 77


@pytest.mark.asyncio
async def test_get_copy_task_events_view_orders_by_fallback_event_timestamp():
    task = SimpleNamespace(id=77, user_id=42)
    event = SimpleNamespace(
        id=1,
        task_id=77,
        event_type="copy_task.created",
        event_status="completed",
        payload={"target_id": "0xabc123"},
        source_system=None,
        source_event_id=None,
        dedupe_key=None,
        occurred_at=None,
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
    )
    events_result = MagicMock()
    events_result.scalars.return_value.all.return_value = [event]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), events_result])
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    await service.get_copy_task_events_view(42, 77)

    event_query = db.execute.await_args_list[1].args[0]
    compiled = str(event_query.compile(dialect=postgresql.dialect()))

    assert "coalesce(kelly_copy_task_events.occurred_at, kelly_copy_task_events.created_at) DESC" in compiled


@pytest.mark.asyncio
async def test_start_copy_task_records_started_event_and_updates_status():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=1,
        task_id=77,
        event_type="copy_task.started",
        event_status="running",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.start_copy_task(42, 77)

    assert payload["task_id"] == 77
    assert payload["task_status"] == "running"
    assert payload["last_event_type"] == "copy_task.started"


@pytest.mark.asyncio
async def test_start_copy_task_schedules_runtime_runner():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=1,
        task_id=77,
        event_type="copy_task.started",
        event_status="running",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    runtime_service = MagicMock()
    runtime_service.start_task = MagicMock(return_value=True)
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        runtime_service=runtime_service,
    )

    await service.start_copy_task(42, 77)

    runtime_service.start_task.assert_called_once_with(77)


@pytest.mark.asyncio
async def test_start_copy_task_uses_execution_command_service_for_uk_provider():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=1,
        task_id=77,
        event_type="copy_task.started",
        event_status="running",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(**{**task.__dict__, "task_status": "running"})
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    runtime_service = MagicMock()
    command_service = MagicMock()
    command_service.start_task = AsyncMock(return_value={"accepted": True, "execution_status": "accepted"})
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        runtime_service=runtime_service,
        execution_command_service=command_service,
    )

    payload = await service.start_copy_task(42, 77)

    assert payload["task_status"] == "running"
    command_service.start_task.assert_awaited_once()
    runtime_service.start_task.assert_not_called()


@pytest.mark.asyncio
async def test_start_copy_task_does_not_persist_local_transition_when_uk_command_fails():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    command_service = MagicMock()
    command_service.start_task = AsyncMock(side_effect=RuntimeError("uk unavailable"))
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        execution_command_service=command_service,
    )

    with pytest.raises(RuntimeError, match="uk unavailable"):
        await service.start_copy_task(42, 77)

    command_service.start_task.assert_awaited_once()
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_start_copy_task_rejects_invalid_transition_when_already_running():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    with pytest.raises(KellyCopyTaskTransitionError, match="cannot transition"):
        await service.start_copy_task(42, 77)


@pytest.mark.asyncio
async def test_start_copy_task_rejects_invalid_transition_for_uk_provider_before_remote_command():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    command_service = MagicMock()
    command_service.start_task = AsyncMock()
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        execution_command_service=command_service,
    )

    with pytest.raises(KellyCopyTaskTransitionError, match="cannot transition"):
        await service.start_copy_task(42, 77)

    command_service.start_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_copy_task_records_stopped_event_and_updates_status():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=2,
        task_id=77,
        event_type="copy_task.stopped",
        event_status="stopped",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="stopped",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    payload = await service.stop_copy_task(42, 77)

    assert payload["task_id"] == 77
    assert payload["task_status"] == "stopped"
    assert payload["last_event_type"] == "copy_task.stopped"


@pytest.mark.asyncio
async def test_stop_copy_task_cancels_runtime_runner():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=2,
        task_id=77,
        event_type="copy_task.stopped",
        event_status="stopped",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="stopped",
        target_type="wallet",
        target_id="0xabc123",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    runtime_service = MagicMock()
    runtime_service.stop_task = AsyncMock(return_value=True)
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        runtime_service=runtime_service,
    )

    await service.stop_copy_task(42, 77)

    runtime_service.stop_task.assert_awaited_once_with(77)


@pytest.mark.asyncio
async def test_stop_copy_task_uses_execution_command_service_for_uk_provider():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    event = SimpleNamespace(
        id=2,
        task_id=77,
        event_type="copy_task.stopped",
        event_status="stopped",
        payload={"target_id": "0xabc123"},
    )
    runtime_task = SimpleNamespace(**{**task.__dict__, "task_status": "stopped"})
    last_event_result = MagicMock()
    last_event_result.scalar_one_or_none.return_value = event
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(runtime_task),
            last_event_result,
        ]
    )
    runtime_service = MagicMock()
    runtime_service.stop_task = AsyncMock(return_value=True)
    command_service = MagicMock()
    command_service.stop_task = AsyncMock(return_value={"accepted": True, "execution_status": "paused"})
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        runtime_service=runtime_service,
        execution_command_service=command_service,
    )

    payload = await service.stop_copy_task(42, 77)

    assert payload["task_status"] == "stopped"
    command_service.stop_task.assert_awaited_once()
    runtime_service.stop_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_copy_task_does_not_persist_local_transition_when_uk_command_fails():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        config_source="user_default",
        config_snapshot={"copy_mode": "fixed_amount"},
        created_at=datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
        updated_at=None,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    command_service = MagicMock()
    command_service.stop_task = AsyncMock(side_effect=RuntimeError("uk unavailable"))
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        execution_command_service=command_service,
    )

    with pytest.raises(RuntimeError, match="uk unavailable"):
        await service.stop_copy_task(42, 77)

    command_service.stop_task.assert_awaited_once()
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_stop_copy_task_rejects_invalid_transition_when_draft():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    with pytest.raises(KellyCopyTaskTransitionError, match="cannot transition"):
        await service.stop_copy_task(42, 77)


@pytest.mark.asyncio
async def test_stop_copy_task_rejects_invalid_transition_for_uk_provider_before_remote_command():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="draft",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
    )
    db = AsyncMock()
    db.execute = AsyncMock(return_value=_scalar_result(task))
    command_service = MagicMock()
    command_service.stop_task = AsyncMock()
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        execution_command_service=command_service,
    )

    with pytest.raises(KellyCopyTaskTransitionError, match="cannot transition"):
        await service.stop_copy_task(42, 77)

    command_service.stop_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_copy_task_order_queues_request_for_running_task():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 1.0, "min_per_trade": 1, "max_per_trade": 20},
    )
    runtime_result = {
        "active_task_id": 77,
        "active_task_status": "running",
        "target_type": "wallet",
        "target_id": "0xabc123",
        "config_source": "user_default",
        "config_snapshot": {"copy_mode": "fixed_amount"},
        "last_event_type": "copy_trade.queued",
        "last_event_status": "pending",
        "last_event_payload": {"token_id": "123"},
        "updated_at": datetime(2026, 4, 18, 0, 20, tzinfo=UTC),
    }
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(SimpleNamespace(id=12, user_id=42)),
            _scalar_result(task),
            _scalar_result(task),
            _scalar_result(
                SimpleNamespace(
                    event_type="copy_trade.queued",
                    event_status="pending",
                    payload={"token_id": "123"},
                )
            ),
        ]
    )
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)
    service._get_copy_runtime_view = AsyncMock(return_value=runtime_result)

    payload = await service.submit_copy_task_order(
        42,
        77,
        {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        },
    )

    assert payload == {"task_id": 77, "accepted": True}
    runtime_service.submit_order_request.assert_awaited_once()
    queued_payload = runtime_service.submit_order_request.await_args.args[1]
    assert queued_payload["source"] == "COPY_TASK(0xabc123)"
    assert queued_payload["target_type"] == "wallet"
    assert queued_payload["target_id"] == "0xabc123"


@pytest.mark.asyncio
async def test_submit_copy_task_order_routes_uk_provider_to_execution_command_service():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        execution_provider="uk_polymarket",
        execution_task_id="uk_task_001",
        execution_account_id="uk_acc_001",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 1.0, "min_per_trade": 1, "max_per_trade": 20},
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _scalar_result(task),
            _scalar_result(SimpleNamespace(id=12, user_id=42)),
        ]
    )
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    command_service = MagicMock()
    command_service.submit_order = AsyncMock(return_value={"accepted": True, "execution_status": "accepted"})
    service = KellyWalletService(
        db=db,
        privy_wallet_service=MagicMock(),
        runtime_service=runtime_service,
        execution_command_service=command_service,
    )

    payload = await service.submit_copy_task_order(
        42,
        77,
        {
            "polymarket_account_id": 12,
            "token_id": "123",
            "price": 0.62,
            "size": 10,
            "side": "BUY",
        },
    )

    assert payload == {"task_id": 77, "accepted": True}
    command_service.submit_order.assert_awaited_once()
    runtime_service.submit_order_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_price_outside_snapshot_range():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 0.5, "min_per_trade": 1, "max_per_trade": 20},
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=42))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="maximum price range"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.62,
                "size": 10,
                "side": "BUY",
            },
        )


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_notional_outside_snapshot_limits():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 1.0, "min_per_trade": 10, "max_per_trade": 20},
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=42))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="minimum per trade"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.5,
                "size": 5,
                "side": "BUY",
            },
        )


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_foreign_polymarket_account():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 1.0, "min_per_trade": 1, "max_per_trade": 20},
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=99))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="not found"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.5,
                "size": 10,
                "side": "BUY",
            },
        )


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_when_runtime_queue_is_unavailable():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={"price_range_min": 0.1, "price_range_max": 1.0, "min_per_trade": 1, "max_per_trade": 20},
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=42))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=False)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="is not running"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.5,
                "size": 10,
                "side": "BUY",
            },
        )


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_when_buy_cost_cap_is_exceeded():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={
            "price_range_min": 0.1,
            "price_range_max": 1.0,
            "min_per_trade": 1,
            "max_per_trade": 20,
            "buy_cost_cap": 5,
        },
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=42))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="buy cost cap"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.5,
                "size": 12,
                "side": "BUY",
            },
        )


@pytest.mark.asyncio
async def test_submit_copy_task_order_rejects_sell_when_sell_controls_disable_it():
    task = SimpleNamespace(
        id=77,
        user_id=42,
        task_status="running",
        target_type="wallet",
        target_id="0xabc123",
        config_snapshot={
            "price_range_min": 0.1,
            "price_range_max": 1.0,
            "min_per_trade": 1,
            "max_per_trade": 20,
            "copy_sell": False,
            "no_auto_sell": True,
        },
    )
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_scalar_result(task), _scalar_result(SimpleNamespace(id=12, user_id=42))])
    runtime_service = MagicMock()
    runtime_service.submit_order_request = AsyncMock(return_value=True)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), runtime_service=runtime_service)

    with pytest.raises(ValueError, match="Sell execution is disabled"):
        await service.submit_copy_task_order(
            42,
            77,
            {
                "polymarket_account_id": 12,
                "token_id": "123",
                "price": 0.5,
                "size": 10,
                "side": "SELL",
            },
        )


@pytest.mark.asyncio
async def test_get_history_view_maps_onboarding_and_copy_events_to_page_history_items():
    withdraw_event = SimpleNamespace(
        id=1,
        user_id=42,
        kelly_wallet_binding_id=11,
        event_type="withdraw.completed",
        event_status="completed",
        payload={
            "destination_address": "0xdest42",
            "amount_usdc": "0.1",
            "asset_symbol": "USDC",
            "transaction_hash": "0xwithd",
        },
        error_message=None,
        occurred_at=datetime(2026, 4, 18, 0, 10, tzinfo=UTC),
    )
    copy_event = SimpleNamespace(
        id=2,
        task_id=77,
        user_id=42,
        event_type="copy_trade.executed",
        event_status="completed",
        payload={
            "side": "BUY",
            "market": "Trump Election 2028",
            "outcome": "YES",
            "amount_usdc": "250",
            "price": "0.62",
            "source": "COPY_TASK(TheOG)",
            "tx_hash": "0xcopy1",
        },
        created_at=datetime(2026, 4, 18, 0, 12, tzinfo=UTC),
    )
    db = AsyncMock()

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    async def _history_records(*_args, **_kwargs):
        return [
            {
                "occurred_at": copy_event.created_at,
                "event_type": copy_event.event_type,
                "event_status": copy_event.event_status,
                "payload": copy_event.payload,
                "wallet_binding_id": None,
                "error_message": None,
                "record_id": 2,
                "record_kind": "copy_task_event",
            },
            {
                "occurred_at": withdraw_event.occurred_at,
                "event_type": withdraw_event.event_type,
                "event_status": withdraw_event.event_status,
                "payload": withdraw_event.payload,
                "wallet_binding_id": 11,
                "error_message": None,
                "record_id": 1,
                "record_kind": "onboarding_event",
            },
        ]

    service._get_history_records = _history_records  # type: ignore[method-assign]

    payload = await service.get_history_view(42)

    assert payload["limit"] == 50
    assert payload["has_more"] is False
    assert payload["items"][0]["type"] == "COPY_BUY"
    assert payload["items"][0]["market"] == "Trump Election 2028"
    assert payload["items"][0]["outcome"] == "YES"
    assert payload["items"][0]["price"] == 0.62
    assert payload["items"][0]["source"] == "COPY_TASK(TheOG)"
    assert payload["items"][0]["tx_hash"] == "0xcopy1"
    assert payload["items"][0]["status"] == "Success"
    assert payload["items"][1]["type"] == "TRANSFER"
    assert payload["items"][1]["amount"] == 0.1
    assert payload["items"][1]["asset_symbol"] == "USDC"
    assert payload["items"][1]["tx_hash"] == "0xwithd"


@pytest.mark.asyncio
async def test_get_history_view_maps_queued_copy_event_to_pending_copy_type():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())

    async def _history_records(*_args, **_kwargs):
        return [
            {
                "occurred_at": datetime(2026, 4, 18, 0, 12, tzinfo=UTC),
                "event_type": "copy_trade.queued",
                "event_status": "pending",
                "payload": {
                    "side": "SELL",
                    "market": "ETH > $5000",
                    "outcome": "NO",
                    "amount_usdc": "120",
                    "price": "0.45",
                    "source": "COPY_TASK(TheOG)",
                    "tx_hash": "0xqueued",
                },
                "wallet_binding_id": None,
                "error_message": None,
                "record_id": 3,
                "record_kind": "copy_task_event",
            }
        ]

    service._get_history_records = _history_records  # type: ignore[method-assign]

    payload = await service.get_history_view(42)

    assert payload["items"][0]["type"] == "COPY_SELL"
    assert payload["items"][0]["status"] == "Pending"
    assert payload["items"][0]["source"] == "COPY_TASK(TheOG)"


@pytest.mark.asyncio
async def test_get_history_view_maps_failed_copy_event_to_failed_row():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())

    async def _history_records(*_args, **_kwargs):
        return [
            {
                "occurred_at": datetime(2026, 4, 18, 0, 13, tzinfo=UTC),
                "event_type": "copy_trade.failed",
                "event_status": "failed",
                "payload": {
                    "side": "BUY",
                    "market": "BTC > $100k",
                    "outcome": "YES",
                    "amount_usdc": "300",
                    "price": "0.55",
                    "source": "COPY_TASK(WhaleTracker)",
                    "tx_hash": "0xfail1",
                    "reason": "insufficient balance",
                },
                "wallet_binding_id": None,
                "error_message": None,
                "record_id": 4,
                "record_kind": "copy_task_event",
            }
        ]

    service._get_history_records = _history_records  # type: ignore[method-assign]

    payload = await service.get_history_view(42)

    assert payload["items"][0]["type"] == "COPY_BUY"
    assert payload["items"][0]["status"] == "Failed"
    assert payload["items"][0]["description"] == "Copy trade failed: insufficient balance"
    assert payload["items"][0]["source"] == "COPY_TASK(WhaleTracker)"


@pytest.mark.asyncio
async def test_get_history_summary_view_sums_recent_event_amounts():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())

    async def _history_records(*_args, **_kwargs):
        return [
            {
                "occurred_at": datetime.now(UTC),
                "event_type": "copy_trade.executed",
                "event_status": "completed",
                "payload": {"amount_usdc": "15.5", "side": "BUY"},
                "wallet_binding_id": None,
                "error_message": None,
                "record_id": 1,
                "record_kind": "copy_task_event",
            },
            {
                "occurred_at": datetime(2025, 1, 1, tzinfo=UTC),
                "event_type": "deposit.detected",
                "event_status": "completed",
                "payload": {"collateral_ready_amount": "25"},
                "wallet_binding_id": 11,
                "error_message": None,
                "record_id": 2,
                "record_kind": "onboarding_event",
            },
        ]

    service._get_history_records = _history_records  # type: ignore[method-assign]

    payload = await service.get_history_summary_view(42)

    assert payload["items_30d"] == 1
    assert payload["total_volume_30d"] == 15.5


@pytest.mark.asyncio
async def test_export_history_csv_returns_page_columns():
    db = AsyncMock()
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock())

    async def _history_view(*_args, **_kwargs):
        return {
            "items": [
                {
                    "occurred_at": datetime(2026, 4, 18, 0, 12, tzinfo=UTC),
                    "type": "COPY_BUY",
                    "market": "Trump Election 2028",
                    "outcome": "YES",
                    "amount": 250.0,
                    "price": 0.62,
                    "source": "COPY_TASK(TheOG)",
                    "status": "Success",
                    "tx_hash": "0xcopy1",
                }
            ],
            "limit": 5000,
            "has_more": False,
        }

    service._get_history_view = _history_view  # type: ignore[method-assign]

    content = await service.export_history_csv(42, date_range="30d")

    assert "time,type,market,outcome,amount,price,source,status,tx_hash" in content
    assert "COPY_BUY" in content
    assert "Trump Election 2028" in content
    assert "0xcopy1" in content


@pytest.mark.asyncio
async def test_get_wallet_list_view_includes_active_and_inactive_bindings():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    active_binding = _binding(id=11, is_active=True, wallet_address="0xactive")
    inactive_binding = _binding(
        id=12,
        is_active=False,
        wallet_status=KellyWalletStatus.WALLET_FAILED.value,
        wallet_address="0xinactive",
        privy_wallet_id="failed-wallet",
    )
    account = SimpleNamespace(
        kelly_wallet_binding_id=11,
        enabled_status="enabled",
        funding_status="awaiting_deposit",
        trade_ready_status="not_ready",
        execution_auth_status="not_authorized",
        collateral_ready_amount=15.5,
    )
    service._get_wallet_bindings = AsyncMock(return_value=[active_binding, inactive_binding])
    service._get_polymarket_accounts = AsyncMock(return_value={11: account})

    payload = await service.get_wallet_list_view(42)

    assert len(payload["items"]) == 2
    assert payload["items"][0]["binding_id"] == 11
    assert payload["items"][0]["is_active"] is True
    assert payload["items"][0]["available_balance"] == 15.5
    assert payload["items"][0]["total_value"] == 15.5
    assert payload["items"][0]["enabled_status"] == "enabled"
    assert payload["items"][1]["binding_id"] == 12
    assert payload["items"][1]["is_active"] is False
    assert payload["items"][1]["enabled_status"] is None
    assert payload["items"][1]["available_balance"] is None


@pytest.mark.asyncio
async def test_get_assets_view_returns_aggregated_wallets_and_positions_summary():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    active_binding = _binding(id=11, is_active=True, wallet_address="0xactive")
    inactive_binding = _binding(
        id=12,
        is_active=False,
        wallet_status=KellyWalletStatus.WALLET_FAILED.value,
        wallet_address="0xinactive",
        privy_wallet_id="failed-wallet",
    )
    account = SimpleNamespace(
        id=77,
        kelly_wallet_binding_id=11,
        enabled_status="enabled",
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="authorized",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=125.5,
        last_error_code=None,
        last_error_message=None,
        deposit_last_checked_at=datetime(2026, 4, 18, 0, 5, tzinfo=UTC),
        clob_api_last_verified_at=None,
        updated_at=None,
        created_at=None,
    )
    service._get_wallet_bindings = AsyncMock(return_value=[active_binding, inactive_binding])
    service._get_polymarket_accounts = AsyncMock(return_value={11: account})
    service.custody_service.load_positions_summary = AsyncMock(
        return_value={
            "active_positions_count": 2,
            "unrealized_pnl": 24.5,
            "positions_value": 24.5,
        }
    )

    payload = await service.get_assets_view(42)

    assert payload["active_wallet"]["binding_id"] == 11
    assert payload["active_wallet"]["total_value"] == 150.0
    assert len(payload["wallets"]) == 2
    assert payload["available_balance"] == 125.5
    assert payload["total_value"] == 150.0
    assert payload["unrealized_pnl"] == 24.5
    assert payload["active_positions_count"] == 2
    assert payload["can_withdraw"] is True


@pytest.mark.asyncio
async def test_activate_wallet_binding_switches_active_wallet_and_returns_assets_view():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    old_binding = _binding(id=11, is_active=True, wallet_address="0xactive")
    new_binding = _binding(id=12, is_active=False, wallet_address="0xnext")
    old_account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        enabled_status="enabled",
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="authorized",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=125.5,
        last_error_code=None,
        last_error_message=None,
        deposit_last_checked_at=datetime(2026, 4, 18, 0, 5, tzinfo=UTC),
        clob_api_last_verified_at=None,
        updated_at=None,
        created_at=None,
    )
    new_account = SimpleNamespace(
        id=78,
        user_id=42,
        kelly_wallet_binding_id=12,
        enabled_status="enabled",
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="authorized",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=88.0,
        last_error_code=None,
        last_error_message=None,
        deposit_last_checked_at=datetime(2026, 4, 18, 0, 6, tzinfo=UTC),
        clob_api_last_verified_at=None,
        updated_at=None,
        created_at=None,
    )
    service._get_wallet_bindings = AsyncMock(return_value=[old_binding, new_binding])
    service._get_polymarket_accounts = AsyncMock(return_value={11: old_account, 12: new_account})
    service.custody_service.load_positions_summary = AsyncMock(
        return_value={"active_positions_count": 0, "unrealized_pnl": 0, "positions_value": 0}
    )
    service.db.commit = AsyncMock()

    payload = await service.activate_wallet_binding(42, 12)

    assert old_binding.is_active is False
    assert new_binding.is_active is True
    assert payload["active_wallet"]["binding_id"] == 12
    assert payload["available_balance"] == 88.0
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_assets_view_exposes_available_balance_before_trade_ready():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    active_binding = _binding(id=11, is_active=True, wallet_address="0xactive")
    account = SimpleNamespace(
        id=77,
        kelly_wallet_binding_id=11,
        enabled_status="enabled",
        funding_status="deposit_confirmed",
        trade_ready_status="approving",
        execution_auth_status="authorized",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=50.0,
        last_error_code=None,
        last_error_message=None,
        deposit_last_checked_at=datetime(2026, 4, 18, 0, 5, tzinfo=UTC),
        clob_api_last_verified_at=None,
        updated_at=None,
        created_at=None,
    )
    service._get_wallet_bindings = AsyncMock(return_value=[active_binding])
    service._get_polymarket_accounts = AsyncMock(return_value={11: account})
    service.custody_service.load_positions_summary = AsyncMock(
        return_value={
            "active_positions_count": 0,
            "unrealized_pnl": 0,
            "positions_value": 0,
        }
    )

    payload = await service.get_assets_view(42)

    assert payload["available_balance"] == 50.0
    assert payload["total_value"] == 50.0
    assert payload["can_withdraw"] is True


@pytest.mark.asyncio
async def test_privy_login_schedules_kelly_onboarding_worker(monkeypatch):
    user = SimpleNamespace(
        id=42,
        email="kelly@example.com",
        privy_did="did:privy:42",
        username="kelly-42",
        is_premium=False,
    )

    service = MagicMock()
    service.sync_user = AsyncMock(return_value=(user, True))

    schedule_onboarding = MagicMock()
    monkeypatch.setattr(privy_auth_endpoint, "PrivyAuthService", MagicMock(return_value=service))
    monkeypatch.setattr(privy_auth_endpoint, "_schedule_kelly_onboarding", schedule_onboarding)
    monkeypatch.setattr(privy_auth_endpoint, "_store_session", AsyncMock())
    monkeypatch.setattr(privy_auth_endpoint, "create_access_token", MagicMock(return_value="token-42"))

    request = privy_auth_endpoint.PrivyLoginRequest(
        user_id="did:privy:42",
        email="kelly@example.com",
        user_payload={"id": "did:privy:42"},
    )

    response = await privy_auth_endpoint.privy_login(
        request=request,
        payload={"sub": "did:privy:42"},
        db=AsyncMock(),
    )

    assert response.access_token == "token-42"
    assert response.user_id == 42
    schedule_onboarding.assert_called_once_with(42)


@pytest.mark.asyncio
async def test_schedule_kelly_onboarding_worker_logs_and_swallow_worker_errors(monkeypatch):
    worker = MagicMock()
    worker.schedule_user.side_effect = RuntimeError("worker unavailable")
    log_exception = MagicMock()

    monkeypatch.setattr(
        privy_auth_endpoint,
        "get_kelly_onboarding_worker_service",
        MagicMock(return_value=worker),
    )
    monkeypatch.setattr(privy_auth_endpoint.logger, "exception", log_exception)

    privy_auth_endpoint._schedule_kelly_onboarding(42)

    worker.schedule_user.assert_called_once_with(42)
    log_exception.assert_called_once()


@pytest.mark.asyncio
async def test_onboarding_worker_schedule_user_is_idempotent_per_user():
    from app.kelly.services.wallet.worker import KellyOnboardingWorkerService

    service = KellyOnboardingWorkerService()
    release = asyncio.Event()

    async def fake_run(user_id: int) -> None:
        await release.wait()

    service._run_user = fake_run  # type: ignore[method-assign]

    assert service.schedule_user(42) is True
    assert service.schedule_user(42) is False
    assert service.schedule_user(43) is True

    running_tasks = list(service._user_tasks.values())
    release.set()
    await asyncio.gather(*running_tasks)
    await asyncio.sleep(0)

    assert service._user_tasks == {}


@pytest.mark.asyncio
async def test_onboarding_worker_does_not_keep_polling_awaiting_deposit_accounts(monkeypatch):
    from app.kelly.enums import KellyFundingStatus, KellyPolymarketEnableStatus
    from app.kelly.services.wallet.worker import KellyOnboardingWorkerService

    initial_account = SimpleNamespace(
        id=77,
        enabled_status=KellyPolymarketEnableStatus.ENABLED.value,
        funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value,
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
    )
    refreshed_account = SimpleNamespace(
        id=77,
        enabled_status=KellyPolymarketEnableStatus.ENABLED.value,
        funding_status=KellyFundingStatus.AWAITING_DEPOSIT.value,
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
    )
    service = MagicMock()
    service.initialize_polymarket_account = AsyncMock(return_value=initial_account)
    service.refresh_readiness = AsyncMock(return_value=refreshed_account)

    async def _unexpected_sleep(_: float) -> None:
        raise AssertionError("awaiting_deposit account should stop before entering long polling")

    monkeypatch.setattr(
        "app.kelly.services.wallet.worker.asyncio.sleep",
        _unexpected_sleep,
    )

    worker = KellyOnboardingWorkerService(wallet_service_factory=lambda: service)
    await worker.start()
    await worker._run_user(42)

    service.initialize_polymarket_account.assert_awaited_once_with(42)
    service.refresh_readiness.assert_awaited_once_with(77)


@pytest.mark.asyncio
async def test_trade_ready_requires_execution_authorization_for_frontend_projection():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    binding = _binding()
    account = SimpleNamespace(
        kelly_wallet_binding_id=11,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
        funding_status="deposit_confirmed",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=None,
        last_error_code=None,
    )

    onboarding_view = service._build_onboarding_view(binding, account)
    service.custody_service.load_positions_summary = AsyncMock(
        return_value={"active_positions_count": 0, "unrealized_pnl": 0, "positions_value": 0}
    )
    assets_view = await service._build_assets_view([binding], binding, account)

    assert onboarding_view["frontend_status"].value == "processing"
    assert assets_view["frontend_status"].value == "processing"
    assert onboarding_view["can_request_approval"] is False
    assert onboarding_view["can_activate_funds"] is False
    assert onboarding_view["can_preview_order"] is False


@pytest.mark.asyncio
async def test_onboarding_view_exposes_request_approval_action_when_funded_but_not_ready():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    binding = _binding()
    account = SimpleNamespace(
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
        funding_status="deposit_confirmed",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=None,
        last_error_code=None,
    )

    onboarding_view = service._build_onboarding_view(binding, account)

    assert onboarding_view["frontend_status"].value == "processing"
    assert onboarding_view["can_request_approval"] is True
    assert onboarding_view["can_activate_funds"] is False
    assert onboarding_view["can_preview_order"] is False


@pytest.mark.asyncio
async def test_onboarding_view_exposes_activate_funds_action_when_activation_is_required():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    binding = _binding()
    account = SimpleNamespace(
        trade_ready_status=KellyTradeReadyStatus.NOT_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
        funding_status="deposit_confirmed",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount=None,
        last_error_code="needs_activation",
    )

    onboarding_view = service._build_onboarding_view(binding, account)

    assert onboarding_view["frontend_status"].value == "processing"
    assert onboarding_view["can_request_approval"] is False
    assert onboarding_view["can_activate_funds"] is True
    assert onboarding_view["can_preview_order"] is False


@pytest.mark.asyncio
async def test_onboarding_view_exposes_preview_action_when_trade_ready_and_authorized():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock())
    binding = _binding()
    account = SimpleNamespace(
        kelly_wallet_binding_id=11,
        trade_ready_status=KellyTradeReadyStatus.TRADE_READY.value,
        execution_auth_status=KellyExecutionAuthStatus.AUTHORIZED.value,
        funding_status="deposit_confirmed",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount="12.5",
        last_error_code=None,
    )

    onboarding_view = service._build_onboarding_view(binding, account)
    service.custody_service.load_positions_summary = AsyncMock(
        return_value={"active_positions_count": 0, "unrealized_pnl": 0, "positions_value": 0}
    )
    assets_view = await service._build_assets_view([binding], binding, account)

    assert onboarding_view["frontend_status"].value == "trade_ready"
    assert onboarding_view["can_request_approval"] is False
    assert onboarding_view["can_activate_funds"] is False
    assert onboarding_view["can_preview_order"] is True
    assert assets_view["can_preview_order"] is True


@pytest.mark.asyncio
async def test_request_approval_requires_confirmed_funding_and_blocks_activation():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())

    account_not_funded = SimpleNamespace(
        id=77,
        funding_status="awaiting_deposit",
        last_error_code=None,
    )
    service._get_polymarket_account_by_id = AsyncMock(return_value=account_not_funded)

    with pytest.raises(ValueError, match="deposit_confirmed"):
        await service.request_approval(77)

    account_needs_activation = SimpleNamespace(
        id=77,
        funding_status="deposit_confirmed",
        last_error_code="needs_activation",
    )
    service._get_polymarket_account_by_id = AsyncMock(return_value=account_needs_activation)

    with pytest.raises(ValueError, match="activate funds"):
        await service.request_approval(77)


@pytest.mark.asyncio
async def test_request_approval_records_requested_and_completed_events_then_refreshes():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()

    custody_service = MagicMock()
    custody_service.request_approval = AsyncMock(
        return_value={
            "approval_attempted": True,
            "already_authorized": False,
            "trade_ready": False,
            "needs_approval": False,
            "needs_activation": False,
            "last_error_message": None,
        }
    )

    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="not_ready",
        last_error_code=None,
    )

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)
    service._refresh_readiness = AsyncMock(return_value=account)
    service._ensure_account_clob_credentials = AsyncMock()

    result = await service.request_approval(77)

    assert result is account
    custody_service.request_approval.assert_awaited_once_with(account)
    service._refresh_readiness.assert_awaited_once_with(db, 77)

    event_types = [call.args[0].event_type for call in db.add.call_args_list]
    assert event_types == ["approval.requested", "approval.completed"]


@pytest.mark.asyncio
async def test_request_approval_records_notification_for_completed_event():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.flush = AsyncMock(side_effect=lambda: None)

    custody_service = MagicMock()
    custody_service.request_approval = AsyncMock(
        return_value={
            "approval_attempted": True,
            "already_authorized": False,
            "trade_ready": False,
            "needs_approval": False,
            "needs_activation": False,
            "last_error_message": None,
        }
    )

    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="not_ready",
        last_error_code=None,
    )

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)
    service._refresh_readiness = AsyncMock(return_value=account)
    service._ensure_account_clob_credentials = AsyncMock()
    service._notifications_table_available = AsyncMock(return_value=True)

    await service.request_approval(77)

    notification_types = [
        call.args[0].notification_type
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert notification_types == ["system.approval_completed"]


@pytest.mark.asyncio
async def test_request_approval_records_failed_event_and_raises():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()

    custody_service = MagicMock()
    custody_service.request_approval = AsyncMock(side_effect=ValueError("approval write failed"))

    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="not_ready",
        last_error_code=None,
    )

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)
    service._refresh_readiness = AsyncMock()
    service._ensure_account_clob_credentials = AsyncMock()

    with pytest.raises(ValueError, match="approval write failed"):
        await service.request_approval(77)

    event_types = [call.args[0].event_type for call in db.add.call_args_list]
    assert event_types == ["approval.requested", "approval.failed"]
    service._refresh_readiness.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_request_activate_funds_for_user_records_failed_event_and_raises():
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()

    custody_service = MagicMock()
    custody_service.request_activate_funds = AsyncMock(
        side_effect=NotImplementedError("Activate funds execution path is not implemented yet")
    )

    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="not_ready",
        last_error_code="needs_activation",
    )

    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account = AsyncMock(return_value=account)
    service._get_active_binding = AsyncMock(return_value=_binding())

    with pytest.raises(NotImplementedError, match="Activate funds execution path"):
        await service.request_activate_funds_for_user(42)

    event_types = [call.args[0].event_type for call in db.add.call_args_list]
    assert event_types == ["activate.requested", "activate.failed"]
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_execution_authorization_for_user_updates_onboarding_projection():
    db = AsyncMock()
    db.commit = AsyncMock()

    binding = _binding(privy_wallet_id="privy-wallet-42", wallet_address="0xabc123")
    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="not_authorized",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        collateral_ready_amount="12.5",
        last_error_code=None,
    )

    privy_wallet_service = MagicMock()
    privy_wallet_service.is_session_signer_authorized = AsyncMock(return_value=True)

    service = KellyWalletService(db=db, privy_wallet_service=privy_wallet_service, custody_service=MagicMock())
    service._get_active_binding = AsyncMock(return_value=binding)
    service._get_polymarket_account = AsyncMock(return_value=account)

    payload = await service.refresh_execution_authorization_for_user(42)

    assert payload["execution_auth_status"] == "authorized"
    assert payload["can_preview_order"] is True
    privy_wallet_service.is_session_signer_authorized.assert_awaited_once_with(
        wallet_id="privy-wallet-42",
        expected_wallet_address="0xabc123",
    )
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_session_signer_request_for_user_returns_backend_signature_payload():
    binding = _binding(privy_wallet_id="privy-wallet-42", wallet_address="0xabc123")
    privy_wallet_service = MagicMock()
    privy_wallet_service.build_add_session_signer_request = MagicMock(
        return_value={
            "signer_id": "signer-123",
            "request_url": "https://auth.privy.io/api/v1/wallets/privy-wallet-42",
            "request_body": {"additional_signers": [{"signer_id": "signer-123"}]},
            "authorization_signature": "0xsigned",
        }
    )

    service = KellyWalletService(
        db=AsyncMock(),
        privy_wallet_service=privy_wallet_service,
        custody_service=MagicMock(),
    )
    service._get_active_binding = AsyncMock(return_value=binding)

    payload = await service.get_session_signer_request_for_user(42)

    assert payload == {
        "wallet_address": "0xabc123",
        "privy_wallet_id": "privy-wallet-42",
        "signer_id": "signer-123",
        "request_url": "https://auth.privy.io/api/v1/wallets/privy-wallet-42",
        "request_body": {"additional_signers": [{"signer_id": "signer-123"}]},
        "authorization_signature": "0xsigned",
    }


@pytest.mark.asyncio
async def test_preview_order_signature_uses_latest_account_and_returns_preview():
    custody_service = MagicMock()
    custody_service.preview_order_signature = AsyncMock(
        return_value={
            "token_id": "123",
            "price": 0.42,
            "size": 5.0,
            "side": "BUY",
            "order_type": "SignedOrder",
            "order_preview": "{...}",
        }
    )
    account = SimpleNamespace(id=77)

    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)

    payload = await service.preview_order_signature(
        77,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )

    assert payload["order_type"] == "SignedOrder"
    custody_service.preview_order_signature.assert_awaited_once_with(
        account,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )


@pytest.mark.asyncio
async def test_preview_order_signature_raises_when_account_missing():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    service._get_polymarket_account_by_id = AsyncMock(return_value=None)

    with pytest.raises(ValueError, match="not found"):
        await service.preview_order_signature(
            77,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_execute_order_uses_latest_account_and_returns_posted_order():
    custody_service = MagicMock()
    custody_service.execute_order = AsyncMock(
        return_value={
            "orderID": "ord-1",
            "transaction_hash": "0xposted",
            "price": 0.42,
            "size": 5.0,
        }
    )
    account = SimpleNamespace(id=77)

    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)
    service._ensure_account_clob_credentials = AsyncMock()

    payload = await service.execute_order(
        77,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )

    assert payload["orderID"] == "ord-1"
    service._ensure_account_clob_credentials.assert_awaited_once()
    custody_service.execute_order.assert_awaited_once_with(
        account,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )


@pytest.mark.asyncio
async def test_execute_order_raises_when_account_missing():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    service._get_polymarket_account_by_id = AsyncMock(return_value=None)

    with pytest.raises(ValueError, match="not found"):
        await service.execute_order(
            77,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_execute_order_propagates_authorization_requirement():
    custody_service = MagicMock()
    custody_service.execute_order = AsyncMock(
        side_effect=ValueError("Order execution requires authorized execution status")
    )
    account = SimpleNamespace(id=77)

    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account_by_id = AsyncMock(return_value=account)
    service._ensure_account_clob_credentials = AsyncMock()

    with pytest.raises(ValueError, match="authorized execution status"):
        await service.execute_order(
            77,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_preview_order_signature_for_user_uses_latest_account():
    custody_service = MagicMock()
    custody_service.preview_order_signature = AsyncMock(
        return_value={
            "token_id": "123",
            "price": 0.42,
            "size": 5.0,
            "side": "BUY",
            "order_type": "SignedOrder",
            "order_preview": "{...}",
        }
    )
    account = SimpleNamespace(id=77)

    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=custody_service)
    service._get_polymarket_account = AsyncMock(return_value=account)
    service._preview_order_signature = AsyncMock(return_value={"order_type": "SignedOrder"})

    payload = await service.preview_order_signature_for_user(
        42,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )

    assert payload["order_type"] == "SignedOrder"
    service._preview_order_signature.assert_awaited_once_with(
        service.db,
        77,
        token_id="123",
        price=0.42,
        size=5.0,
        side="BUY",
    )


@pytest.mark.asyncio
async def test_preview_order_signature_for_user_raises_when_no_account_exists():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    service._get_polymarket_account = AsyncMock(return_value=None)

    with pytest.raises(ValueError, match="No Kelly Polymarket account"):
        await service.preview_order_signature_for_user(
            42,
            token_id="123",
            price=0.42,
            size=5.0,
            side="BUY",
        )


@pytest.mark.asyncio
async def test_request_approval_for_user_uses_latest_account_and_returns_projection():
    custody_service = MagicMock()
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=custody_service)
    binding = _binding()
    account = SimpleNamespace(
        id=77,
        funding_status="deposit_confirmed",
        trade_ready_status="approving",
        execution_auth_status="not_authorized",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        last_error_code=None,
    )
    service._get_polymarket_account = AsyncMock(return_value=account)
    service._get_active_binding = AsyncMock(return_value=binding)
    service._request_approval = AsyncMock(return_value=account)

    payload = await service.request_approval_for_user(42)

    assert payload["frontend_status"].value == "processing"
    service._request_approval.assert_awaited_once_with(service.db, 77)


@pytest.mark.asyncio
async def test_request_approval_for_user_raises_when_no_account_exists():
    service = KellyWalletService(db=AsyncMock(), privy_wallet_service=MagicMock(), custody_service=MagicMock())
    service._get_polymarket_account = AsyncMock(return_value=None)

    with pytest.raises(ValueError, match="No Kelly Polymarket account"):
        await service.request_approval_for_user(42)


@pytest.mark.asyncio
async def test_request_withdrawal_for_user_returns_tx_payload_and_onboarding_projection():
    custody_service = MagicMock()
    custody_service.request_withdrawal = AsyncMock(
        return_value={
            "destination_address": "0xdest42",
            "amount_usdc": 0.1,
            "transaction_id": "tx-123",
            "transaction_hash": "0xhash123",
            "retry_count": 1,
        }
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    binding = _binding()
    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="authorized",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        last_error_code=None,
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
    )
    service._get_polymarket_account = AsyncMock(return_value=account)
    service._get_active_binding = AsyncMock(return_value=binding)
    service._ensure_account_clob_credentials = AsyncMock()
    service._refresh_readiness = AsyncMock(return_value=account)

    payload = await service.request_withdrawal_for_user(
        42,
        destination_address="0xdest42",
        amount_usdc=0.1,
    )

    assert payload["transaction_id"] == "tx-123"
    assert payload["transaction_hash"] == "0xhash123"
    assert payload["retry_count"] == 1
    assert payload["onboarding"]["frontend_status"].value == "trade_ready"
    custody_service.request_withdrawal.assert_awaited_once_with(
        account,
        destination_address="0xdest42",
        amount_usdc=0.1,
    )


@pytest.mark.asyncio
async def test_request_withdrawal_records_notification_for_failed_event():
    custody_service = MagicMock()
    custody_service.request_withdrawal = AsyncMock(side_effect=ValueError("withdraw write failed"))
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.flush = AsyncMock(side_effect=lambda: None)
    service = KellyWalletService(db=db, privy_wallet_service=MagicMock(), custody_service=custody_service)
    account = SimpleNamespace(
        id=77,
        user_id=42,
        kelly_wallet_binding_id=11,
        funding_status="deposit_confirmed",
        trade_ready_status="trade_ready",
        execution_auth_status="authorized",
        enabled_status="enabled",
        deposit_intent_snapshot=None,
        deposit_intent_generated_at=None,
        supported_assets_snapshot=None,
        last_error_code=None,
        privy_wallet_id="privy-wallet-42",
        privy_wallet_address="0xabc123",
    )
    service._get_polymarket_account = AsyncMock(return_value=account)
    service._get_active_binding = AsyncMock(return_value=_binding())
    service._ensure_account_clob_credentials = AsyncMock()
    service._notifications_table_available = AsyncMock(return_value=True)

    with pytest.raises(ValueError, match="withdraw write failed"):
        await service.request_withdrawal_for_user(
            42,
            destination_address="0xdest42",
            amount_usdc=0.1,
        )

    notification_types = [
        call.args[0].notification_type
        for call in db.add.call_args_list
        if isinstance(call.args[0], KellyNotification)
    ]
    assert notification_types == ["system.withdraw_failed"]
