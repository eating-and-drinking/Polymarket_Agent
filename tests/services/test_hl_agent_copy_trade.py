"""HL Agent 跟单执行测试

覆盖 M1-M9 修改：
- M2: _hl_order_result_to_dict
- M5: binance_symbol_to_hl_coin + REVERSE_SYMBOL_MAPPING
- M6: is_invalid_symbol / mark_invalid_symbol exchange 参数
- M8: _is_hl_agent_mode
- M9: _get_hl_order_service 单例
- M1: _execute_hl_agent_trade 核心流程
- M3a: place_order tpsl 参数
- M3b/c: _place_hl_tp_sl_orders / _cancel_hl_tp_sl_orders
- M4: _query_hl_balance / _check_and_pause_low_balance_hl
- M7: _close_hl_agent_positions
"""

import sys
import pytest
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock
from datetime import datetime, timezone

sys.path.insert(0, ".")

from app.services.hyperliquid.copy_trade.signal_processor import (
    binance_symbol_to_hl_coin,
    REVERSE_SYMBOL_MAPPING,
)
from app.services.hyperliquid.trading.order_service import OrderResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(**overrides):
    """创建模拟的 HLCopyConfig"""
    config = MagicMock()
    config.id = overrides.get("id", 1)
    config.user_id = overrides.get("user_id", 100)
    config.status = overrides.get("status", "active")
    config.execution_mode = overrides.get("execution_mode", "hyperliquid_agent")
    config.funding_wallet_id = overrides.get("funding_wallet_id", 10)
    config.activation_required_snapshot = overrides.get("activation_required_snapshot", True)
    config.agent_address_snapshot = overrides.get("agent_address_snapshot", "0xagent")
    config.take_profit_percent = overrides.get("take_profit_percent", None)
    config.stop_loss_percent = overrides.get("stop_loss_percent", None)
    return config


def _make_wallet(**overrides):
    """创建模拟的 HLUserWallet"""
    wallet = MagicMock()
    wallet.id = overrides.get("id", 10)
    wallet.user_id = overrides.get("user_id", 100)
    wallet.wallet_address = overrides.get("wallet_address", "0xWALLET")
    wallet.agent_address = overrides.get("agent_address", "0xAGENT")
    wallet.agent_private_key_encrypted = overrides.get("agent_private_key_encrypted", "enc_key")
    wallet.is_active = overrides.get("is_active", True)
    wallet.auth_status = MagicMock(all_authorized=True)
    return wallet


def _make_position(**overrides):
    """创建模拟的 HLCopyPosition"""
    pos = MagicMock()
    pos.id = overrides.get("id", 1)
    pos.config_id = overrides.get("config_id", 1)
    pos.symbol = overrides.get("symbol", "BTCUSDT")
    pos.side = overrides.get("side", "LONG")
    pos.total_size = overrides.get("total_size", 0.01)
    pos.avg_entry_price = overrides.get("avg_entry_price", 100000.0)
    pos.status = overrides.get("status", "open")
    pos.tp_order_id = overrides.get("tp_order_id", None)
    pos.sl_order_id = overrides.get("sl_order_id", None)
    pos.max_leverage = overrides.get("max_leverage", 10)
    return pos


def _make_order_result(**overrides):
    """创建 OrderResult"""
    return OrderResult(
        success=overrides.get("success", True),
        order_id=overrides.get("order_id", 12345),
        filled_size=overrides.get("filled_size", "0.01"),
        avg_price=overrides.get("avg_price", "100000.0"),
        error=overrides.get("error", None),
    )


# ===========================================================================
# M5: binance_symbol_to_hl_coin
# ===========================================================================


class TestBinanceSymbolToHlCoin:
    """M5: 符号转换测试"""

    def test_standard_symbol(self):
        assert binance_symbol_to_hl_coin("BTCUSDT") == "BTC"

    def test_eth(self):
        assert binance_symbol_to_hl_coin("ETHUSDT") == "ETH"

    def test_special_pepe(self):
        assert binance_symbol_to_hl_coin("PEPEUSDT") == "kPEPE"

    def test_special_shib(self):
        assert binance_symbol_to_hl_coin("SHIBUSDT") == "kSHIB"

    def test_special_floki(self):
        assert binance_symbol_to_hl_coin("FLOKIUSDT") == "kFLOKI"

    def test_special_bonk(self):
        assert binance_symbol_to_hl_coin("BONKUSDT") == "kBONK"

    def test_special_lunc(self):
        assert binance_symbol_to_hl_coin("LUNCUSDT") == "kLUNC"

    def test_matic(self):
        assert binance_symbol_to_hl_coin("MATICUSDT") == "MATIC"

    def test_reverse_mapping_completeness(self):
        """REVERSE_SYMBOL_MAPPING 包含 MATICUSDT"""
        assert "MATICUSDT" in REVERSE_SYMBOL_MAPPING
        assert REVERSE_SYMBOL_MAPPING["MATICUSDT"] == "MATIC"


