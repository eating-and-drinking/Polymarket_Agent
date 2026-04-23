"""币安期货适配器

使用 CCXT 封装币安期货交易所操作。
"""

import ccxt
from typing import Optional, Dict, Any, List
from .base import ExchangeAdapter


class BinanceAdapter(ExchangeAdapter):
    """币安期货适配器"""

    def __init__(self, api_key: str, api_secret: str, testnet: bool = False):
        """初始化币安适配器

        Args:
            api_key: API 密钥
            api_secret: API 密钥
            testnet: 是否使用测试网
        """
        self._exchange = ccxt.binance({
            'apiKey': api_key,
            'secret': api_secret,
            'options': {'defaultType': 'future'},
            'enableRateLimit': True,
        })
        if testnet:
            self._exchange.set_sandbox_mode(True)

    async def create_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        size: float,
        price: Optional[float] = None,
        params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """下单"""
        return await self._exchange.create_order(
            symbol=symbol,
            type=order_type,
            side=side,
            amount=size,
            price=price,
            params=params or {}
        )

    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """设置杠杆

        CCXT: set_leverage(leverage, symbol)
        """
        await self._exchange.set_leverage(leverage, symbol)
        return True

    async def set_margin_type(self, symbol: str, margin_type: str) -> bool:
        """设置保证金模式

        CCXT: set_margin_mode(marginMode, symbol)
        margin_type: CROSS (全仓) / ISOLATED (逐仓)
        """
        await self._exchange.set_margin_mode(margin_type.upper(), symbol)
        return True

    async def get_position(self, symbol: str) -> Optional[Dict]:
        """获取指定币种持仓"""
        positions = await self.get_positions()
        for pos in positions:
            if pos.get('symbol') == symbol:
                return pos
        return None

    async def get_balance(self) -> float:
        """获取账户余额"""
        account = await self._exchange.fetch_balance({'type': 'future'})
        return float(account.get('USDT', {}).get('free', 0))

    async def get_positions(self) -> List[Dict]:
        """获取所有持仓"""
        positions = await self._exchange.fetch_positions()
        return [p for p in positions if abs(float(p.get('contracts', 0) or 0)) > 0]

    async def cancel_order(
        self,
        order_id: str,
        symbol: str,
        is_algo: bool = False
    ) -> bool:
        """取消订单"""
        await self._exchange.cancel_order(order_id, symbol)
        return True

    async def get_order(
        self,
        order_id: str,
        symbol: str,
        is_algo: bool = False
    ) -> Optional[Dict]:
        """查询订单状态"""
        if is_algo:
            return await self._exchange.fetch_algo_order(order_id, symbol)
        return await self._exchange.fetch_order(order_id, symbol)

    async def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        """查询所有挂单"""
        return await self._exchange.fetch_open_orders(symbol)

    async def fetch_my_trades(
        self,
        symbol: str,
        since: Optional[int] = None,
        limit: Optional[int] = None
    ) -> List[Dict]:
        """获取成交记录"""
        return await self._exchange.fetch_my_trades(symbol, since, limit)

    async def get_current_price(self, symbol: str) -> float:
        """获取当前市场价格"""
        ticker = await self._exchange.fetch_ticker(symbol)
        return float(ticker['last'])
