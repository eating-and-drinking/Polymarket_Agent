"""GateAdapter 单元测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestGateAdapter:
    """GateAdapter 测试"""

    @pytest.fixture
    def mock_exchange(self):
        """创建 mock 的 CCXT gate 交易所"""
        exchange = MagicMock()
        exchange.create_order = AsyncMock()
        exchange.set_leverage = AsyncMock()
        exchange.set_margin_mode = AsyncMock()
        exchange.fetch_balance = AsyncMock()
        exchange.fetch_positions = AsyncMock()
        exchange.cancel_order = AsyncMock()
        exchange.fetch_order = AsyncMock()
        exchange.fetch_open_orders = AsyncMock()
        exchange.fetch_my_trades = AsyncMock()
        exchange.fetch_ticker = AsyncMock()
        exchange.set_sandbox_mode = MagicMock()
        return exchange

    @pytest.fixture
    def adapter(self, mock_exchange):
        """创建 GateAdapter 实例（使用 mock）"""
        from app.services.exchange.gate_adapter import GateAdapter

        with patch('ccxt.gate', return_value=mock_exchange):
            adapter = GateAdapter('test_key', 'test_secret', testnet=True)
            adapter._exchange = mock_exchange
        return adapter

    @pytest.mark.asyncio
    async def test_create_order(self, adapter, mock_exchange):
        """测试下单"""
        mock_exchange.create_order.return_value = {
            'id': '123456',
            'symbol': 'BTC_USDT',
            'type': 'market',
            'side': 'BUY',
            'amount': 0.001
        }

        result = await adapter.create_order(
            symbol='BTC_USDT',
            side='BUY',
            order_type='market',
            size=0.001
        )

        mock_exchange.create_order.assert_called_once()
        assert result['id'] == '123456'

    @pytest.mark.asyncio
    async def test_set_leverage(self, adapter, mock_exchange):
        """测试设置杠杆"""
        result = await adapter.set_leverage('BTC_USDT', 10)

        mock_exchange.set_leverage.assert_called_once_with(10, 'BTC_USDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_set_margin_type(self, adapter, mock_exchange):
        """测试设置保证金模式"""
        result = await adapter.set_margin_type('BTC_USDT', 'CROSSED')

        mock_exchange.set_margin_mode.assert_called_once_with('CROSSED', 'BTC_USDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_get_balance(self, adapter, mock_exchange):
        """测试获取余额"""
        mock_exchange.fetch_balance.return_value = {
            'USDT': {'free': 1000.0}
        }

        result = await adapter.get_balance()

        mock_exchange.fetch_balance.assert_called_once_with({'type': 'swap'})
        assert result == 1000.0

    @pytest.mark.asyncio
    async def test_get_positions(self, adapter, mock_exchange):
        """测试获取所有持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTC_USDT', 'contracts': 1.0},
            {'symbol': 'ETH_USDT', 'contracts': 0.0},
        ]

        result = await adapter.get_positions()

        assert len(result) == 1
        assert result[0]['symbol'] == 'BTC_USDT'

    @pytest.mark.asyncio
    async def test_get_position(self, adapter, mock_exchange):
        """测试获取指定持仓"""
        mock_exchange.fetch_positions.return_value = [
            {'symbol': 'BTC_USDT', 'contracts': 1.0},
            {'symbol': 'ETH_USDT', 'contracts': 2.0},
        ]

        result = await adapter.get_position('ETH_USDT')

        assert result is not None
        assert result['symbol'] == 'ETH_USDT'

    @pytest.mark.asyncio
    async def test_cancel_order(self, adapter, mock_exchange):
        """测试取消订单"""
        result = await adapter.cancel_order('123', 'BTC_USDT')

        mock_exchange.cancel_order.assert_called_once_with('123', 'BTC_USDT')
        assert result is True

    @pytest.mark.asyncio
    async def test_get_order(self, adapter, mock_exchange):
        """测试获取订单"""
        mock_exchange.fetch_order.return_value = {'id': '123', 'status': 'open'}

        result = await adapter.get_order('123', 'BTC_USDT')

        mock_exchange.fetch_order.assert_called_once_with('123', 'BTC_USDT')
        assert result['id'] == '123'

    @pytest.mark.asyncio
    async def test_fetch_my_trades(self, adapter, mock_exchange):
        """测试获取成交记录"""
        mock_exchange.fetch_my_trades.return_value = [
            {'id': '1', 'commission': 0.1},
        ]

        result = await adapter.fetch_my_trades('BTC_USDT', limit=100)

        mock_exchange.fetch_my_trades.assert_called_once_with('BTC_USDT', None, 100)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_get_current_price(self, adapter, mock_exchange):
        """测试获取当前价格"""
        mock_exchange.fetch_ticker.return_value = {'last': 50000.0}

        result = await adapter.get_current_price('BTC_USDT')

        mock_exchange.fetch_ticker.assert_called_once_with('BTC_USDT')
        assert result == 50000.0


class TestGateAdapterFactory:
    """GateAdapter 工厂测试"""

    def test_create_gate(self):
        """测试创建 Gate 适配器"""
        from app.services.exchange.factory import ExchangeAdapterFactory

        adapter = ExchangeAdapterFactory.create_gate('key', 'secret', testnet=True)
        from app.services.exchange.gate_adapter import GateAdapter
        assert isinstance(adapter, GateAdapter)

    def test_create_exchange_type(self):
        """测试通过 ExchangeType 创建"""
        from app.services.exchange.factory import ExchangeAdapterFactory, ExchangeType

        adapter = ExchangeAdapterFactory.create(
            ExchangeType.GATE, 'key', 'secret', False
        )
        from app.services.exchange.gate_adapter import GateAdapter
        assert isinstance(adapter, GateAdapter)
