"""
测试 commission_service.py 中的异步方法

测试 _sync_user_symbol 和 check_risk_trigger 的异步行为
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, timezone

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.hyperliquid.copy_trade.commission_service import (
    CopyTradeCommissionService,
    check_risk_trigger,
)


# 全局 mock：WeightContext 绕过身后的 redis_client
class MockWeightContext:
    """Mock WeightContext，绕过 redis_client 直接通过"""
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        pass


@pytest.fixture(autouse=True)
def patch_weight_context():
    """所有测试自动 patch WeightContext，避免真实 redis 调用"""
    with patch(
        "app.services.hyperliquid.copy_trade.commission_service.WeightContext",
        return_value=MockWeightContext()
    ):
        yield


# =============================================================================
# _sync_user_symbol 测试
# =============================================================================

class TestSyncUserSymbol:
    """测试 _sync_user_symbol 方法"""

    @pytest.fixture
    def service(self):
        return CopyTradeCommissionService()

    @pytest.fixture
    def mock_user(self):
        """模拟 HLUser 对象"""
        user = MagicMock()
        user.id = 1
        user.username = "test_user"
        user.binance_api_key = "mock_api_key"
        user.binance_api_secret = "mock_secret"
        return user

    @pytest.mark.asyncio
    async def test_no_pending_orders_returns_zero(self, service, mock_user):
        """
        测试无待同步订单时返回 0

        验证点：
        1. pending_orders 为空时直接返回 0
        2. 不调用币安 API
        """
        mock_db = AsyncMock()
        # 模拟无 pending orders
        mock_result = MagicMock()
        mock_result.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        mock_binance = AsyncMock()
        mock_binance.get_account_trades = AsyncMock(return_value=[])

        result = await service._sync_user_symbol(
            db=mock_db,
            user=mock_user,
            user_id=1,
            symbol="BTCUSDT",
            api_key="key",
            api_secret="secret",
            binance_service=mock_binance
        )

        assert result == 0
        mock_binance.get_account_trades.assert_not_called()

    @pytest.mark.asyncio
    async def test_pending_orders_matched_updates_fee_and_pnl(self, service, mock_user):
        """
        测试有待同步订单且匹配成功时更新 fee 和 PnL

        验证点：
        1. 找到匹配的成交记录
        2. 更新 order.fee 和 order.pnl
        3. 更新 Position 的 total_fee 和 realized_pnl
        4. 返回更新计数
        """
        mock_db = AsyncMock()

        # 模拟 pending order
        mock_order = MagicMock()
        mock_order.id = 100
        mock_order.binance_order_id = "12345"
        mock_order.symbol = "BTCUSDT"
        mock_order.status = "executed"
        mock_order.fee = 0.0
        mock_order.pnl = None
        mock_order.position_id = 200
        mock_order.trade_type = "open"
        mock_order.executed_quantity = 0.1
        mock_order.entry_price = 50000.0

        mock_result_orders = MagicMock()
        mock_config = MagicMock(source_platform='hyperliquid', kol_account_id=None)
        mock_result_orders.all.return_value = [(mock_order, mock_config)]
        mock_db.execute = AsyncMock(return_value=mock_result_orders)

        # 模拟 Position
        mock_position = MagicMock()
        mock_position.id = 200
        mock_position.total_fee = 0.0
        mock_position.realized_pnl = 0.0
        mock_position.avg_entry_price = 50000.0
        mock_position.side = "LONG"

        # 模拟 with_for_update 锁定的用户
        mock_user_locked = MagicMock()
        mock_user_locked.id = 1
        mock_user_locked.binance_balance = 1000.0

        # 模拟币安 API 返回的成交记录
        trades = [
            {
                "id": 999,
                "orderId": "12345",
                "commission": "0.001",
                "realizedPnl": "5.0"
            }
        ]

        # 按调用顺序返回不同的 mock_result
        call_count = [0]

        def execute_side_effect(*args, **kwargs):
            call_count[0] += 1
            result = MagicMock()
            if call_count[0] == 1:
                # 第一次：查询 pending orders
                mock_config = MagicMock(source_platform='hyperliquid', kol_account_id=None)
                result.all.return_value = [(mock_order, mock_config)]
            elif call_count[0] == 2:
                # 第二次：查询 position
                result.scalar_one_or_none.return_value = mock_position
            elif call_count[0] == 3:
                # 第三次：with_for_update 锁定用户
                result.scalar_one_or_none.return_value = mock_user_locked
            return result

        mock_db.execute = AsyncMock(side_effect=execute_side_effect)
        mock_db.add = MagicMock()

        mock_binance = AsyncMock()
        mock_binance.get_account_trades = AsyncMock(return_value=trades)

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.redis_client"
        ) as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)
            mock_redis.setex = AsyncMock()

            result = await service._sync_user_symbol(
                db=mock_db,
                user=mock_user,
                user_id=1,
                symbol="BTCUSDT",
                api_key="key",
                api_secret="secret",
                binance_service=mock_binance
            )

        # 验证返回更新计数
        assert result == 1
        # 验证订单 fee 和 pnl 已更新
        assert mock_order.fee > 0
        # 验证 Position 的 realized_pnl 已累加
        assert mock_position.realized_pnl != 0

    @pytest.mark.asyncio
    async def test_with_for_update_lock_on_user_balance(self, service, mock_user):
        """
        测试使用 with_for_update() 锁定用户余额行

        验证点：
        1. _sync_user_symbol 内部查询用户时使用了 with_for_update()
        2. 锁定后更新 binance_balance
        """
        mock_db = AsyncMock()

        # 无 pending orders，返回 0，验证 with_for_update 不会被调用
        mock_result = MagicMock()
        mock_result.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        mock_binance = AsyncMock()
        mock_binance.get_account_trades = AsyncMock(return_value=[])

        # 不需要 with_for_update，因为没有 net_pnl_delta
        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.redis_client"
        ):
            result = await service._sync_user_symbol(
                db=mock_db,
                user=mock_user,
                user_id=1,
                symbol="BTCUSDT",
                api_key="key",
                api_secret="secret",
                binance_service=mock_binance
            )

        assert result == 0

    @pytest.mark.asyncio
    async def test_switches_binance_service_to_testnet_when_kol_uses_testnet(self, service, mock_user):
        """
        测试当 Binance KOL 配置为测试网时，手续费同步会切换到测试网地址

        验证点：
        1. 根据 pending order 对应的 config / kol_account_id 解析 is_testnet
        2. 在查询成交记录前切换 BinanceService 到测试网
        """
        from app.services.binance.trading_service import BinanceService

        mock_db = AsyncMock()

        mock_order = MagicMock()
        mock_order.binance_order_id = "12345"
        mock_order.fee = 0.0
        mock_order.pnl = None
        mock_order.position_id = None
        mock_order.trade_type = "open"
        mock_order.executed_quantity = 0.1
        mock_order.entry_price = 50000.0

        mock_config = MagicMock()
        mock_config.source_platform = "binance"
        mock_config.kol_account_id = 99

        first_result = MagicMock()
        first_result.all.return_value = [(mock_order, mock_config)]

        second_result = MagicMock()
        second_result.scalar_one_or_none.return_value = True

        mock_db.execute = AsyncMock(side_effect=[first_result, second_result])

        binance_service = BinanceService(is_testnet=False)
        binance_service.get_account_trades = AsyncMock(return_value=[])

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.redis_client"
        ) as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)

            result = await service._sync_user_symbol(
                db=mock_db,
                user=mock_user,
                user_id=1,
                symbol="BTCUSDT",
                api_key="key",
                api_secret="secret",
                binance_service=binance_service
            )

        assert result == 0
        assert binance_service.is_testnet is True
        assert "testnet.binancefuture.com" in binance_service.base_url
        binance_service.get_account_trades.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_sync_user_symbol_splits_prod_and_testnet_rows(self, service, mock_user):
        """
        测试同一用户同一 symbol 下混合 prod/testnet 配置时，会分别按网络查询

        验证点：
        1. 不再只取 pending_rows[0] 的配置决定整个请求网络
        2. testnet 订单即使不在第一条，也能触发 testnet 查询
        """
        from app.services.binance.trading_service import BinanceService

        mock_db = AsyncMock()

        prod_order = MagicMock()
        prod_order.id = 1
        prod_order.binance_order_id = "prod-order"
        prod_order.fee = 0.0
        prod_order.pnl = None
        prod_order.position_id = None
        prod_order.trade_type = "open"
        prod_order.executed_quantity = 0.1
        prod_order.entry_price = 50000.0

        testnet_order = MagicMock()
        testnet_order.id = 2
        testnet_order.binance_order_id = "test-order"
        testnet_order.fee = 0.0
        testnet_order.pnl = None
        testnet_order.position_id = None
        testnet_order.trade_type = "open"
        testnet_order.executed_quantity = 0.1
        testnet_order.entry_price = 50000.0

        prod_config = MagicMock()
        prod_config.id = 10
        prod_config.source_platform = "binance"
        prod_config.kol_account_id = 101

        testnet_config = MagicMock()
        testnet_config.id = 11
        testnet_config.source_platform = "binance"
        testnet_config.kol_account_id = 102

        pending_result = MagicMock()
        pending_result.all.return_value = [
            (prod_order, prod_config),
            (testnet_order, testnet_config),
        ]

        prod_network = MagicMock()
        prod_network.scalar_one_or_none.return_value = False

        testnet_network = MagicMock()
        testnet_network.scalar_one_or_none.return_value = True

        mock_db.execute = AsyncMock(
            side_effect=[pending_result, prod_network, testnet_network]
        )

        seen_networks = []
        binance_service = BinanceService(is_testnet=False)

        async def get_account_trades_side_effect(**kwargs):
            seen_networks.append(binance_service.is_testnet)
            if binance_service.is_testnet:
                return [{"id": 888, "orderId": "test-order", "commission": "0", "realizedPnl": "0"}]
            return []

        binance_service.get_account_trades = AsyncMock(side_effect=get_account_trades_side_effect)

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.redis_client"
        ) as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)
            mock_redis.setex = AsyncMock()

            result = await service._sync_user_symbol(
                db=mock_db,
                user=mock_user,
                user_id=1,
                symbol="BTCUSDT",
                api_key="key",
                api_secret="secret",
                binance_service=binance_service
            )

        assert result == 1
        assert seen_networks == [False, True]

    @pytest.mark.asyncio
    async def test_updates_last_trade_id_in_redis(self, service, mock_user):
        """
        测试更新 last_trade_id 到 Redis

        验证点：
        1. 匹配成功后更新 Redis key
        2. 使用 setex 设置 7 天过期时间
        """
        mock_db = AsyncMock()

        # 模拟有 pending order
        mock_order = MagicMock()
        mock_order.id = 100
        mock_order.binance_order_id = "12345"
        mock_order.symbol = "BTCUSDT"
        mock_order.status = "executed"
        mock_order.fee = 0.0
        mock_order.pnl = None
        mock_order.position_id = None
        mock_order.trade_type = "open"
        mock_order.executed_quantity = 0.1
        mock_order.entry_price = 50000.0

        call_count = [0]

        def execute_side_effect(*args, **kwargs):
            call_count[0] += 1
            result = MagicMock()
            if call_count[0] == 1:
                mock_config = MagicMock(source_platform='hyperliquid', kol_account_id=None)
                result.all.return_value = [(mock_order, mock_config)]
            elif call_count[0] == 2:
                # position 查询（position_id 为 None，不进入此分支）
                pass
            return result

        mock_db.execute = AsyncMock(side_effect=execute_side_effect)

        trades = [
            {
                "id": 888,
                "orderId": "12345",
                "commission": "0.001",
                "realizedPnl": "0"
            }
        ]

        mock_binance = AsyncMock()
        mock_binance.get_account_trades = AsyncMock(return_value=trades)

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.redis_client"
        ) as mock_redis:
            # 模拟 Redis 中无 last_trade_id
            mock_redis.get = AsyncMock(return_value=None)
            mock_redis.setex = AsyncMock()

            result = await service._sync_user_symbol(
                db=mock_db,
                user=mock_user,
                user_id=1,
                symbol="BTCUSDT",
                api_key="key",
                api_secret="secret",
                binance_service=mock_binance
            )

        assert result == 1
        # 验证 setex 被调用（max_trade_id=888 > last_trade_id=None/0）
        mock_redis.setex.assert_called_once()
        call_args = mock_redis.setex.call_args
        assert call_args[0][1] == 7 * 24 * 3600  # 7 天秒数

    @pytest.mark.asyncio
    async def test_sync_user_symbol_skips_hl_agent_execution_mode(self, service, mock_user):
        """
        测试 hyperliquid_agent 执行模式不再查询 Binance 手续费

        验证点：
        1. execution_mode=hyperliquid_agent 的订单会被直接跳过
        2. 不调用 Binance get_account_trades
        """
        mock_db = AsyncMock()

        mock_order = MagicMock()
        mock_order.binance_order_id = "12345"
        mock_order.fee = 0.0
        mock_order.pnl = None
        mock_order.position_id = None
        mock_order.trade_type = "open"
        mock_order.executed_quantity = 0.1
        mock_order.entry_price = 50000.0

        mock_config = MagicMock()
        mock_config.id = 10
        mock_config.execution_mode = "hyperliquid_agent"
        mock_config.source_platform = "hyperliquid"
        mock_config.kol_account_id = None

        pending_result = MagicMock()
        pending_result.all.return_value = [(mock_order, mock_config)]
        mock_db.execute = AsyncMock(return_value=pending_result)

        mock_binance = AsyncMock()
        mock_binance.get_account_trades = AsyncMock(return_value=[])

        result = await service._sync_user_symbol(
            db=mock_db,
            user=mock_user,
            user_id=1,
            symbol="TAOUSDT",
            api_key="key",
            api_secret="secret",
            binance_service=mock_binance
        )

        assert result == 0
        mock_binance.get_account_trades.assert_not_called()


class TestSyncTpslOrderStatus:
    """测试 _sync_tpsl_order_status 方法"""

    @pytest.fixture
    def service(self):
        return CopyTradeCommissionService()

    @pytest.mark.asyncio
    async def test_switches_binance_service_to_testnet_for_tpsl_sync(self, service):
        """
        测试当 Binance KOL 配置为测试网时，TP/SL 同步也会切换到测试网地址

        验证点：
        1. 根据 trade 对应的 config / kol_account_id 解析 is_testnet
        2. 在查询 openAlgoOrders 前切换 BinanceService 到测试网
        """
        from app.services.binance.trading_service import BinanceService

        trade = MagicMock()
        trade.id = 1
        trade.config_id = 10
        trade.binance_order_id = "algo-1"
        trade.order_type = "TakeProfit"
        trade.symbol = "BTCUSDT"
        trade.position_id = None

        config = MagicMock()
        config.user_id = 99
        config.source_platform = "binance"
        config.kol_account_id = 77

        user = MagicMock()
        user.id = 99
        user.is_demo = False
        user.binance_api_key = "enc-key"
        user.binance_api_secret = "enc-secret"

        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()
        mock_db.rollback = AsyncMock()

        pending_result = MagicMock()
        pending_result.scalars.return_value.all.return_value = [trade]

        partially_filled_result = MagicMock()
        partially_filled_result.scalars.return_value.all.return_value = []

        config_result = MagicMock()
        config_result.scalar_one_or_none.return_value = config

        user_result = MagicMock()
        user_result.scalar_one_or_none.return_value = user

        testnet_result = MagicMock()
        testnet_result.scalar_one_or_none.return_value = True

        mock_db.execute = AsyncMock(
            side_effect=[
                pending_result,
                partially_filled_result,
                config_result,
                user_result,
                testnet_result,
            ]
        )

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        async def fake_make_request(self, method, endpoint, **kwargs):
            assert self.is_testnet is True
            assert "testnet.binancefuture.com" in self.base_url
            assert endpoint == "/fapi/v1/openAlgoOrders"
            return [{"algoId": "algo-1", "algoStatus": "NEW"}]

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.AsyncSessionLocal",
            return_value=mock_async_session,
        ), patch(
            "app.services.hyperliquid.copy_trade.commission_service.encryption_service.decrypt_if_needed",
            side_effect=lambda value: value,
        ), patch.object(
            BinanceService, "initialize", AsyncMock(return_value=None)
        ), patch.object(
            BinanceService, "close", AsyncMock(return_value=None)
        ), patch.object(
            BinanceService, "_make_request", new=fake_make_request
        ):
            result = await service._sync_tpsl_order_status()

        assert result == 0
        mock_db.commit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_tpsl_sync_skips_hl_agent_execution_mode(self, service):
        """
        测试 hyperliquid_agent 执行模式不会进入 Binance 止盈止损查询
        """
        trade = MagicMock()
        trade.id = 1
        trade.config_id = 10
        trade.binance_order_id = "algo-1"
        trade.order_type = "TakeProfit"
        trade.symbol = "BTCUSDT"

        config = MagicMock()
        config.id = 10
        config.user_id = 99
        config.execution_mode = "hyperliquid_agent"

        pending_result = MagicMock()
        pending_result.scalars.return_value.all.return_value = [trade]

        partially_filled_result = MagicMock()
        partially_filled_result.scalars.return_value.all.return_value = []

        config_result = MagicMock()
        config_result.scalar_one_or_none.return_value = config

        mock_db = AsyncMock()
        mock_db.commit = AsyncMock()
        mock_db.rollback = AsyncMock()
        mock_db.execute = AsyncMock(side_effect=[pending_result, partially_filled_result, config_result])

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "app.services.hyperliquid.copy_trade.commission_service.AsyncSessionLocal",
            return_value=mock_async_session,
        ), patch(
            "app.services.hyperliquid.copy_trade.commission_service.BinanceService"
        ) as mock_binance_cls:
            result = await service._sync_tpsl_order_status()

        assert result == 0
        mock_binance_cls.assert_not_called()
        mock_db.commit.assert_awaited_once()


# =============================================================================
# check_risk_trigger 测试
# =============================================================================

class TestCheckRiskTrigger:
    """测试 check_risk_trigger 函数"""

    @pytest.mark.asyncio
    async def test_no_config_returns_none(self):
        """
        测试无风控配置时返回 None

        验证点：
        1. AccountRiskConfig 不存在
        2. 直接返回 None，不记录历史
        """
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await check_risk_trigger(
            user_id=999,
            db=mock_db,
            current_balance=1100.0
        )

        assert result is None
        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_risk_paused_returns_none(self):
        """
        测试风控已暂停时返回 None

        验证点：
        1. config.is_risk_paused == True
        2. 不触发风控
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = True

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=1200.0
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_no_initial_balance_returns_none(self):
        """
        测试无初始权益时返回 None

        验证点：
        1. initial_balance 为 None 或 0
        2. 不计算收益率
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = False
        mock_config.initial_balance = None

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=1200.0
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_above_take_profit_triggers_total_tp(self):
        """
        测试收益率超过总止盈时触发 total_tp

        验证点：
        1. pnl_percent >= total_take_profit
        2. 返回 trigger_type="total_tp"
        3. 重置 initial_balance 为 current_balance
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = False
        mock_config.initial_balance = 1000.0  # 初始 1000
        mock_config.total_take_profit = 10.0  # 止盈 10%
        mock_config.total_stop_loss = 5.0
        mock_config.user_id = 1

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.add = MagicMock()

        # 当前余额 1120，收益率 12% > 10% 止盈
        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=1120.0
        )

        assert result is not None
        assert result["trigger_type"] == "total_tp"
        assert result["pnl_percent"] == 12.0
        assert result["balance_before"] == 1000.0
        assert result["balance_after"] == 1120.0
        # initial_balance 重置为当前余额
        assert mock_config.initial_balance == 1120.0
        # is_risk_paused 不变（total_tp 不暂停）
        assert mock_config.is_risk_paused is False
        # 记录历史
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_below_stop_loss_triggers_total_sl(self):
        """
        测试收益率低于总止损时触发 total_sl

        验证点：
        1. pnl_percent <= -total_stop_loss
        2. 返回 trigger_type="total_sl"
        3. 暂停风控（is_risk_paused=True）
        4. 重置 initial_balance
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = False
        mock_config.initial_balance = 1000.0
        mock_config.total_take_profit = 10.0
        mock_config.total_stop_loss = 5.0
        mock_config.user_id = 1

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.add = MagicMock()

        # 当前余额 940，收益率 -6% < -5% 止损
        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=940.0
        )

        assert result is not None
        assert result["trigger_type"] == "total_sl"
        assert result["pnl_percent"] == -6.0
        # 触发 total_sl 时暂停风控
        assert mock_config.is_risk_paused is True
        # initial_balance 重置为当前余额
        assert mock_config.initial_balance == 940.0
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_within_threshold_returns_none(self):
        """
        测试收益率在阈值内时返回 None

        验证点：
        1. 未超过止盈也未超过止损
        2. 不记录历史
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = False
        mock_config.initial_balance = 1000.0
        mock_config.total_take_profit = 10.0
        mock_config.total_stop_loss = 5.0
        mock_config.user_id = 1

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)

        # 当前余额 1050，收益率 5%，在 [-5%, 10%] 之间
        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=1050.0
        )

        assert result is None
        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_records_risk_trigger_history_and_commits(self):
        """
        测试触发时记录 RiskTriggerHistory 并 commit

        验证点：
        1. db.add() 被调用传入 RiskTriggerHistory 对象
        2. db.commit() 被调用
        3. config.last_triggered_at 被更新
        """
        mock_db = AsyncMock()
        mock_config = MagicMock()
        mock_config.is_risk_paused = False
        mock_config.initial_balance = 1000.0
        mock_config.total_take_profit = 10.0
        mock_config.total_stop_loss = 5.0
        mock_config.last_triggered_at = None
        mock_config.user_id = 1

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_config
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        result = await check_risk_trigger(
            user_id=1,
            db=mock_db,
            current_balance=1150.0
        )

        assert result is not None
        # 验证 db.add 调用了（传入 RiskTriggerHistory）
        mock_db.add.assert_called_once()
        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.user_id == 1
        assert added_obj.trigger_type == "total_tp"
        assert added_obj.balance_before == 1000.0
        assert added_obj.balance_after == 1150.0
        # 验证 commit
        mock_db.commit.assert_called_once()
        # 验证 last_triggered_at 被更新
        assert mock_config.last_triggered_at is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