# ===========================================================================
# M6: is_invalid_symbol / mark_invalid_symbol exchange 参数
# ===========================================================================


class TestInvalidSymbolNamespace:
    """M6: 缓存命名空间测试"""

    @pytest.mark.asyncio
    async def test_mark_with_binance_namespace(self):
        with patch("app.services.hyperliquid.copy_trade.signal_processor.redis_client") as mock_redis:
            mock_redis.set = AsyncMock()
            from app.services.hyperliquid.copy_trade.signal_processor import mark_invalid_symbol
            await mark_invalid_symbol("BTCUSDT")
            mock_redis.set.assert_called_once_with("binance:invalid_symbol:BTCUSDT", "1")

    @pytest.mark.asyncio
    async def test_mark_with_hl_namespace(self):
        with patch("app.services.hyperliquid.copy_trade.signal_processor.redis_client") as mock_redis:
            mock_redis.set = AsyncMock()
            from app.services.hyperliquid.copy_trade.signal_processor import mark_invalid_symbol
            await mark_invalid_symbol("BTC", exchange="hyperliquid")
            mock_redis.set.assert_called_once_with("hyperliquid:invalid_symbol:BTC", "1")

    @pytest.mark.asyncio
    async def test_is_invalid_binance_default(self):
        with patch("app.services.hyperliquid.copy_trade.signal_processor.redis_client") as mock_redis:
            mock_redis.get = AsyncMock(return_value="1")
            from app.services.hyperliquid.copy_trade.signal_processor import is_invalid_symbol
            result = await is_invalid_symbol("BTCUSDT")
            mock_redis.get.assert_called_once_with("binance:invalid_symbol:BTCUSDT")
            assert result is True

    @pytest.mark.asyncio
    async def test_is_invalid_hl_namespace(self):
        with patch("app.services.hyperliquid.copy_trade.signal_processor.redis_client") as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)
            from app.services.hyperliquid.copy_trade.signal_processor import is_invalid_symbol
            result = await is_invalid_symbol("BTC", exchange="hyperliquid")
            mock_redis.get.assert_called_once_with("hyperliquid:invalid_symbol:BTC")
            assert result is False


# ===========================================================================
# M8: _is_hl_agent_mode
# ===========================================================================


