"""TradeExecutor 异步方法单元测试 - 测试迁移到 AsyncSessionLocal 的方法"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, PropertyMock
from decimal import Decimal

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
from app.services.hyperliquid.copy_trade.models import (
    TradeParams, TradeResult, TradeType, KolTrade, CopyMode, MarginMode
)
from app.models.hyperliquid_models import (
    CopyStatus, CopyPauseReason, HLCopyConfig, HLCopyPosition, HLCopyTrade, HLUser
)


# ---------------------------------------------------------------------------
# Mock 辅助函数
# ---------------------------------------------------------------------------

def mock_async_db():
    """创建模拟 AsyncSession"""
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


def mock_execute_result(db, objects):
    """模拟 db.execute 返回标量查询结果"""
    result = MagicMock()
    result.scalars.return_value.all.return_value = objects
    result.scalar_one_or_none.return_value = objects[0] if objects else None
    result.scalars.return_value.first.return_value = objects[0] if objects else None
    db.execute = AsyncMock(return_value=result)
    return result


class MockKolTrade:
    """模拟 KolTrade"""
    def __init__(self, wallet="0x1234567890abcdef", price=50000.0, size=0.1, value=5000.0):
        self.wallet = wallet
        self.coin = "BTC"
        self.side = "B"
        self.size = size
        self.price = price
        self.value = value
        self.tid = 12345
        self.hash = "0xabc"
        self.time = 1234567890000
        self.is_buyer = True


class MockUser:
    """模拟 HLUser"""
    def __init__(self, id=1, is_demo=False, balance=10000.0):
        self.id = id
        self.is_demo = is_demo
        self.username = f"user_{id}"
        self.binance_api_key = "encrypted_key" if not is_demo else None
        self.binance_api_secret = "encrypted_secret" if not is_demo else None
        self.binance_balance = balance
        self.demo_balance = balance


class MockConfig:
    """模拟 HLCopyConfig"""
    def __init__(self, id=1, user_id=1, status=CopyStatus.ACTIVE):
        self.id = id
        self.user_id = user_id
        self.status = status
        self.copy_mode = CopyMode.RATIO.value
        self.copy_ratio = 1.0
        self.take_profit_percent = 5.0
        self.stop_loss_percent = 3.0
        self.source_platform = "binance"
        self.kol_account_id = None
        self.execution_mode = "binance"
        self.activation_required_snapshot = False


class MockPosition:
    """模拟 HLCopyPosition"""
    def __init__(self, id=1, config_id=1, symbol="BTCUSDT", status="open",
                 side="LONG", total_size=0.1, avg_entry_price=50000.0):
        self.id = id
        self.config_id = config_id
        self.symbol = symbol
        self.status = status
        self.side = side
        self.total_size = total_size
        self.avg_entry_price = avg_entry_price
        self.tp_order_id = None
        self.sl_order_id = None
        self.max_size = total_size
        self.max_leverage = 10
        self.total_volume = 0
        self.total_fee = 0
        self.trade_count = 0
        self.realized_pnl = 0
        self.opened_at = None
        self.closed_at = None
        self.holding_time = None


def make_params(config_id=1, user_id=1, trade_type=TradeType.OPEN, side="BUY",
                size=0.1, price=50000.0, symbol="BTCUSDT", reduce_only=False):
    """创建测试用 TradeParams"""
    kol_trade = MockKolTrade(price=price, size=size, value=size * price)
    return TradeParams(
        config_id=config_id,
        user_id=user_id,
        symbol=symbol,
        side=side,
        size=size,
        leverage=10,
        margin_type="cross",
        reduce_only=reduce_only,
        trade_type=trade_type,
        kol_trade=kol_trade
    )


# ---------------------------------------------------------------------------
# 可靠的 execute mock - 通过 entity name 路由
# ---------------------------------------------------------------------------

def _mock_execute_by_entity(db, position=None, trade=None, config=None):
    """通过查询的 entity name 可靠地路由 mock 返回值"""

    def make_result(obj):
        r = MagicMock()
        r.scalar_one_or_none.return_value = obj
        return r

    async def fake_execute(q):
        q_str = str(q)
        # HLCopyTrade 查询字符串包含 "hl_copy_trade" 或 "HLCopyTrade"
        if 'hl_copy_trade' in q_str.lower() or 'HLCopyTrade' in q_str:
            return make_result(trade)
        # HLCopyPosition 查询字符串包含 "hl_copy_positions" 或 "HLCopyPosition"
        if 'hl_copy_positions' in q_str.lower() or 'HLCopyPosition' in q_str:
            return make_result(position)
        # HLCopyConfig 查询字符串包含 "hl_copy_configs" 或 "HLCopyConfig"
        if 'hl_copy_configs' in q_str.lower() or 'HLCopyConfig' in q_str:
            return make_result(config or MockConfig())
        return make_result(None)

    db.execute = fake_execute


# ---------------------------------------------------------------------------
# Test: _record_failure_safely
# ---------------------------------------------------------------------------

@pytest.mark.filterwarnings("ignore::RuntimeWarning")
class TestRecordFailureSafely:
    """测试 _record_failure_safely 回退到新 AsyncSessionLocal"""

    @pytest.mark.asyncio
    async def test_record_failure_primary_success(self):
        """主会话成功时直接记录，不创建备用会话"""
        executor = TradeExecutor()
        db = mock_async_db()

        with patch.object(executor._circuit_breaker, 'record_failure', new_callable=AsyncMock) as mock_record:
            await executor._record_failure_safely(user_id=1, error_type="UNKNOWN", db=db)

            mock_record.assert_called_once_with(1, "UNKNOWN", db)

    @pytest.mark.asyncio
    async def test_record_failure_fallback_on_primary_error(self):
        """主会话失败时，使用备用 AsyncSessionLocal"""
        executor = TradeExecutor()
        db = mock_async_db()

        with patch.object(executor._circuit_breaker, 'record_failure', new_callable=AsyncMock) as mock_record:
            mock_record.side_effect = [Exception("Primary DB error"), None]
            db.rollback = AsyncMock()

            fallback_db = mock_async_db()

            # AsyncContextManager：真正的 async context manager，避免 MagicMock 的 auto-await 问题
            class AsyncContextManager:
                async def __aenter__(self):
                    return fallback_db
                async def __aexit__(self, *args):
                    pass

            async def fake_session_local(*args, **kwargs):
                return AsyncContextManager()

            with patch(
                'app.services.hyperliquid.copy_trade.trade_executor.AsyncSessionLocal',
                side_effect=fake_session_local
            ):
                await executor._record_failure_safely(user_id=1, error_type="UNKNOWN", db=db)
                assert mock_record.call_count == 1

    @pytest.mark.asyncio
    async def test_record_failure_both_fail(self):
        """主会话和备用会话都失败时，只记录日志不抛出异常"""
        executor = TradeExecutor()
        db = mock_async_db()

        with patch.object(executor._circuit_breaker, 'record_failure', new_callable=AsyncMock) as mock_record:
            mock_record.side_effect = Exception("Primary error")

            async def raise_error(*args, **kwargs):
                raise Exception("Fallback DB error")

            with patch(
                'app.services.hyperliquid.copy_trade.trade_executor.AsyncSessionLocal',
                side_effect=raise_error
            ):
                # 不应抛出异常
                await executor._record_failure_safely(user_id=1, error_type="UNKNOWN", db=db)


# ---------------------------------------------------------------------------
# Test: _update_position
# ---------------------------------------------------------------------------

class TestUpdatePosition:
    """测试 _update_position 开仓/加仓/减仓/平仓"""

    @pytest.mark.asyncio
    async def test_update_position_open_new(self):
        """无持仓时创建新持仓"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.OPEN, side="BUY")
        order_result = {"executedQty": 0.1, "avgPrice": 50000.0}

        # 无现有持仓
        _mock_execute_by_entity(db, position=None, trade=None, config=MockConfig())

        with patch.object(executor._statistics_service, 'update_config_stats', new_callable=AsyncMock):
            with patch.object(executor._statistics_service, 'update_trade_stats', new_callable=AsyncMock):
                result = await executor._update_position(params, order_result, db)

        assert result == TradeType.OPEN
        db.add.assert_called()

    @pytest.mark.asyncio
    async def test_update_position_add_existing(self):
        """同向加仓"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.ADD, side="BUY")
        order_result = {"executedQty": 0.05, "avgPrice": 51000.0}

        # 现有持仓：多头，与 BUY 同向
        existing_position = MockPosition(side="LONG", total_size=0.1, avg_entry_price=50000.0)
        _mock_execute_by_entity(db, position=existing_position, trade=None, config=MockConfig())

        with patch.object(executor._statistics_service, 'update_config_stats', new_callable=AsyncMock):
            result = await executor._update_position(params, order_result, db)

        assert result == TradeType.ADD
        assert existing_position.total_size == pytest.approx(0.15, abs=1e-9)

    @pytest.mark.asyncio
    async def test_update_position_reduce(self):
        """反向减仓（部分平仓）"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.REDUCE, side="SELL")
        order_result = {"executedQty": 0.03, "avgPrice": 49000.0}

        # 现有持仓：多头，与 SELL 反向
        existing_position = MockPosition(side="LONG", total_size=0.1, avg_entry_price=50000.0)
        _mock_execute_by_entity(db, position=existing_position, trade=None, config=MockConfig())

        with patch.object(executor._statistics_service, 'update_config_stats', new_callable=AsyncMock):
            result = await executor._update_position(params, order_result, db)

        assert result == TradeType.REDUCE
        assert existing_position.total_size == pytest.approx(0.07, abs=1e-9)

    @pytest.mark.asyncio
    async def test_update_position_close_full(self):
        """反向平仓（完全平仓）"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.CLOSE, side="SELL")
        order_result = {"executedQty": 0.1, "avgPrice": 49000.0}

        # 现有持仓：多头，数量相同
        existing_position = MockPosition(side="LONG", total_size=0.1, avg_entry_price=50000.0)
        _mock_execute_by_entity(db, position=existing_position, trade=None, config=MockConfig())

        with patch.object(executor._statistics_service, 'update_config_stats', new_callable=AsyncMock):
            with patch.object(executor._statistics_service, 'update_trade_stats', new_callable=AsyncMock):
                result = await executor._update_position(params, order_result, db)

        assert result == TradeType.CLOSE
        assert existing_position.status == "closed"
        assert existing_position.total_size == 0

    @pytest.mark.asyncio
    async def test_update_position_zero_filled_size(self):
        """成交数量为 0 时返回 None"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params()
        order_result = {"executedQty": 0, "avgPrice": 50000.0}

        result = await executor._update_position(params, order_result, db)
        assert result is None

    @pytest.mark.asyncio
    async def test_update_position_reverse_open_to_add(self):
        """signal 判断为开仓，但实际是同向加仓（异常修正）"""
        executor = TradeExecutor()
        db = mock_async_db()

        # signal 判断为 OPEN，但持仓已存在且同向
        params = make_params(trade_type=TradeType.OPEN, side="BUY")
        order_result = {"executedQty": 0.05, "avgPrice": 51000.0}

        existing_position = MockPosition(side="LONG", total_size=0.1, avg_entry_price=50000.0)
        _mock_execute_by_entity(db, position=existing_position, trade=None, config=MockConfig())

        with patch.object(executor._statistics_service, 'update_config_stats', new_callable=AsyncMock):
            result = await executor._update_position(params, order_result, db)

        # 实际修正为 ADD
        assert result == TradeType.ADD


