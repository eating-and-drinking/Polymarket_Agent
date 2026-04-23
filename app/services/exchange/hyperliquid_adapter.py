"""Hyperliquid 适配器

使用 CCXT 封装 Hyperliquid 交易所操作。
"""

import ccxt.async_support as ccxt
import inspect
from typing import Optional, Dict, Any, List
from .base import ExchangeAdapter


class HyperliquidAdapter(ExchangeAdapter):
    """Hyperliquid 适配器 - 使用 CCXT 异步版本"""

    def __init__(self, api_key: str = None, api_secret: str = None):
        """初始化 Hyperliquid 适配器

        Args:
            api_key: API 密钥（可选）
            api_secret: API 密钥（可选）
        """
        self._exchange = ccxt.hyperliquid({
            'apiKey': api_key,
            'secret': api_secret,
            'enableRateLimit': True,
        })

    async def close(self):
        """关闭 ccxt 连接，释放 aiohttp 资源。"""
        await self._exchange.close()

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

        Hyperliquid 不支持 isolated margin，始终返回 True
        """
        return True

    async def get_position(self, symbol: str, user_address: str = None) -> Optional[Dict]:
        """获取指定币种持仓

        Args:
            symbol: 交易对（支持 "BTC" 或 "BTC/USDC:USDC" 格式）
            user_address: 用户地址（可选，用于指定用户）
        """
        positions = await self.get_positions(user_address=user_address)
        symbol_upper = symbol.upper()
        for pos in positions:
            pos_symbol = pos.get('symbol', '')
            # 精确匹配 或 币种前缀匹配（"BTC" 匹配 "BTC/USDC:USDC"）
            if pos_symbol == symbol_upper or pos_symbol.split('/')[0] == symbol_upper:
                return pos
        return None

    async def get_balance(self, user_address: str = None) -> float:
        """获取账户 USDC 可用余额

        Args:
            user_address: 用户地址（可选，用于指定用户）
        """
        params = {'user': user_address} if user_address else {}
        account = await self._exchange.fetch_balance(params=params)
        return float(account.get('USDC', {}).get('free', 0))

    async def get_account_summary(self, user_address: str = None) -> Dict[str, Any]:
        """获取账户摘要

        Args:
            user_address: 用户地址（可选，用于指定用户）

        Returns:
            账户摘要字典:
            {
                "total_value": float,    # 总资产
                "available_margin": float,  # 可用保证金
                "margin_used": float,    # 已用保证金
                "perpetual_value": float  # 永续合约账户总价值
            }
        """
        params = {'user': user_address} if user_address else {}
        account = await self._exchange.fetch_balance(params=params)
        usdc = account.get('USDC', {})
        total = float(usdc.get('total', 0))
        free = float(usdc.get('free', 0))
        used = float(usdc.get('used', 0))
        return {
            "total_value": total,
            "available_margin": free,
            "margin_used": used,
            "perpetual_value": total,
        }

    async def get_positions(self, user_address: str = None) -> List[Dict]:
        """获取所有持仓

        Args:
            user_address: 用户地址（可选，用于指定用户）

        Returns:
            持仓列表，每个持仓包含:
            {
                "symbol": str,
                "side": "long" | "short",
                "size": float,
                "entry_price": float,
                "leverage": float,
                "unrealized_pnl": float,
                "position_value": float,
                "return_on_equity": float,
                "liquidation_price": float
            }
        """
        params = {'user': user_address} if user_address else {}
        raw_positions = await self._exchange.fetch_positions(symbols=None, params=params)

        positions = []
        for p in raw_positions:
            # 过滤空持仓
            if abs(float(p.get('contracts', 0) or 0)) <= 0:
                continue

            info = p.get('info', {}).get('position', {})
            leverage_info = info.get('leverage', {})

            positions.append({
                "symbol": p.get('symbol', ''),
                "side": p.get('side', ''),
                "size": float(p.get('contracts', 0) or 0),
                "entry_price": float(p.get('entryPrice', 0) or 0),
                "leverage": float(leverage_info.get('value', 1) if isinstance(leverage_info, dict) else leverage_info) or 1,
                "unrealized_pnl": float(p.get('unrealizedPnl', 0) or 0),
                "position_value": float(p.get('notional', 0) or 0),
                "return_on_equity": float(p.get('percentage', 0) or 0),
                "liquidation_price": float(p.get('liquidationPrice', 0) or 0),
            })

        return positions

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
        is_algo: bool = False,
        user_address: str = None
    ) -> Optional[Dict]:
        """查询订单状态

        Args:
            order_id: 订单 ID
            symbol: 交易对
            is_algo: 是否算法订单
            user_address: 用户地址（可选，用于指定用户）
        """
        params = {'user': user_address} if user_address else {}
        return await self._exchange.fetch_order(order_id, symbol, params=params)

    async def get_open_orders(self, symbol: Optional[str] = None, user_address: str = None) -> List[Dict]:
        """查询所有挂单

        Args:
            symbol: 交易对（可选）
            user_address: 用户地址（可选，用于指定用户）
        """
        params = {'user': user_address} if user_address else {}
        market_symbol = await self._normalize_market_symbol(symbol)
        return await self._exchange.fetch_open_orders(market_symbol, params=params)

    async def fetch_my_trades(
        self,
        symbol: str,
        since: Optional[int] = None,
        limit: Optional[int] = None,
        user_address: Optional[str] = None
    ) -> List[Dict]:
        """获取成交记录

        返回的每条交易包含 closed_pnl 和 direction 字段。
        """
        params = {}
        if since:
            params['since'] = since
        if limit:
            params['limit'] = limit
        if user_address:
            params['user'] = user_address

        market_symbol = await self._normalize_market_symbol(symbol)
        trades = await self._exchange.fetch_my_trades(market_symbol, since=since, limit=limit, params=params)

        # 提取 CCXT 解析后丢失的 closedPnl 和 direction
        for t in trades:
            t['closed_pnl'] = float(t['info'].get('closedPnl', 0) or 0)
            t['direction'] = t['info'].get('dir', '')

        return trades

    async def get_current_price(self, symbol: str) -> float:
        """获取当前市场价格"""
        ticker = await self._exchange.fetch_ticker(symbol)
        return float(ticker['last'])

    async def transfer(
        self,
        amount: float,
        direction: str,
        user_address: str = None
    ) -> Dict[str, Any]:
        """USDC 划转（现货 ↔ 永续合约）

        Args:
            amount: 划转数量
            direction: "to_perpetual" (现货→永续) / "to_spot" (永续→现货)
            user_address: 用户地址（可选）

        Returns:
            {"success": True, "tx_hash": "0x...", "amount": 100.0}

        CCXT: transfer('USDC', amount, 'spot', 'swap') 或反向
        """
        from_account = 'spot' if direction == 'to_perpetual' else 'swap'
        to_account = 'swap' if direction == 'to_perpetual' else 'spot'
        params = {'user': user_address} if user_address else {}
        result = await self._exchange.transfer('USDC', amount, from_account, to_account, params)
        return {"success": True, "tx_hash": result.get('id'), "amount": amount}

    async def _normalize_market_symbol(self, symbol: Optional[str]) -> Optional[str]:
        """把简写 coin/交易对转换成 CCXT Hyperliquid 能识别的 market symbol。"""
        if not symbol:
            return symbol

        normalized = symbol.strip()
        if not normalized:
            return None
        if "/" in normalized and ":" in normalized:
            return normalized

        markets_result = self._exchange.load_markets()
        markets = await markets_result if inspect.isawaitable(markets_result) else markets_result
        symbol_upper = normalized.upper()
        direct_candidates = [
            normalized,
            symbol_upper,
            f"{symbol_upper}/USDC:USDC",
        ]

        for candidate in direct_candidates:
            if candidate in markets:
                return candidate

        base_coin = symbol_upper[:-4] if symbol_upper.endswith("USDT") else symbol_upper
        for market_symbol, market in markets.items():
            if str(market.get("base", "")).upper() == base_coin:
                return market_symbol

        return normalized

    async def create_order_with_tp_sl(
        self,
        symbol: str,
        side: str,
        order_type: str,
        size: float,
        price: Optional[float] = None,
        tp_price: Optional[float] = None,
        sl_price: Optional[float] = None,
        params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """支持止盈止损的下单

        Args:
            symbol: 交易对，如 "BTC"
            side: "BUY" / "SELL"
            order_type: "market" / "limit"
            size: 合约数量
            price: 价格（limit 需要）
            tp_price: 止盈价格（可选）
            sl_price: 止损价格（可选）
            params: 额外参数

        Returns:
            订单结果字典（包含 tp_order_id, sl_order_id 如果有设置）

        CCXT: createOrderWithTakeProfitAndStopLoss
        """
        order_params = params or {}
        if tp_price:
            order_params['takeProfitPrice'] = tp_price
        if sl_price:
            order_params['stopLossPrice'] = sl_price

        return await self._exchange.create_order(
            symbol=symbol,
            type=order_type,
            side=side,
            amount=size,
            price=price,
            params=order_params
        )

    async def get_closed_orders(
        self,
        symbol: Optional[str] = None,
        since: Optional[int] = None,
        limit: Optional[int] = None,
        user_address: str = None
    ) -> List[Dict]:
        """获取已关闭的订单（成交/取消）

        Args:
            symbol: 交易对（可选）
            since: 起始时间戳毫秒（可选）
            limit: 返回数量限制（可选）
            user_address: 用户地址（可选，用于指定用户）

        Returns:
            已关闭的订单列表
        """
        params = {'user': user_address} if user_address else {}
        all_orders = await self._exchange.fetch_orders(symbol, since, limit, params=params)
        return [o for o in all_orders if o.get('status') in ('closed', 'canceled')]

    async def get_funding_history(
        self,
        symbol: Optional[str] = None,
        since: Optional[int] = None,
        limit: Optional[int] = None,
        user_address: str = None
    ) -> List[Dict]:
        """获取资金费率历史

        Args:
            symbol: 交易对（可选）
            since: 起始时间戳毫秒（可选）
            limit: 返回数量限制（可选）
            user_address: 用户地址（可选，用于指定用户）

        Returns:
            资金费率历史列表
        """
        params = {}
        if since:
            params['since'] = since
        if limit:
            params['limit'] = limit
        if user_address:
            params['user'] = user_address
        return await self._exchange.fetch_funding_history(symbol, params=params)

    async def get_funding_rate(self, symbol: str) -> float:
        """获取当前资金费率

        Args:
            symbol: 交易对

        Returns:
            当前资金费率
        """
        ticker = await self._exchange.fetch_ticker(symbol)
        return float(ticker.get('fundingRate', 0) or 0)

    async def get_spot_balance(self, user_address: str = None) -> Dict[str, Any]:
        """获取现货账户余额

        Args:
            user_address: 用户地址（可选，用于指定用户）

        Returns:
            现货余额字典 {'USDC': {'total': float, 'free': float, 'used': float}}
        """
        params = {'type': 'spot'}
        if user_address:
            params['user'] = user_address
        balance = await self._exchange.fetch_balance(params=params)
        usdc = balance.get('USDC', {})
        return {
            'total': float(usdc.get('total', 0)),
            'free': float(usdc.get('free', 0)),
            'used': float(usdc.get('used', 0)),
        }