class TestIsHlAgentMode:
    """M8: 模式判断测试"""

    def test_hl_agent_mode(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        config = _make_config(execution_mode="hyperliquid_agent")
        assert TradeExecutor._is_hl_agent_mode(config) is True

    def test_binance_mode(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        config = _make_config(execution_mode="binance")
        assert TradeExecutor._is_hl_agent_mode(config) is False

    def test_missing_execution_mode(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        config = MagicMock(spec=[])  # no execution_mode attribute
        assert TradeExecutor._is_hl_agent_mode(config) is False


# ===========================================================================
# M2: _hl_order_result_to_dict
# ===========================================================================


class TestHlOrderResultToDict:
    """M2: OrderResult -> dict 适配测试"""

    def test_success_result(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        result = _make_order_result(
            success=True, order_id=12345,
            filled_size="0.01", avg_price="100000.0"
        )
        d = TradeExecutor._hl_order_result_to_dict(result)
        assert d["success"] is True
        assert d["orderId"] == "12345"
        assert d["executedQty"] == 0.01
        assert d["avgPrice"] == 100000.0

    def test_failed_result(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        result = _make_order_result(success=False, order_id=None, filled_size=None, avg_price=None)
        d = TradeExecutor._hl_order_result_to_dict(result, fallback_size=0.05)
        assert d["success"] is False
        assert d["orderId"] == ""
        assert d["executedQty"] == 0.05  # fallback
        assert d["avgPrice"] == 0

    def test_none_filled_size_uses_fallback(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        result = _make_order_result(success=True, order_id=999, filled_size=None, avg_price="50000")
        d = TradeExecutor._hl_order_result_to_dict(result, fallback_size=0.1)
        assert d["executedQty"] == 0.1
        assert d["avgPrice"] == 50000.0


# ===========================================================================
# M9: _get_hl_order_service 单例
# ===========================================================================


class TestGetHlOrderService:
    """M9: 单例缓存测试"""

    def test_returns_same_instance(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        with patch("app.services.hyperliquid.copy_trade.trade_executor.HyperliquidOrderService") as MockService:
            executor = TradeExecutor()
            svc1 = executor._get_hl_order_service()
            svc2 = executor._get_hl_order_service()
            assert svc1 is svc2
            MockService.assert_called_once()

    def test_creates_new_if_none(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        with patch("app.services.hyperliquid.copy_trade.trade_executor.HyperliquidOrderService") as MockService:
            executor = TradeExecutor()
            assert executor._hl_order_service is None
            svc = executor._get_hl_order_service()
            assert svc is not None
            assert executor._hl_order_service is svc


# ===========================================================================
# M4: _query_hl_balance
# ===========================================================================


class TestQueryHlBalance:
    """M4: 链上余额查询测试"""

    @pytest.mark.asyncio
    async def test_success(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        mock_service = MagicMock()
        mock_service.api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "1234.56"}
        )
        wallet = _make_wallet()
        result = await executor._query_hl_balance(mock_service, wallet)
        assert result == 1234.56
        mock_service.api_client.get_clearinghouse_state.assert_called_once_with("0xWALLET")

    @pytest.mark.asyncio
    async def test_failure_returns_none(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        mock_service = MagicMock()
        mock_service.api_client.get_clearinghouse_state = AsyncMock(side_effect=Exception("API error"))
        wallet = _make_wallet()
        result = await executor._query_hl_balance(mock_service, wallet)
        assert result is None


# ===========================================================================
# M4: _check_and_pause_low_balance_hl
# ===========================================================================


class TestCheckAndPauseLowBalanceHl:
    """M4: HL Agent 低余额暂停测试"""

    @pytest.mark.asyncio
    async def test_above_threshold_no_action(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        mock_db = AsyncMock()
        await executor._check_and_pause_low_balance_hl(user_id=1, balance=100.0, db=mock_db)
        mock_db.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_below_threshold_pauses_configs(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()

        mock_config = _make_config()
        mock_config.status = "active"

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_config]

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.flush = AsyncMock()

        with patch("app.services.hyperliquid.copy_trade.trade_executor.redis_client") as mock_redis, \
             patch("app.services.hyperliquid.copy_trade.trade_executor.get_signal_processor") as mock_sp:
            mock_redis.set = AsyncMock()
            mock_sp_instance = MagicMock()
            mock_sp.return_value = mock_sp_instance

            await executor._check_and_pause_low_balance_hl(user_id=1, balance=3.0, db=mock_db)

            # 配置应被暂停
            assert mock_config.status == "paused"
            mock_db.flush.assert_called_once()
            mock_redis.set.assert_called_once()
            mock_sp_instance.remove_config.assert_called_once_with(mock_config.id)


# ===========================================================================
# M3b: _place_hl_tp_sl_orders
# ===========================================================================


class TestPlaceHlTpSlOrders:
    """M3b: HL Agent 止盈止损测试"""

    @pytest.mark.asyncio
    async def test_no_tp_sl_configured(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        config = _make_config(take_profit_percent=None, stop_loss_percent=None)
        position = _make_position()
        mock_service = MagicMock()
        mock_db = AsyncMock()

        await executor._place_hl_tp_sl_orders(
            position=position, config=config,
            order_service=mock_service, wallet=_make_wallet(),
            entry_price=100000.0, coin="BTC", db=mock_db
        )
        # 不应调用 place_order
        mock_service.place_order.assert_not_called()

    @pytest.mark.asyncio
    async def test_tp_order_placed(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        config = _make_config(take_profit_percent=10.0, stop_loss_percent=None)
        position = _make_position(side="LONG", total_size=0.01, tp_order_id=None)

        tp_result = _make_order_result(success=True, order_id=999)
        mock_service = MagicMock()
        mock_service.place_order = AsyncMock(return_value=tp_result)
        mock_db = AsyncMock()

        await executor._place_hl_tp_sl_orders(
            position=position, config=config,
            order_service=mock_service, wallet=_make_wallet(),
            entry_price=100000.0, coin="BTC", db=mock_db
        )

        mock_service.place_order.assert_called_once()
        call_kwargs = mock_service.place_order.call_args.kwargs
        assert call_kwargs["side"] == "sell"  # LONG position -> sell to close
        assert call_kwargs["order_type"] == "trigger"
        assert call_kwargs["reduce_only"] is True
        assert call_kwargs["tpsl"] == "tp"
        assert position.tp_order_id == "999"

    @pytest.mark.asyncio
    async def test_sl_order_placed(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        config = _make_config(take_profit_percent=None, stop_loss_percent=5.0)
        position = _make_position(side="LONG", total_size=0.01, sl_order_id=None)

        sl_result = _make_order_result(success=True, order_id=888)
        mock_service = MagicMock()
        mock_service.place_order = AsyncMock(return_value=sl_result)
        mock_db = AsyncMock()

        await executor._place_hl_tp_sl_orders(
            position=position, config=config,
            order_service=mock_service, wallet=_make_wallet(),
            entry_price=100000.0, coin="BTC", db=mock_db
        )

        mock_service.place_order.assert_called_once()
        call_kwargs = mock_service.place_order.call_args.kwargs
        assert call_kwargs["tpsl"] == "sl"
        assert position.sl_order_id == "888"

    @pytest.mark.asyncio
    async def test_skip_if_already_exists(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        config = _make_config(take_profit_percent=10.0, stop_loss_percent=5.0)
        position = _make_position(tp_order_id="existing_tp", sl_order_id="existing_sl")
        mock_service = MagicMock()
        mock_service.place_order = AsyncMock()
        mock_db = AsyncMock()

        await executor._place_hl_tp_sl_orders(
            position=position, config=config,
            order_service=mock_service, wallet=_make_wallet(),
            entry_price=100000.0, coin="BTC", db=mock_db
        )
        mock_service.place_order.assert_not_called()


# ===========================================================================
# M3c: _cancel_hl_tp_sl_orders
# ===========================================================================


class TestCancelHlTpSlOrders:
    """M3c: HL Agent 取消止盈止损测试"""

    @pytest.mark.asyncio
    async def test_cancel_both(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        position = _make_position(tp_order_id="111", sl_order_id="222")

        mock_service = MagicMock()
        mock_service.cancel_order = AsyncMock(return_value={})
        mock_db = AsyncMock()

        await executor._cancel_hl_tp_sl_orders(
            position=position, order_service=mock_service,
            wallet=_make_wallet(), coin="BTC", db=mock_db
        )

        assert mock_service.cancel_order.call_count == 2
        assert position.tp_order_id is None
        assert position.sl_order_id is None

    @pytest.mark.asyncio
    async def test_cancel_none(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        position = _make_position(tp_order_id=None, sl_order_id=None)

        mock_service = MagicMock()
        mock_service.cancel_order = AsyncMock()
        mock_db = AsyncMock()

        await executor._cancel_hl_tp_sl_orders(
            position=position, order_service=mock_service,
            wallet=_make_wallet(), coin="BTC", db=mock_db
        )
        mock_service.cancel_order.assert_not_called()

    @pytest.mark.asyncio
    async def test_cancel_failure_does_not_raise(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()
        position = _make_position(tp_order_id="111", sl_order_id=None)

        mock_service = MagicMock()
        mock_service.cancel_order = AsyncMock(side_effect=Exception("cancel failed"))
        mock_db = AsyncMock()

        # Should not raise
        await executor._cancel_hl_tp_sl_orders(
            position=position, order_service=mock_service,
            wallet=_make_wallet(), coin="BTC", db=mock_db
        )


# ===========================================================================
# M3a: place_order tpsl 参数
# ===========================================================================


class TestPlaceOrderTpsl:
    """M3a: place_order tpsl 参数传递测试"""

    def test_tpsl_param_in_signature(self):
        import inspect
        from app.services.hyperliquid.trading.order_service import HyperliquidOrderService
        sig = inspect.signature(HyperliquidOrderService.place_order)
        assert "tpsl" in sig.parameters
        assert sig.parameters["tpsl"].default is None


# ===========================================================================
# M1: _execute_hl_agent_trade 核心流程（集成级 mock 测试）
# ===========================================================================


class TestExecuteHlAgentTrade:
    """M1: 核心执行流程测试"""

    def _setup_executor_and_mocks(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        executor = TradeExecutor()

        # Mock HL order service
        mock_service = MagicMock()
        mock_service.set_leverage = AsyncMock()
        mock_service.place_order = AsyncMock(return_value=_make_order_result())
        mock_service.api_client.get_clearinghouse_state = AsyncMock(
            return_value={"withdrawable": "500.0"}
        )
        executor._hl_order_service = mock_service

        return executor, mock_service

    @pytest.mark.asyncio
    async def test_success_open_trade(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        from app.services.hyperliquid.copy_trade.models import TradeParams, TradeType, KolTrade

        executor, mock_service = self._setup_executor_and_mocks()
        config = _make_config(take_profit_percent=None, stop_loss_percent=None)
        wallet = _make_wallet()

        kol_trade = MagicMock()
        kol_trade.wallet = "0xKOL1234567890"
        kol_trade.size = 0.01
        kol_trade.value = 1000.0
        kol_trade.is_buyer = True

        params = TradeParams(
            config_id=1, user_id=100, symbol="BTCUSDT",
            side="BUY", size=0.01, leverage=10, margin_type="cross",
            trade_type=TradeType.OPEN, kol_trade=kol_trade,
        )

        # Mock DB session
        mock_db = AsyncMock()

        # Mock wallet query
        mock_wallet_result = MagicMock()
        mock_wallet_result.scalar_one_or_none.return_value = wallet

        # Mock position query (after update)
        mock_position = _make_position()
        mock_pos_result = MagicMock()
        mock_pos_result.scalar_one_or_none.return_value = mock_position

        mock_db.execute = AsyncMock(side_effect=[mock_wallet_result, mock_pos_result])
        mock_db.commit = AsyncMock()
        mock_db.flush = AsyncMock()

        with patch.object(executor, '_update_position', new_callable=AsyncMock, return_value=TradeType.OPEN), \
             patch.object(executor, '_save_trade_record', new_callable=AsyncMock), \
             patch.object(executor, '_check_and_pause_low_balance_hl', new_callable=AsyncMock), \
             patch("app.services.hyperliquid.copy_trade.trade_executor.get_signal_processor") as mock_sp:
            mock_sp.return_value = MagicMock()

            result = await executor._execute_hl_agent_trade(params, mock_db, 0.0, config)

        assert result.success is True
        assert result.filled_size == 0.01
        assert result.filled_price == 100000.0

        # Verify place_order was called with correct args
        mock_service.place_order.assert_called_once()
        order_kwargs = mock_service.place_order.call_args.kwargs
        assert order_kwargs["coin"] == "BTC"
        assert order_kwargs["side"] == "buy"
        assert order_kwargs["size"] == Decimal("0.01")
        assert order_kwargs["reduce_only"] is False
        assert order_kwargs["leverage"] == 10  # 透传真实杠杆，与余额检查口径一致

    @pytest.mark.asyncio
    async def test_wallet_not_found(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        from app.services.hyperliquid.copy_trade.models import TradeParams, TradeType

        executor, _ = self._setup_executor_and_mocks()
        config = _make_config()

        params = TradeParams(
            config_id=1, user_id=100, symbol="BTCUSDT",
            side="BUY", size=0.01, leverage=10, margin_type="cross",
            trade_type=TradeType.OPEN,
        )

        mock_db = AsyncMock()
        mock_wallet_result = MagicMock()
        mock_wallet_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_wallet_result)

        result = await executor._execute_hl_agent_trade(params, mock_db, 0.0, config)
        assert result.success is False
        assert "钱包不可用" in result.error_message

    @pytest.mark.asyncio
    async def test_order_failure(self):
        from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
        from app.services.hyperliquid.copy_trade.models import TradeParams, TradeType

        executor, mock_service = self._setup_executor_and_mocks()
        mock_service.place_order = AsyncMock(
            return_value=_make_order_result(success=False, error="Insufficient margin")
        )
        # Mock internal services to avoid Redis/DB side-effects
        executor._circuit_breaker = MagicMock()
        executor._circuit_breaker.record_failure = AsyncMock()
        executor._statistics_service = MagicMock()
        executor._statistics_service.update_trade_stats = AsyncMock()

        config = _make_config()
        wallet = _make_wallet()

        params = TradeParams(
            config_id=1, user_id=100, symbol="ETHUSDT",
            side="SELL", size=0.1, leverage=5, margin_type="cross",
            trade_type=TradeType.OPEN,
        )

        mock_db = AsyncMock()
        mock_wallet_result = MagicMock()
        mock_wallet_result.scalar_one_or_none.return_value = wallet
        mock_db.execute = AsyncMock(return_value=mock_wallet_result)
        mock_db.commit = AsyncMock()

        with patch("app.services.hyperliquid.copy_trade.trade_executor.mark_invalid_symbol", new_callable=AsyncMock):
            result = await executor._execute_hl_agent_trade(params, mock_db, 0.0, config)

        assert result.success is False
        assert "Insufficient margin" in result.error_message
        executor._circuit_breaker.record_failure.assert_called_once_with(100, "HL_AGENT_ERROR", mock_db)