# ---------------------------------------------------------------------------
# Test: _save_trade_record
# ---------------------------------------------------------------------------

class TestSaveTradeRecord:
    """测试 _save_trade_record 保存 HLCopyTrade"""

    @pytest.mark.asyncio
    async def test_save_trade_record_open(self):
        """保存开仓交易记录"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.OPEN, side="BUY")
        order_result = {"executedQty": 0.1, "avgPrice": 50000.0, "orderId": "12345"}

        position = MockPosition(id=1, config_id=1, symbol="BTCUSDT")
        _mock_execute_by_entity(db, position=position)

        await executor._save_trade_record(params, order_result, db, TradeType.OPEN)

        db.add.assert_called_once()
        db.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_save_trade_record_reduce_to_close(self):
        """减仓导致完全平仓时，trade_type 从 reduce 改为 close"""
        executor = TradeExecutor()
        db = mock_async_db()

        params = make_params(trade_type=TradeType.REDUCE, side="SELL")
        order_result = {"executedQty": 0.1, "avgPrice": 49000.0, "orderId": "12345"}

        position = MockPosition(id=1, config_id=1, symbol="BTCUSDT", status="closed")
        _mock_execute_by_entity(db, position=position)

        await executor._save_trade_record(params, order_result, db, TradeType.REDUCE)

        db.add.assert_called_once()
        trade_record = db.add.call_args[0][0]
        assert trade_record.trade_type == "close"


# ---------------------------------------------------------------------------
# Test: _check_and_pause_low_balance
# ---------------------------------------------------------------------------

@pytest.mark.filterwarnings("ignore::RuntimeWarning")
class TestCheckAndPauseLowBalance:
    """测试 _check_and_pause_low_balance 低余额自动暂停"""

    @pytest.mark.asyncio
    async def test_pause_when_balance_low(self):
        """余额低于阈值时暂停所有活跃配置"""
        executor = TradeExecutor()
        db = mock_async_db()

        user = MockUser(id=1, balance=3.0)

        config1 = MockConfig(id=1, user_id=1, status=CopyStatus.ACTIVE)
        config2 = MockConfig(id=2, user_id=1, status=CopyStatus.ACTIVE)

        result = MagicMock()
        result.scalars.return_value.all.return_value = [config1, config2]
        db.execute = AsyncMock(return_value=result)

        # mock redis_client.set 为 AsyncMock
        mock_redis = MagicMock()
        mock_redis.set = AsyncMock()
        mock_redis.get = AsyncMock(return_value=None)

        mock_sp_instance = MagicMock()
        mock_sp_instance.remove_config = AsyncMock()
        mock_sp_instance.set_user_balance = MagicMock()
        mock_sp_instance.get_user_balance = MagicMock(return_value=3.0)

        with patch('app.services.hyperliquid.copy_trade.trade_executor.redis_client', mock_redis):
            with patch('app.services.hyperliquid.copy_trade.trade_executor.get_signal_processor',
                        return_value=mock_sp_instance):
                await executor._check_and_pause_low_balance(user, db)

                assert config1.status == CopyStatus.PAUSED
                assert config2.status == CopyStatus.PAUSED
                db.commit.assert_awaited()
                assert mock_redis.set.call_count == 2
                assert mock_sp_instance.remove_config.call_count == 2

    @pytest.mark.asyncio
    async def test_no_pause_when_balance_sufficient(self):
        """余额充足时不暂停"""
        executor = TradeExecutor()
        db = mock_async_db()

        user = MockUser(id=1, balance=1000.0)

        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(return_value=result)

        await executor._check_and_pause_low_balance(user, db)

        db.commit.assert_not_called()


# ---------------------------------------------------------------------------
# Test: _place_tp_sl_orders
# ---------------------------------------------------------------------------

class TestPlaceTpSlOrders:
    """测试 _place_tp_sl_orders 下止盈止损单"""

    @pytest.mark.asyncio
    async def test_skip_when_orders_exist(self):
        """已有止盈止损单时跳过"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = "123"
        position.sl_order_id = "456"

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 3.0

        mock_service = AsyncMock()

        await executor._place_tp_sl_orders(
            position, config, mock_service, entry_price=50000.0,
            symbol="BTCUSDT", db=db
        )

        mock_service.place_order.assert_not_called()

    @pytest.mark.asyncio
    async def test_skip_invalid_entry_price(self):
        """入场价格无效时跳过"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = None
        position.sl_order_id = None

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 3.0

        mock_service = AsyncMock()

        await executor._place_tp_sl_orders(
            position, config, mock_service, entry_price=0,
            symbol="BTCUSDT", db=db
        )

        mock_service.place_order.assert_not_called()

    @pytest.mark.asyncio
    async def test_place_tp_for_long(self):
        """多头持仓下止盈单"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition(side="LONG")
        position.tp_order_id = None
        position.sl_order_id = None

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 0  # 禁用 SL，只开 TP

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value={"algoId": "789"})

        await executor._place_tp_sl_orders(
            position, config, mock_service, entry_price=50000.0,
            symbol="BTCUSDT", db=db
        )

        mock_service.place_order.assert_awaited_once()
        assert position.tp_order_id == "789"

    @pytest.mark.asyncio
    async def test_place_sl_for_short(self):
        """空头持仓下止损单"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition(side="SHORT")
        position.tp_order_id = None
        position.sl_order_id = None

        config = MockConfig()
        config.take_profit_percent = 0  # 禁用 TP，只开 SL
        config.stop_loss_percent = 3.0

        mock_service = AsyncMock()
        mock_service.place_order = AsyncMock(return_value={"algoId": "999"})

        await executor._place_tp_sl_orders(
            position, config, mock_service, entry_price=50000.0,
            symbol="BTCUSDT", db=db
        )

        mock_service.place_order.assert_awaited_once()
        assert position.sl_order_id == "999"


# ---------------------------------------------------------------------------
# Test: _cancel_tp_sl_orders
# ---------------------------------------------------------------------------

class TestCancelTpSlOrders:
    """测试 _cancel_tp_sl_orders 取消止盈止损单"""

    @pytest.mark.asyncio
    async def test_cancel_both_orders(self):
        """取消止盈和止损单"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = "123"
        position.sl_order_id = "456"

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock()

        await executor._cancel_tp_sl_orders(position, mock_service, "BTCUSDT", db)

        assert mock_service.cancel_order.await_count == 2
        assert position.tp_order_id is None
        assert position.sl_order_id is None
        db.commit.assert_awaited()

    @pytest.mark.asyncio
    async def test_cancel_tp_only(self):
        """只有止盈单时只取消止盈"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = "123"
        position.sl_order_id = None

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock()

        await executor._cancel_tp_sl_orders(position, mock_service, "BTCUSDT", db)

        mock_service.cancel_order.assert_awaited_once()
        assert mock_service.cancel_order.call_args[1]["order_id"] == "123"

    @pytest.mark.asyncio
    async def test_cancel_nothing_when_no_orders(self):
        """没有订单时不做任何事"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = None
        position.sl_order_id = None

        mock_service = AsyncMock()
        mock_service.cancel_order = AsyncMock()

        await executor._cancel_tp_sl_orders(position, mock_service, "BTCUSDT", db)

        mock_service.cancel_order.assert_not_called()


