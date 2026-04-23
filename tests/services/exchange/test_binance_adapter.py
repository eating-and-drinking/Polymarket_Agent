"""BinanceAdapter 单元测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestBinanceAdapter:
    """BinanceAdapter 测试"""

    @pytest.fixture
    def mock_exchange(self):
        """创建 mock 的 CCXT binance 交易所"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.set_margin_mode = AsyncMock()
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_algo_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        exchange.set_sandbox_mode = MagicMock()
        return exchange

    @pytest.fixture
    def adapter(self, mock_exchange):
        """创建 BinanceAdapter 实例（使用 mock）"""
        from app.services.exchange.binance_adapter import BinanceAdapter

        with patch('ccxt.binance', return_value=mock_exchange):
            adapter = BinanceAdapter('test_key', 'test_secret', testnet=True)
            adapter._exchange = mock_exchange
        return adapter

    @pytest.mark.asyncio
    async def test_create_order_market(self, adapter, mock_exchange):
        """测试市价下单"""
        mock_exchange.create_order.return_value = {
            'id': '123456',
            'symbol': 'BTCUSDT',
            'type': 'market',
            'side': 'BUY',
            'amount': 0.001,
            'status': 'closed',
            'average': 50000.0
        }

        result = await adapter.create_order(
            symbol='BTCUSDT',
            side='BUY',
            order_type='market',
            size=0.001
        )

        mock_exchange.create_order.assert_called_once_with(
            symbol='BTCUSDT',
            type='market',
            side='BUY',
            amount=0.001,
            price=None,
            params={}
        )
        assert result['id'] == '123456'
        assert result['symbol'] == 'BTCUSDT'

    @pytest.mark.asyncio
    async def test_create_order_limit(self, adapter, mock_exchange):
        """测试限价下单"""
        mock_exchange.create_order.return_value = {
            'id': '123457',
            'symbol': 'ETHUSDT',
            'type': 'limit',
            'side': 'SELL',
            'price': 3000.0
        }

        result = await adapter.create_order(
            symbol='ETHUSDT',
            side='SELL',
            order_type='limit',
            size=0.1,
            price=3000.0
        )

        assert result['id'] == '123457'
        assert result['price'] == 3000.0

    @pytest.mark.asyncio
    async def test_create_order_with_params(self, adapter, mock_exchange):
        """测试带额外参数下单"""
        mock_exchange.create_order.return_value = {'id': '123'}

        await adapter.create_order(
            symbol='BTCUSDT',
            side='BUY',
            order_type='market',
            size=0.001,
            params={'positionSide': 'LONG'}
        )

        mock_exchange.create_order.assert_called_once()
        call_kwargs = mock_exchange.create_order.call_args[1]
        assert call_kwargs['params'] == {'positionSide': 'LONG'}

    @pytest.mark.asyncio
    async def test_set_leverage(self, adapter, mock_exchange):
        """测试设置杠杆"""
        result = await adapter.set_leverage('BTCUSDT', 10)

        mock_exchange.set_leverage.assert_called_once_with(10, 'BTCUSDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_set_margin_type_cross(self, adapter, mock_exchange):
        """测试设置全仓模式"""
        result = await adapter.set_margin_type('BTCUSDT', 'CROSSED')

        mock_exchange.set_margin_mode.assert_called_once_with('CROSSED', 'BTCUSDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_set_margin_type_isolated(self, adapter, mock_exchange):
        """测试设置逐仓模式"""
        result = await adapter.set_margin_type('BTCUSDT', 'ISOLATED')

        mock_exchange.set_margin_mode.assert_called_once_with('ISOLATED', 'BTCUSDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_get_balance(self, adapter, mock_exchange):
        """测试获取余额"""
        mock_exchange.fetch_balance.return_value = {
            'USDT': {'free': 1000.0, 'used': 500.0, 'total': 1500.0}
        }

        result = await adapter.get_balance()

        assert result == 1000.0
        mock_exchange.fetch_balance.assert_called_once_with({'type': 'future'})

    @pytest.mark.asyncio
    async def test_get_balance_no_usdt(self, adapter, mock_exchange):
        """测试获取余额但无 USDT"""
        mock_exchange.fetch_balance.return_value = {}

        result = await adapter.get_balance()
        assert result == 0.0

    @pytest.mark.asyncio
    async def test_get_positions(self, adapter, mock_exchange):
        """测试获取所有持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTCUSDT', 'contracts': 1.0, 'leverage': 10},
            {'symbol': 'ETHUSDT', 'contracts': 0.0, 'leverage': 5},  # 空持仓应该被过滤
        ]

        result = await adapter.get_positions()

        assert len(result) == 1
        assert result[0]['symbol'] == 'BTCUSDT'

    @pytest.mark.asyncio
    async def test_get_position_found(self, adapter, mock_exchange):
        """测试获取指定持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTCUSDT', 'contracts': 1.0},
            {'symbol': 'ETHUSDT', 'contracts': 2.0},
        ]

        result = await adapter.get_position('ETHUSDT')

        assert result is not None
        assert result['symbol'] == 'ETHUSDT'
        assert result['contracts'] == 2.0

    @pytest.mark.asyncio
    async def test_get_position_not_found(self, adapter, mock_exchange):
        """测试获取不存在的持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTCUSDT', 'contracts': 1.0},
        ]

        result = await adapter.get_position('NOTEXIST')
        assert result is None

    @pytest.mark.asyncio
    async def test_cancel_order(self, adapter, mock_exchange):
        """测试取消订单"""
        result = await adapter.cancel_order('123456', 'BTCUSDT')

        mock_exchange.cancel_order.assert_called_once_with('123456', 'BTCUSDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_get_order(self, adapter, mock_exchange):
        """测试获取订单"""
        mock_exchange.fetch_order.return_value = {
            'id': '123456',
            'status': 'open'
        }

        result = await adapter.get_order('123456', 'BTCUSDT')

        mock_exchange.fetch_order.assert_called_once_with('123456', 'BTCUSDT')
        assert result['id'] == '123456'

    @pytest.mark.asyncio
    async def test_get_order_algo(self, adapter, mock_exchange):
        """测试获取条件单"""
        mock_exchange.fetch_algo_order.return_value = {
            'id': '123456',
            'status': 'open',
            'type': 'stop'
        }

        result = await adapter.get_order('123456', 'BTCUSDT', is_algo=True)

        mock_exchange.fetch_algo_order.assert_called_once_with('123456', 'BTCUSDT')
        assert result['type'] == 'stop'

    @pytest.mark.asyncio
    async def test_get_open_orders(self, adapter, mock_exchange):
        """测试获取挂单"""
        mock_exchange.fetch_open_orders.return_value = [
            {'id': '1', 'symbol': 'BTCUSDT'},
            {'id': '2', 'symbol': 'ETHUSDT'},
        ]

        result = await adapter.get_open_orders()

        assert len(result) == 2
        mock_exchange.fetch_open_orders.assert_called_once_with(None)

    @pytest.mark.asyncio
    async def test_get_open_orders_with_symbol(self, adapter, mock_exchange):
        """测试获取指定交易对挂单"""
        mock_exchange.fetch_open_orders.return_value = [
            {'id': '1', 'symbol': 'BTCUSDT'},
        ]

        result = await adapter.get_open_orders('BTCUSDT')

        mock_exchange.fetch_open_orders.assert_called_once_with('BTCUSDT')
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_fetch_my_trades(self, adapter, mock_exchange):
        """测试获取成交记录"""
        mock_exchange.fetch_my_trades.return_value = [
            {'id': '1', 'order': '123', 'commission': 0.1},
            {'id': '2', 'order': '124', 'commission': 0.2},
        ]

        result = await adapter.fetch_my_trades('BTCUSDT', limit=100)

        mock_exchange.fetch_my_trades.assert_called_once_with('BTCUSDT', None, 100)
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_get_current_price(self, adapter, mock_exchange):
        """测试获取当前价格"""
        mock_exchange.fetch_ticker.return_value = {'last': 50000.0}

        result = await adapter.get_current_price('BTCUSDT')

        mock_exchange.fetch_ticker.assert_called_once_with('BTCUSDT')
        assert result == 50000.0


class TestBinanceAdapterFactory:
    """BinanceAdapter 工厂测试"""

    def test_create_binance(self):
        """测试创建币安适配器"""
        from app.services.exchange.factory import ExchangeAdapterFactory

        adapter = ExchangeAdapterFactory.create_binance('key', 'secret', testnet=True)
        from app.services.exchange.binance_adapter import BinanceAdapter
        assert isinstance(adapter, BinanceAdapter)

    def test_create_exchange_type(self):
        """测试通过 ExchangeType 创建"""
        from app.services.exchange.factory import ExchangeAdapterFactory, ExchangeType

        adapter = ExchangeAdapterFactory.create(
            ExchangeType.BINANCE, 'key', 'secret', False
        )
        from app.services.exchange.binance_adapter import BinanceAdapter
        assert isinstance(adapter, BinanceAdapter)

    def test_unsupported_exchange(self):
        """测试不支持的交易所"""
        from app.services.exchange.factory import ExchangeAdapterFactory, ExchangeType

        with pytest.raises(ValueError):
            ExchangeAdapterFactory.create(ExchangeType('unknown'), None, None)
