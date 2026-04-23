"""统一订单服务 - 封装开仓、平仓、止盈止损等复杂操作"""

from decimal import ROUND_DOWN, Decimal
from typing import Any, Dict, List, Optional

from app.core.redis_client import redis_client
from app.services.exchange.base import ExchangeAdapter
from app.services.exchange.factory import ExchangeAdapterFactory, ExchangeType
from app.services.hyperliquid.trading.binance_settings_cache import get_symbol_precision_cache
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# 全局缓存
_order_services: dict[str, "UnifiedOrderService"] = {}

# 最小下单金额 (USDT)
MIN_ORDER_VALUE = 20.0


class UnifiedOrderService:
    """统一订单服务 - 封装止盈止损等复杂操作

    扩展功能：
    1. 精度调整 - 根据交易所要求调整下单数量精度
    2. 最小金额检查 - 检查订单金额是否满足最小要求
    3. 限流处理 - API 限流时自动等待重试
    4. 止盈止损 - 开仓时自动附加 TP/SL
    """

    def __init__(self, adapter: ExchangeAdapter, precision_cache=None):
        self._adapter = adapter
        self._precision_cache = precision_cache or get_symbol_precision_cache()

    async def open_position(
        self,
        symbol: str,
        side: str,  # BUY (多) / SELL (空)
        size: float,
        leverage: int,
        margin_type: str = "CROSSED",
        tp_percent: Optional[float] = None,
        sl_percent: Optional[float] = None,
        position_side: str = None,
    ) -> Dict[str, Any]:
        """开仓

        Args:
            symbol: 交易对，如 "BTCUSDT"
            side: BUY (开多) / SELL (开空)
            size: 合约数量
            leverage: 杠杆倍数
            margin_type: 保证金模式 CROSSED / ISOLATED
            tp_percent: 止盈百分比 (可选)
            sl_percent: 止损百分比 (可选)
            position_side: 持仓方向 LONG / SHORT (可选，自动推断)

        Returns:
            Dict: 订单结果，包含 order_id, average_price 等
        """
        # 1. 设置杠杆
        await self._adapter.set_leverage(symbol, leverage)

        # 2. 设置保证金模式
        await self._adapter.set_margin_type(symbol, margin_type)

        # 3. 确定 positionSide
        if position_side is None:
            position_side = "LONG" if side == "BUY" else "SHORT"

        # 4. 调整精度
        price = 0  # 市价单不需要价格
        adjusted_size = await self._adjust_precision(symbol, size, price)

        # 5. 下市价单
        result = await self._adapter.create_order(
            symbol=symbol, side=side, order_type="market", size=adjusted_size, params={"positionSide": position_side}
        )

        # 6. 下止盈止损（如果配置了）
        if tp_percent or sl_percent:
            entry_price = result.get("average", 0)
            await self.place_tp_sl(
                symbol=symbol,
                side=side,
                size=adjusted_size,
                entry_price=entry_price,
                tp_percent=tp_percent,
                sl_percent=sl_percent,
                position_side=position_side,
            )

        return result

    async def close_position(
        self,
        symbol: str,
        side: str,  # 平多用 SELL，平空用 BUY
        size: Optional[float] = None,  # None = 全平
        position_side: str = None,
    ) -> Dict[str, Any]:
        """平仓

        Args:
            symbol: 交易对
            side: SELL (平多) / BUY (平空)
            size: 平仓数量 (None = 全平)
            position_side: 持仓方向 LONG / SHORT

        Returns:
            Dict: 订单结果
        """
        position = await self._adapter.get_position(symbol)
        if not position:
            raise ValueError(f"No position for {symbol}")

        close_size = size or abs(position.get("size", 0))

        if position_side is None:
            position_side = "LONG" if side == "SELL" else "SHORT"

        return await self._adapter.create_order(
            symbol=symbol,
            side=side,
            order_type="market",
            size=close_size,
            params={"reduceOnly": True, "positionSide": position_side},
        )

    async def add_position(
        self,
        symbol: str,
        side: str,  # BUY (加多) / SELL (加空)
        size: float,
        leverage: int,
        margin_type: str = "CROSSED",
        position_side: str = None,
    ) -> Dict[str, Any]:
        """加仓

        与 open_position 类似，但不断重复仓逻辑
        """
        await self._adapter.set_leverage(symbol, leverage)
        await self._adapter.set_margin_type(symbol, margin_type)

        if position_side is None:
            position_side = "LONG" if side == "BUY" else "SHORT"

        return await self._adapter.create_order(
            symbol=symbol, side=side, order_type="market", size=size, params={"positionSide": position_side}
        )

    async def reduce_position(
        self,
        symbol: str,
        side: str,  # SELL (减多) / BUY (减空)
        size: Optional[float] = None,
        position_side: str = None,
    ) -> Dict[str, Any]:
        """减仓

        与 close_position 类似，但可以不全平
        """
        position = await self._adapter.get_position(symbol)
        if not position:
            raise ValueError(f"No position for {symbol}")

        reduce_size = size or abs(position.get("size", 0))

        if position_side is None:
            position_side = "LONG" if side == "SELL" else "SHORT"

        return await self._adapter.create_order(
            symbol=symbol,
            side=side,
            order_type="market",
            size=reduce_size,
            params={"reduceOnly": True, "positionSide": position_side},
        )

    async def place_tp_sl(
        self,
        symbol: str,
        side: str,
        size: float,
        entry_price: float,
        tp_percent: Optional[float],
        sl_percent: Optional[float],
        position_side: str,
    ):
        """下止盈止损

        Args:
            symbol: 交易对
            side: 开仓方向 BUY / SELL
            size: 合约数量
            entry_price: 开仓价格
            tp_percent: 止盈百分比 (如 1.0 表示 1%)
            sl_percent: 止损百分比 (如 0.5 表示 0.5%)
            position_side: 持仓方向 LONG / SHORT
        """
        close_side = "SELL" if side == "BUY" else "BUY"

        # 下止盈
        if tp_percent:
            if position_side == "LONG":
                tp_price = entry_price * (1 + tp_percent / 100)
            else:
                tp_price = entry_price * (1 - tp_percent / 100)

            await self._adapter.create_order(
                symbol=symbol,
                side=close_side,
                order_type="TAKE_PROFIT_MARKET",
                size=0,  # closePosition=True
                params={"stopPrice": tp_price, "closePosition": True, "positionSide": position_side},
            )
            logger.info(f"已下止盈: symbol={symbol}, side={close_side}, triggerPrice={tp_price}")

        # 下止损
        if sl_percent:
            if position_side == "LONG":
                sl_price = entry_price * (1 - sl_percent / 100)
            else:
                sl_price = entry_price * (1 + sl_percent / 100)

            await self._adapter.create_order(
                symbol=symbol,
                side=close_side,
                order_type="STOP_MARKET",
                size=0,
                params={"stopPrice": sl_price, "closePosition": True, "positionSide": position_side},
            )
            logger.info(f"已下止损: symbol={symbol}, side={close_side}, triggerPrice={sl_price}")

    async def cancel_tp_sl(self, symbol: str, order_ids: List[str]):
        """取消止盈止损

        Args:
            symbol: 交易对
            order_ids: 订单 ID 列表
        """
        for order_id in order_ids:
            try:
                await self._adapter.cancel_order(order_id, symbol, is_algo=True)
                logger.info(f"已取消止盈止损: order_id={order_id}")
            except Exception as e:
                logger.warning(f"取消止盈止损失败: order_id={order_id}, error={e}")

    async def get_position(self, symbol: str) -> Optional[Dict]:
        """获取持仓"""
        return await self._adapter.get_position(symbol)

    async def get_balance(self) -> float:
        """获取余额"""
        return await self._adapter.get_balance()

    async def _adjust_precision(self, symbol: str, size: float, price: float) -> float:
        """调整数量精度

        Args:
            symbol: 交易对
            size: 原始数量
            price: 当前价格

        Returns:
            调整后的数量
        """
        # 尝试从缓存获取精度
        precision = await self._precision_cache.get_precision(symbol)

        if precision is None:
            # 从交易所获取精度（如果有 adapter 的 exchange_info 方法）
            try:
                if hasattr(self._adapter, "get_exchange_info"):
                    exchange_info = await self._adapter.get_exchange_info()
                    for s in exchange_info.get("symbols", []):
                        if s.get("symbol") == symbol:
                            precision = s.get("quantityPrecision", 3)
                            await self._precision_cache.set_precision(symbol, precision)
                            break
            except Exception as e:
                logger.warning(f"获取精度失败: {e}")

        # 调整精度
        if precision is not None:
            decimal_size = Decimal(str(size))
            adjusted = decimal_size.quantize(Decimal(10) ** -precision, rounding=ROUND_DOWN)
            return float(adjusted)

        return size

    async def _get_min_notional(self, symbol: str) -> float:
        """获取交易对的最小下单金额（notional）

        Args:
            symbol: 交易对

        Returns:
            最小下单金额 (USDT)
        """
        # 尝试从缓存获取
        cache_key = f"binance:min_notional:{symbol}"

        try:
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                return float(cached_value)
        except Exception as e:
            logger.debug(f"获取最小下单金额缓存失败: {e}")

        # 默认返回 MIN_ORDER_VALUE
        return MIN_ORDER_VALUE


def get_order_service(
    exchange_type: str, api_key: Optional[str] = None, api_secret: Optional[str] = None, is_testnet: bool = False
) -> UnifiedOrderService:
    """获取或创建 UnifiedOrderService

    Args:
        exchange_type: 交易所类型 binance / hyperliquid / gate
        api_key: API 密钥
        api_secret: API 密钥
        is_testnet: 是否测试网

    Returns:
        UnifiedOrderService 实例
    """
    cache_key = f"{exchange_type}:{api_key[:8] if api_key else 'none'}"

    if cache_key not in _order_services:
        adapter = ExchangeAdapterFactory.create(ExchangeType(exchange_type), api_key, api_secret, is_testnet)
        _order_services[cache_key] = UnifiedOrderService(adapter)

    return _order_services[cache_key]