# ---------------------------------------------------------------------------
# Test: _place_demo_tp_sl_orders
# ---------------------------------------------------------------------------

class TestPlaceDemoTpSlOrders:
    """测试 _place_demo_tp_sl_orders Demo 用户止盈止损（不实际下单）"""

    @pytest.mark.asyncio
    async def test_demo_skip_when_exist(self):
        """已有止盈止损时跳过"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition()
        position.tp_order_id = "DEMO_TP_123"
        position.sl_order_id = "DEMO_SL_456"

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 3.0

        await executor._place_demo_tp_sl_orders(
            position, config, entry_price=50000.0, symbol="BTCUSDT", db=db
        )

        assert position.tp_order_id == "DEMO_TP_123"

    @pytest.mark.asyncio
    async def test_demo_place_tp_sl(self):
        """Demo 用户记录止盈止损"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition(side="LONG")
        position.tp_order_id = None
        position.sl_order_id = None

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 3.0

        await executor._place_demo_tp_sl_orders(
            position, config, entry_price=50000.0, symbol="BTCUSDT", db=db
        )

        assert position.tp_order_id is not None
        assert position.sl_order_id is not None
        assert position.tp_order_id.startswith("DEMO_TP_")
        assert position.sl_order_id.startswith("DEMO_SL_")
        db.commit.assert_awaited()

    @pytest.mark.asyncio
    async def test_demo_short_position_tp_sl(self):
        """空头持仓 Demo 止盈止损"""
        executor = TradeExecutor()
        db = mock_async_db()

        position = MockPosition(side="SHORT")
        position.tp_order_id = None
        position.sl_order_id = None

        config = MockConfig()
        config.take_profit_percent = 5.0
        config.stop_loss_percent = 3.0

        await executor._place_demo_tp_sl_orders(
            position, config, entry_price=50000.0, symbol="BTCUSDT", db=db
        )

        assert position.tp_order_id is not None
        assert position.sl_order_id is not None


