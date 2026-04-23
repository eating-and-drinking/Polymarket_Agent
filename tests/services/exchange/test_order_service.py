"""UnifiedOrderService 单元测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestUnifiedOrderService:
    """UnifiedOrderService 测试"""

    @pytest.fixture
    def mock_adapter(self):
        """创建 mock 的 ExchangeAdapter"""
        adapter = MagicMock()
        adapter.set_leverage = AsyncMock(return_value=True)
        adapter.set_margin_type = AsyncMock(return_value=True)
        adapter.create_order = AsyncMock(return_value={
            'id': '123456',
            'symbol': 'BTCUSDT',
            'side': 'BUY',
            'type': 'market',
            'size': 0.1,
            'average': 50000.0,
            'status': 'closed'
        })
        adapter.get_position = AsyncMock(return_value={
            'symbol': 'BTCUSDT',
            'size': 0.1,
            'leverage': 10
        })
        adapter.cancel_order = AsyncMock(return_value=True)
        return adapter

    @pytest.fixture
    def order_service(self, mock_adapter):
        """创建 UnifiedOrderService 实例"""
        from app.services.unified.copy_order import UnifiedOrderService
        return UnifiedOrderService(mock_adapter)

    @pytest.mark.asyncio
    async def test_open_position_success(self, order_service, mock_adapter):
        """测试开仓成功"""
        result = await order_service.open_position(
            symbol='BTCUSDT',
            side='BUY',
            size=0.1,
            leverage=10,
            margin_type='CROSSED'
        )

        mock_adapter.set_leverage.assert_called_once_with('BTCUSDT', 10)
        mock_adapter.set_margin_type.assert_called_once_with('BTCUSDT', 'CROSSED')
        mock_adapter.create_order.assert_called_once()
        assert result['id'] == '123456'

    @pytest.mark.asyncio
    async def test_open_position_with_tp_sl(self, order_service, mock_adapter):
        """测试开仓带止盈止损"""
        mock_adapter.create_order.side_effect = [
            # 开仓订单
            {'id': '123', 'average': 50000.0},
            # 止盈
            {'id': 'tp1'},
            # 止损
            {'id': 'sl1'}
        ]

        result = await order_service.open_position(
            symbol='BTCUSDT',
            side='BUY',
            size=0.1,
            leverage=10,
            tp_percent=1.0,
            sl_percent=0.5
        )

        # 应该调用 3 次 create_order（开仓 + 止盈 + 止损）
        assert mock_adapter.create_order.call_count == 3

    @pytest.mark.asyncio
    async def test_open_position_auto_position_side(self, order_service, mock_adapter):
        """测试自动推断 positionSide"""
        await order_service.open_position(
            symbol='BTCUSDT',
            side='BUY',
            size=0.1,
            leverage=10
        )

        # BUY -> LONG
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['positionSide'] == 'LONG'

    @pytest.mark.asyncio
    async def test_open_position_short_auto_position_side(self, order_service, mock_adapter):
        """测试自动推断 positionSide（做空）"""
        await order_service.open_position(
            symbol='BTCUSDT',
            side='SELL',
            size=0.1,
            leverage=10
        )

        # SELL -> SHORT
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['positionSide'] == 'SHORT'

    @pytest.mark.asyncio
    async def test_close_position_success(self, order_service, mock_adapter):
        """测试平仓成功"""
        result = await order_service.close_position(
            symbol='BTCUSDT',
            side='SELL',
            position_side='LONG'
        )

        mock_adapter.create_order.assert_called_once()
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['reduceOnly'] is True
        assert call_args[1]['params']['positionSide'] == 'LONG'

    @pytest.mark.asyncio
    async def test_close_position_full_close(self, order_service, mock_adapter):
        """测试全平"""
        await order_service.close_position(
            symbol='BTCUSDT',
            side='SELL'
        )

        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['size'] == 0.1  # 全平

    @pytest.mark.asyncio
    async def test_close_position_no_position(self, order_service, mock_adapter):
        """测试无持仓时平仓"""
        mock_adapter.get_position.return_value = None

        with pytest.raises(ValueError, match="No position"):
            await order_service.close_position(
                symbol='BTCUSDT',
                side='SELL'
            )

    @pytest.mark.asyncio
    async def test_add_position(self, order_service, mock_adapter):
        """测试加仓"""
        result = await order_service.add_position(
            symbol='BTCUSDT',
            side='BUY',
            size=0.05,
            leverage=10,
            margin_type='CROSSED'
        )

        mock_adapter.set_leverage.assert_called_once()
        mock_adapter.set_margin_type.assert_called_once()
        assert result['id'] == '123456'

    @pytest.mark.asyncio
    async def test_reduce_position(self, order_service, mock_adapter):
        """测试减仓"""
        result = await order_service.reduce_position(
            symbol='BTCUSDT',
            side='SELL',
            size=0.05,
            position_side='LONG'
        )

        mock_adapter.create_order.assert_called_once()
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['reduceOnly'] is True

    @pytest.mark.asyncio
    async def test_reduce_position_no_position(self, order_service, mock_adapter):
        """测试无持仓时减仓"""
        mock_adapter.get_position.return_value = None

        with pytest.raises(ValueError, match="No position"):
            await order_service.reduce_position(
                symbol='BTCUSDT',
                side='SELL'
            )

    @pytest.mark.asyncio
    async def test_place_tp_sl_take_profit_long(self, order_service, mock_adapter):
        """测试止盈（做多）"""
        mock_adapter.create_order.return_value = {'id': 'tp1'}

        await order_service.place_tp_sl(
            symbol='BTCUSDT',
            side='BUY',
            size=0.1,
            entry_price=50000.0,
            tp_percent=1.0,
            sl_percent=None,
            position_side='LONG'
        )

        # 做多，止盈价格应该上涨 1%
        # 50000 * (1 + 1/100) = 50500
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['order_type'] == 'TAKE_PROFIT_MARKET'
        assert call_args[1]['params']['stopPrice'] == 50500.0

    @pytest.mark.asyncio
    async def test_place_tp_sl_take_profit_short(self, order_service, mock_adapter):
        """测试止盈（做空）"""
        mock_adapter.create_order.return_value = {'id': 'tp1'}

        await order_service.place_tp_sl(
            symbol='BTCUSDT',
            side='SELL',
            size=0.1,
            entry_price=50000.0,
            tp_percent=1.0,
            sl_percent=None,
            position_side='SHORT'
        )

        # 做空，止盈价格应该下跌 1%
        # 50000 * (1 - 1/100) = 49500
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['stopPrice'] == 49500.0

    @pytest.mark.asyncio
    async def test_place_tp_sl_stop_loss_long(self, order_service, mock_adapter):
        """测试止损（做多）"""
        mock_adapter.create_order.return_value = {'id': 'sl1'}

        await order_service.place_tp_sl(
            symbol='BTCUSDT',
            side='BUY',
            size=0.1,
            entry_price=50000.0,
            tp_percent=None,
            sl_percent=0.5,
            position_side='LONG'
        )

        # 做多，止损价格应该下跌 0.5%
        # 50000 * (1 - 0.5/100) = 49750
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['order_type'] == 'STOP_MARKET'
        assert call_args[1]['params']['stopPrice'] == 49750.0

    @pytest.mark.asyncio
    async def test_place_tp_sl_stop_loss_short(self, order_service, mock_adapter):
        """测试止损（做空）"""
        mock_adapter.create_order.return_value = {'id': 'sl1'}

        await order_service.place_tp_sl(
            symbol='BTCUSDT',
            side='SELL',
            size=0.1,
            entry_price=50000.0,
            tp_percent=None,
            sl_percent=0.5,
            position_side='SHORT'
        )

        # 做空，止损价格应该上涨 0.5%
        # 50000 * (1 + 0.5/100) = 50250
        call_args = mock_adapter.create_order.call_args
        assert call_args[1]['params']['stopPrice'] == pytest.approx(50250.0, rel=1e-9)

    @pytest.mark.asyncio
    async def test_cancel_tp_sl(self, order_service, mock_adapter):
        """测试取消止盈止损"""
        await order_service.cancel_tp_sl(
            symbol='BTCUSDT',
            order_ids=['tp1', 'sl1']
        )

        assert mock_adapter.cancel_order.call_count == 2

    @pytest.mark.asyncio
    async def test_cancel_tp_sl_partial_failure(self, order_service, mock_adapter):
        """测试取消止盈止损部分失败"""
        mock_adapter.cancel_order.side_effect = [True, Exception("Order not found")]

        # 不应该抛出异常
        await order_service.cancel_tp_sl(
            symbol='BTCUSDT',
            order_ids=['tp1', 'sl1']
        )

    @pytest.mark.asyncio
    async def test_get_position(self, order_service, mock_adapter):
        """测试获取持仓"""
        result = await order_service.get_position('BTCUSDT')

        mock_adapter.get_position.assert_called_once_with('BTCUSDT')
        assert result['symbol'] == 'BTCUSDT'

    @pytest.mark.asyncio
    async def test_get_balance(self, order_service, mock_adapter):
        """测试获取余额"""
        mock_adapter.get_balance = AsyncMock(return_value=1000.0)

        result = await order_service.get_balance()

        mock_adapter.get_balance.assert_called_once()
        assert result == 1000.0


class TestGetOrderService:
    """get_order_service 工厂函数测试"""

    def test_get_order_service_creates_new(self):
        """测试创建新的 OrderService"""
        from app.services.unified.copy_order import get_order_service, _order_services

        # 清空缓存
        _order_services.clear()

        with patch('app.services.unified.copy_order.ExchangeAdapterFactory.create') as mock_create:
            mock_adapter = MagicMock()
            mock_create.return_value = mock_adapter

            service = get_order_service('binance', 'key', 'secret', True)

            from app.services.exchange.factory import ExchangeType
            mock_create.assert_called_once_with(ExchangeType.BINANCE, 'key', 'secret', True)
            assert service._adapter is mock_adapter

    def test_get_order_service_returns_cached(self):
        """测试返回缓存的 OrderService"""
        from app.services.unified.copy_order import get_order_service, _order_services

        # 清空缓存
        _order_services.clear()

        with patch('app.services.unified.copy_order.ExchangeAdapterFactory.create') as mock_create:
            mock_adapter = MagicMock()
            mock_create.return_value = mock_adapter

            service1 = get_order_service('binance', 'key', 'secret', True)
            service2 = get_order_service('binance', 'key', 'secret', True)

            # 只应该创建一次
            assert mock_create.call_count == 1
            assert service1 is service2

    def test_get_order_service_different_keys(self):
        """测试不同 key 创建不同实例"""
        from app.services.unified.copy_order import get_order_service, _order_services

        # 清空缓存
        _order_services.clear()

        with patch('app.services.unified.copy_order.ExchangeAdapterFactory.create') as mock_create:
            mock_adapter1 = MagicMock()
            mock_adapter2 = MagicMock()
            mock_create.side_effect = [mock_adapter1, mock_adapter2]

            service1 = get_order_service('binance', 'key1', 'secret1', True)
            service2 = get_order_service('binance', 'key2', 'secret2', True)

            # 应该创建两次
            assert mock_create.call_count == 2
            assert service1 is not service2
