"""HyperliquidAdapter 单元测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestHyperliquidAdapter:
    """HyperliquidAdapter 测试"""

    @pytest.fixture
    def mock_exchange(self):
        """创建 mock 的 CCXT hyperliquid 交易所"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.load_markets = AsyncMock(return_value={
            'BTC/USDC:USDC': {'base': 'BTC'},
            'ETH/USDC:USDC': {'base': 'ETH'},
        })
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        return exchange

    @pytest.fixture
    def adapter(self, mock_exchange):
        """创建 HyperliquidAdapter 实例（使用 mock）"""
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter

        with patch('ccxt.hyperliquid', return_value=mock_exchange):
            adapter = HyperliquidAdapter('test_key', 'test_secret')
            adapter._exchange = mock_exchange
        return adapter

    @pytest.mark.asyncio
    async def test_create_order(self, adapter, mock_exchange):
        """测试下单"""
        mock_exchange.create_order.return_value = {
            'id': '123456',
            'symbol': 'BTC/USDT',
            'type': 'market',
            'side': 'BUY',
            'amount': 0.001
        }

        result = await adapter.create_order(
            symbol='BTC/USDT',
            side='BUY',
            order_type='market',
            size=0.001
        )

        mock_exchange.create_order.assert_called_once()
        assert result['id'] == '123456'

    @pytest.mark.asyncio
    async def test_set_leverage(self, adapter, mock_exchange):
        """测试设置杠杆"""
        result = await adapter.set_leverage('BTC/USDT', 10)

        mock_exchange.set_leverage.assert_called_once_with(10, 'BTC/USDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_set_margin_type_always_true(self, adapter, mock_exchange):
        """测试 Hyperliquid 不支持 isolated margin，始终返回 True"""
        result = await adapter.set_margin_type('BTC/USDT', 'ISOLATED')

        # Hyperliquid 不支持 set_margin_mode，所以不会调用
        mock_exchange.set_margin_mode.assert_not_called()
        assert result is True

    @pytest.mark.asyncio
    async def test_get_balance(self, adapter, mock_exchange):
        """测试获取余额"""
        mock_exchange.fetch_balance.return_value = {
            'USDC': {'free': 1000.0}
        }

        result = await adapter.get_balance()

        mock_exchange.fetch_balance.assert_called_once_with(params={})
        assert result == 1000.0

    @pytest.mark.asyncio
    async def test_get_balance_with_user_address(self, adapter, mock_exchange):
        """测试获取指定用户余额"""
        mock_exchange.fetch_balance.return_value = {
            'USDC': {'free': 2000.0}
        }

        result = await adapter.get_balance(user_address='0x123')

        mock_exchange.fetch_balance.assert_called_once_with(params={'user': '0x123'})
        assert result == 2000.0

    @pytest.mark.asyncio
    async def test_get_positions(self, adapter, mock_exchange):
        """测试获取所有持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTC/USDT', 'contracts': 1.0},
            {'symbol': 'ETH/USDT', 'contracts': 0.0},  # 空持仓
        ]

        result = await adapter.get_positions()

        assert len(result) == 1
        assert result[0]['symbol'] == 'BTC/USDT'

    @pytest.mark.asyncio
    async def test_get_positions_with_user_address(self, adapter, mock_exchange):
        """测试获取指定用户持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTC/USDT', 'contracts': 1.0},
        ]

        await adapter.get_positions(user_address='0x123')

        mock_exchange.fetch_positions.assert_called_once_with(symbols=None, params={'user': '0x123'})

    @pytest.mark.asyncio
    async def test_cancel_order(self, adapter, mock_exchange):
        """测试取消订单"""
        result = await adapter.cancel_order('123', 'BTC/USDT')

        mock_exchange.cancel_order.assert_called_once_with('123', 'BTC/USDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_get_order(self, adapter, mock_exchange):
        """测试获取订单"""
        mock_exchange.fetch_order.return_value = {'id': '123', 'status': 'open'}

        result = await adapter.get_order('123', 'BTC/USDT')

        mock_exchange.fetch_order.assert_called_once_with('123', 'BTC/USDT', params={})
        assert result['id'] == '123'

    @pytest.mark.asyncio
    async def test_fetch_my_trades(self, adapter, mock_exchange):
        """测试获取成交记录"""
        mock_exchange.fetch_my_trades.return_value = [
            {'id': '1', 'commission': 0.1, 'info': {'closedPnl': '10.5', 'dir': 'Close Long'}},
        ]

        result = await adapter.fetch_my_trades('BTC/USDT', since=1000, limit=50)

        mock_exchange.fetch_my_trades.assert_called_once()
        call_args = mock_exchange.fetch_my_trades.call_args
        assert call_args[0][0] == 'BTC/USDT'
        # 验证 closed_pnl 被正确提取
        assert result[0]['closed_pnl'] == 10.5
        assert result[0]['direction'] == 'Close Long'

    @pytest.mark.asyncio
    async def test_get_open_orders_normalizes_coin_symbol(self, adapter, mock_exchange):
        """测试查询挂单时把 BTC 归一化为 Hyperliquid market symbol"""
        mock_exchange.fetch_open_orders.return_value = []

        await adapter.get_open_orders(symbol='BTC', user_address='0x123')

        mock_exchange.fetch_open_orders.assert_called_once_with('BTC/USDC:USDC', params={'user': '0x123'})

    @pytest.mark.asyncio
    async def test_fetch_my_trades_normalizes_binance_style_symbol(self, adapter, mock_exchange):
        """测试查询成交时把 BTCUSDT 归一化为 Hyperliquid market symbol"""
        mock_exchange.fetch_my_trades.return_value = []

        await adapter.fetch_my_trades('BTCUSDT', limit=20, user_address='0x123')

        mock_exchange.fetch_my_trades.assert_called_once_with(
            'BTC/USDC:USDC',
            since=None,
            limit=20,
            params={'limit': 20, 'user': '0x123'},
        )

    @pytest.mark.asyncio
    async def test_get_current_price(self, adapter, mock_exchange):
        """测试获取当前价格"""
        mock_exchange.fetch_ticker.return_value = {'last': 50000.0}

        result = await adapter.get_current_price('BTC/USDT')

        mock_exchange.fetch_ticker.assert_called_once_with('BTC/USDT')
        assert result == 50000.0


class TestHyperliquidAdapterFactory:
    """HyperliquidAdapter 工厂测试"""

    def test_create_hyperliquid(self):
        """测试创建 Hyperliquid 适配器"""
        from app.services.exchange.factory import ExchangeAdapterFactory

        adapter = ExchangeAdapterFactory.create_hyperliquid('key', 'secret')
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter
        assert isinstance(adapter, HyperliquidAdapter)

    def test_create_hyperliquid_without_keys(self):
        """测试创建 Hyperliquid 适配器（无密钥）"""
        from app.services.exchange.factory import ExchangeAdapterFactory

        adapter = ExchangeAdapterFactory.create_hyperliquid()
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter
        assert isinstance(adapter, HyperliquidAdapter)

    def test_create_exchange_type(self):
        """测试通过 ExchangeType 创建"""
        from app.services.exchange.factory import ExchangeAdapterFactory, ExchangeType

        adapter = ExchangeAdapterFactory.create(
            ExchangeType.HYPERLIQUID, 'key', 'secret'
        )
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter
        assert isinstance(adapter, HyperliquidAdapter)


class TestHyperliquidAdapterTransfer:
    """测试 transfer 方法"""

    @pytest.fixture
    def mock_exchange_transfer(self):
        """创建带 transfer mock 的 exchange"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        exchange.transfer = AsyncMock()
        return exchange

    @pytest.fixture
    def adapter_transfer(self, mock_exchange_transfer):
        """创建带 mock 的适配器"""
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter

        with patch('ccxt.hyperliquid', return_value=mock_exchange_transfer):
            adapter = HyperliquidAdapter()
            adapter._exchange = mock_exchange_transfer
        return adapter

    @pytest.mark.asyncio
    async def test_transfer_to_perpetual(self, adapter_transfer, mock_exchange_transfer):
        """测试划转到永续合约"""
        mock_exchange_transfer.transfer = AsyncMock(return_value={'id': 'tx123'})

        result = await adapter_transfer.transfer(
            amount=100.0,
            direction='to_perpetual',
            user_address='0x123',
        )

        mock_exchange_transfer.transfer.assert_called_once_with(
            'USDC', 100.0, 'spot', 'swap', {'user': '0x123'}
        )
        assert result['success'] is True
        assert result['tx_hash'] == 'tx123'

    @pytest.mark.asyncio
    async def test_transfer_to_spot(self, adapter_transfer, mock_exchange_transfer):
        """测试划转到现货"""
        mock_exchange_transfer.transfer = AsyncMock(return_value={'id': 'tx456'})

        result = await adapter_transfer.transfer(
            amount=50.0,
            direction='to_spot',
            user_address='0x456',
        )

        mock_exchange_transfer.transfer.assert_called_once_with(
            'USDC', 50.0, 'swap', 'spot', {'user': '0x456'}
        )
        assert result['success'] is True
        assert result['tx_hash'] == 'tx456'

    @pytest.mark.asyncio
    async def test_transfer_without_user_address(self, adapter_transfer, mock_exchange_transfer):
        """测试不带用户地址的划转"""
        mock_exchange_transfer.transfer = AsyncMock(return_value={'id': 'tx789'})

        result = await adapter_transfer.transfer(
            amount=100.0,
            direction='to_perpetual',
        )

        mock_exchange_transfer.transfer.assert_called_once_with(
            'USDC', 100.0, 'spot', 'swap', {}
        )
        assert result['amount'] == 100.0


class TestHyperliquidAdapterCreateOrderWithTpSl:
    """测试 create_order_with_tp_sl 方法"""

    @pytest.fixture
    def mock_exchange_tpsl(self):
        """创建带 create_order mock 的 exchange"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        return exchange

    @pytest.fixture
    def adapter_tpsl(self, mock_exchange_tpsl):
        """创建带 mock 的适配器"""
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter

        with patch('ccxt.hyperliquid', return_value=mock_exchange_tpsl):
            adapter = HyperliquidAdapter()
            adapter._exchange = mock_exchange_tpsl
        return adapter

    @pytest.mark.asyncio
    async def test_create_order_with_tp_only(self, adapter_tpsl, mock_exchange_tpsl):
        """测试只带止盈的下单"""
        mock_exchange_tpsl.create_order = AsyncMock(return_value={
            'id': 'order123',
            'symbol': 'BTC',
            'side': 'BUY',
            'type': 'limit',
            'amount': 0.1,
            'status': 'open',
        })

        result = await adapter_tpsl.create_order_with_tp_sl(
            symbol='BTC',
            side='BUY',
            order_type='limit',
            size=0.1,
            price=50000.0,
            tp_price=55000.0,
        )

        call_kwargs = mock_exchange_tpsl.create_order.call_args[1]
        assert call_kwargs['params']['takeProfitPrice'] == 55000.0
        assert 'stopLossPrice' not in call_kwargs['params']

    @pytest.mark.asyncio
    async def test_create_order_with_sl_only(self, adapter_tpsl, mock_exchange_tpsl):
        """测试只带止损的下单"""
        mock_exchange_tpsl.create_order = AsyncMock(return_value={
            'id': 'order123',
            'symbol': 'BTC',
            'side': 'SELL',
            'type': 'limit',
            'amount': 0.1,
            'status': 'open',
        })

        result = await adapter_tpsl.create_order_with_tp_sl(
            symbol='BTC',
            side='SELL',
            order_type='limit',
            size=0.1,
            price=50000.0,
            sl_price=45000.0,
        )

        call_kwargs = mock_exchange_tpsl.create_order.call_args[1]
        assert call_kwargs['params']['stopLossPrice'] == 45000.0
        assert 'takeProfitPrice' not in call_kwargs['params']

    @pytest.mark.asyncio
    async def test_create_order_with_tp_and_sl(self, adapter_tpsl, mock_exchange_tpsl):
        """测试同时带止盈止损的下单"""
        mock_exchange_tpsl.create_order = AsyncMock(return_value={
            'id': 'order123',
            'symbol': 'BTC',
            'side': 'BUY',
            'type': 'limit',
            'amount': 0.1,
            'status': 'open',
        })

        result = await adapter_tpsl.create_order_with_tp_sl(
            symbol='BTC',
            side='BUY',
            order_type='limit',
            size=0.1,
            price=50000.0,
            tp_price=55000.0,
            sl_price=45000.0,
        )

        call_kwargs = mock_exchange_tpsl.create_order.call_args[1]
        assert call_kwargs['params']['takeProfitPrice'] == 55000.0
        assert call_kwargs['params']['stopLossPrice'] == 45000.0

    @pytest.mark.asyncio
    async def test_create_order_without_tp_sl(self, adapter_tpsl, mock_exchange_tpsl):
        """测试不带止盈止损的下单"""
        mock_exchange_tpsl.create_order = AsyncMock(return_value={
            'id': 'order123',
            'symbol': 'BTC',
            'side': 'BUY',
            'type': 'market',
            'amount': 0.1,
            'status': 'closed',
        })

        result = await adapter_tpsl.create_order_with_tp_sl(
            symbol='BTC',
            side='BUY',
            order_type='market',
            size=0.1,
        )

        call_kwargs = mock_exchange_tpsl.create_order.call_args[1]
        assert 'takeProfitPrice' not in call_kwargs['params']
        assert 'stopLossPrice' not in call_kwargs['params']

    @pytest.mark.asyncio
    async def test_create_order_with_extra_params(self, adapter_tpsl, mock_exchange_tpsl):
        """测试带额外参数的下单"""
        mock_exchange_tpsl.create_order = AsyncMock(return_value={
            'id': 'order123',
            'symbol': 'BTC',
            'side': 'BUY',
            'type': 'limit',
            'amount': 0.1,
            'status': 'open',
        })

        result = await adapter_tpsl.create_order_with_tp_sl(
            symbol='BTC',
            side='BUY',
            order_type='limit',
            size=0.1,
            price=50000.0,
            tp_price=55000.0,
            params={'reduceOnly': True},
        )

        call_kwargs = mock_exchange_tpsl.create_order.call_args[1]
        assert call_kwargs['params']['takeProfitPrice'] == 55000.0
        assert call_kwargs['params']['reduceOnly'] is True


class TestHyperliquidAdapterUserAddress:
    """测试读操作方法的 user_address 参数传递"""

    @pytest.fixture
    def mock_exchange(self):
        """创建 mock 的 CCXT hyperliquid 交易所"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        exchange.fetch_orders = AsyncMock()
        exchange.fetch_funding_history = AsyncMock()
        return exchange

    @pytest.fixture
    def adapter(self, mock_exchange):
        """创建 HyperliquidAdapter 实例（使用 mock）"""
        from app.services.exchange.hyperliquid_adapter import HyperliquidAdapter

        with patch('ccxt.hyperliquid', return_value=mock_exchange):
            adapter = HyperliquidAdapter()
            adapter._exchange = mock_exchange
        return adapter

    # --- get_open_orders ---

    @pytest.mark.asyncio
    async def test_get_open_orders_with_user_address(self, adapter, mock_exchange):
        """测试 get_open_orders 传递 user_address 到 CCXT"""
        expected = [{'id': '1', 'symbol': 'BTC/USDT', 'status': 'open'}]
        mock_exchange.fetch_open_orders.return_value = expected

        result = await adapter.get_open_orders('BTC/USDT', user_address='0xabc')

        mock_exchange.fetch_open_orders.assert_called_once_with(
            'BTC/USDT', params={'user': '0xabc'}
        )
        assert result == expected

    @pytest.mark.asyncio
    async def test_get_open_orders_without_user_address(self, adapter, mock_exchange):
        """测试 get_open_orders 不传 user_address 时保持向后兼容"""
        expected = [{'id': '2', 'symbol': 'ETH/USDT', 'status': 'open'}]
        mock_exchange.fetch_open_orders.return_value = expected

        result = await adapter.get_open_orders('ETH/USDT')

        mock_exchange.fetch_open_orders.assert_called_once_with('ETH/USDT', params={})
        assert result == expected

    # --- get_position ---

    @pytest.mark.asyncio
    async def test_get_position_with_user_address(self, adapter, mock_exchange):
        """测试 get_position 传递 user_address 到 get_positions"""
        mock_exchange.fetch_positions.return_value = [
            {
                'symbol': 'BTC/USDT', 'contracts': 1.0, 'side': 'long',
                'entryPrice': 50000, 'unrealizedPnl': 100, 'notional': 50000,
                'percentage': 2.0, 'liquidationPrice': 45000,
                'info': {'position': {'leverage': {'value': 10}}},
            }
        ]

        result = await adapter.get_position('BTC/USDT', user_address='0xabc')

        # 验证 get_positions 被传递了 user_address
        mock_exchange.fetch_positions.assert_called_once_with(symbols=None, params={'user': '0xabc'})
        assert result is not None
        assert result['symbol'] == 'BTC/USDT'

    @pytest.mark.asyncio
    async def test_get_position_without_user_address(self, adapter, mock_exchange):
        """测试 get_position 不传 user_address 时保持向后兼容"""
        mock_exchange.fetch_positions.return_value = [
            {
                'symbol': 'BTC/USDT', 'contracts': 1.0, 'side': 'long',
                'entryPrice': 50000, 'unrealizedPnl': 100, 'notional': 50000,
                'percentage': 2.0, 'liquidationPrice': 45000,
                'info': {'position': {'leverage': {'value': 10}}},
            }
        ]

        result = await adapter.get_position('BTC/USDT')

        mock_exchange.fetch_positions.assert_called_once_with(symbols=None, params={})
        assert result is not None

    @pytest.mark.asyncio
    async def test_get_position_not_found(self, adapter, mock_exchange):
        """测试 get_position 找不到持仓时返回 None"""
        mock_exchange.fetch_positions.return_value = [
            {
                'symbol': 'ETH/USDT', 'contracts': 1.0, 'side': 'long',
                'entryPrice': 3000, 'unrealizedPnl': 0, 'notional': 3000,
                'percentage': 0, 'liquidationPrice': 2000,
                'info': {'position': {'leverage': {'value': 5}}},
            }
        ]

        result = await adapter.get_position('BTC/USDT', user_address='0xabc')

        assert result is None

    # --- get_order ---

    @pytest.mark.asyncio
    async def test_get_order_with_user_address(self, adapter, mock_exchange):
        """测试 get_order 传递 user_address 到 CCXT"""
        expected = {'id': '123', 'status': 'closed', 'symbol': 'BTC/USDT'}
        mock_exchange.fetch_order.return_value = expected

        result = await adapter.get_order('123', 'BTC/USDT', user_address='0xabc')

        mock_exchange.fetch_order.assert_called_once_with(
            '123', 'BTC/USDT', params={'user': '0xabc'}
        )
        assert result == expected

    @pytest.mark.asyncio
    async def test_get_order_without_user_address(self, adapter, mock_exchange):
        """测试 get_order 不传 user_address 时保持向后兼容"""
        expected = {'id': '456', 'status': 'open', 'symbol': 'ETH/USDT'}
        mock_exchange.fetch_order.return_value = expected

        result = await adapter.get_order('456', 'ETH/USDT')

        mock_exchange.fetch_order.assert_called_once_with('456', 'ETH/USDT', params={})
        assert result == expected

    # --- get_closed_orders ---

    @pytest.mark.asyncio
    async def test_get_closed_orders_with_user_address(self, adapter, mock_exchange):
        """测试 get_closed_orders 传递 user_address 到 CCXT"""
        mock_exchange.fetch_orders.return_value = [
            {'id': '1', 'status': 'closed'},
            {'id': '2', 'status': 'open'},
            {'id': '3', 'status': 'canceled'},
        ]

        result = await adapter.get_closed_orders(
            'BTC/USDT', since=1000, limit=50, user_address='0xabc'
        )

        mock_exchange.fetch_orders.assert_called_once_with(
            'BTC/USDT', 1000, 50, params={'user': '0xabc'}
        )
        # 只返回 closed 和 canceled 状态的订单
        assert len(result) == 2
        assert result[0]['id'] == '1'
        assert result[1]['id'] == '3'

    @pytest.mark.asyncio
    async def test_get_closed_orders_without_user_address(self, adapter, mock_exchange):
        """测试 get_closed_orders 不传 user_address 时保持向后兼容"""
        mock_exchange.fetch_orders.return_value = [
            {'id': '1', 'status': 'closed'},
        ]

        result = await adapter.get_closed_orders('BTC/USDT')

        mock_exchange.fetch_orders.assert_called_once_with(
            'BTC/USDT', None, None, params={}
        )
        assert len(result) == 1

    # --- get_funding_history ---

    @pytest.mark.asyncio
    async def test_get_funding_history_with_user_address(self, adapter, mock_exchange):
        """测试 get_funding_history 传递 user_address 到 CCXT"""
        expected = [{'symbol': 'BTC/USDT', 'amount': 0.5}]
        mock_exchange.fetch_funding_history.return_value = expected

        result = await adapter.get_funding_history(
            'BTC/USDT', since=1000, limit=50, user_address='0xabc'
        )

        mock_exchange.fetch_funding_history.assert_called_once_with(
            'BTC/USDT', params={'since': 1000, 'limit': 50, 'user': '0xabc'}
        )
        assert result == expected

    @pytest.mark.asyncio
    async def test_get_funding_history_without_user_address(self, adapter, mock_exchange):
        """测试 get_funding_history 不传 user_address 时保持向后兼容"""
        expected = [{'symbol': 'ETH/USDT', 'amount': 0.1}]
        mock_exchange.fetch_funding_history.return_value = expected

        result = await adapter.get_funding_history('ETH/USDT')

        mock_exchange.fetch_funding_history.assert_called_once_with(
            'ETH/USDT', params={}
        )
        assert result == expected

    @pytest.mark.asyncio
    async def test_get_funding_history_with_user_address_and_params(self, adapter, mock_exchange):
        """测试 get_funding_history 同时传递 since/limit 和 user_address"""
        expected = []
        mock_exchange.fetch_funding_history.return_value = expected

        result = await adapter.get_funding_history(
            since=5000, limit=10, user_address='0xdef'
        )

        call_kwargs = mock_exchange.fetch_funding_history.call_args
        params = call_kwargs[1]['params']
        assert params['user'] == '0xdef'
        assert params['since'] == 5000
        assert params['limit'] == 10