# ---------------------------------------------------------------------------
# Test: _ensure_funding_wallet_runtime_ready
# ---------------------------------------------------------------------------

class TestEnsureFundingWalletRuntimeReady:
    """测试 _ensure_funding_wallet_runtime_ready 资金钱包运行时门禁"""

    @pytest.mark.asyncio
    async def test_skip_for_binance_execution_mode(self):
        """币安执行模式跳过资金钱包检查"""
        executor = TradeExecutor()
        db = mock_async_db()

        config = MockConfig()
        config.execution_mode = "binance"
        config.activation_required_snapshot = True

        error, _ = await executor._ensure_funding_wallet_runtime_ready(config, db)
        assert error is None

    @pytest.mark.asyncio
    async def test_skip_when_snapshot_not_required(self):
        """未要求快照时跳过"""
        executor = TradeExecutor()
        db = mock_async_db()

        config = MockConfig()
        config.execution_mode = "hyperliquid_agent"
        config.activation_required_snapshot = False

        error, _ = await executor._ensure_funding_wallet_runtime_ready(config, db)
        assert error is None

    @pytest.mark.asyncio
    async def test_runtime_check_passes(self):
        """资金钱包检查通过"""
        executor = TradeExecutor()
        db = mock_async_db()

        config = MockConfig()
        config.execution_mode = "hyperliquid_agent"
        config.activation_required_snapshot = True

        with patch(
            'app.services.hyperliquid.copy_trade.trade_executor.CopyTradeAccessService'
        ) as mock_service_cls:
            mock_instance = MagicMock()
            mock_instance.assert_config_runtime_ready = AsyncMock()
            mock_service_cls.return_value = mock_instance

            error, _ = await executor._ensure_funding_wallet_runtime_ready(config, db)

            assert error is None
            mock_instance.assert_config_runtime_ready.assert_awaited_once_with(config)

    @pytest.mark.asyncio
    async def test_runtime_check_fails_auto_pause(self):
        """资金钱包检查失败时自动暂停配置"""
        executor = TradeExecutor()
        db = mock_async_db()

        config = MockConfig(id=1, user_id=1)
        config.execution_mode = "hyperliquid_agent"
        config.activation_required_snapshot = True

        with patch(
            'app.services.hyperliquid.copy_trade.trade_executor.CopyTradeAccessService'
        ) as mock_service_cls:
            mock_instance = MagicMock()
            mock_instance.assert_config_runtime_ready = AsyncMock(
                side_effect=ValueError("Funding wallet invalid")
            )
            mock_service_cls.return_value = mock_instance

            with patch(
                'app.services.hyperliquid.copy_trade.get_follow_master'
            ) as mock_fm:
                mock_fm_instance = MagicMock()
                mock_fm_instance.remove_config = AsyncMock()
                mock_fm.return_value = mock_fm_instance

                error, _ = await executor._ensure_funding_wallet_runtime_ready(config, db)

                assert error == "Funding wallet invalid"
                mock_fm_instance.remove_config.assert_awaited_once_with(
                    1, CopyStatus.PAUSED, CopyPauseReason.FUNDING_WALLET_INVALID
                )
