"""交易所适配器抽象基类

定义统一的交易所接口，使用 CCXT 封装多交易所操作。
"""

from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List


class ExchangeAdapter(ABC):
    """交易所适配器抽象基类"""

    @abstractmethod
    async def create_order(
        self,
        symbol: str,
        side: str,           # BUY / SELL
        order_type: str,      # MARKET / LIMIT / STOP_MARKET / TAKE_PROFIT_MARKET
        size: float,
        price: Optional[float] = None,
        params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """下单

        Args:
            symbol: 交易对，如 "BTCUSDT"
            side: BUY (买入) / SELL (卖出)
            order_type: 订单类型 MARKET / LIMIT / STOP_MARKET / TAKE_PROFIT_MARKET
            size: 合约数量
            price: 价格（限价单必需）
            params: 额外参数，如 positionSide 等

        Returns:
            订单结果字典
        """
        pass

    @abstractmethod
    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """设置杠杆

        Args:
            symbol: 交易对，如 "BTCUSDT"
            leverage: 杠杆倍数

        Returns:
            是否设置成功
        """
        pass

    @abstractmethod
    async def set_margin_type(self, symbol: str, margin_type: str) -> bool:
        """设置保证金模式

        Args:
            symbol: 交易对
            margin_type: CROSSED (全仓) / ISOLATED (逐仓)

        Returns:
            是否设置成功
        """
        pass

    @abstractmethod
    async def get_position(self, symbol: str) -> Optional[Dict]:
        """获取指定币种持仓

        Args:
            symbol: 交易对

        Returns:
            持仓信息字典，无持仓返回 None
        """
        pass

    @abstractmethod
    async def get_balance(self) -> float:
        """获取账户余额

        Returns:
            可用 USDT 余额
        """
        pass

    @abstractmethod
    async def get_positions(self) -> List[Dict]:
        """获取所有持仓

        Returns:
            持仓列表
        """
        pass

    @abstractmethod
    async def cancel_order(
        self,
        order_id: str,
        symbol: str,
        is_algo: bool = False
    ) -> bool:
        """取消订单

        Args:
            order_id: 订单 ID
            symbol: 交易对
            is_algo: 是否为条件单（止盈止损）

        Returns:
            是否取消成功
        """
        pass

    @abstractmethod
    async def get_order(
        self,
        order_id: str,
        symbol: str,
        is_algo: bool = False
    ) -> Optional[Dict]:
        """查询订单状态

        Args:
            order_id: 订单 ID
            symbol: 交易对
            is_algo: 是否为条件单

        Returns:
            订单信息字典
        """
        pass

    @abstractmethod
    async def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        """查询所有挂单

        Args:
            symbol: 交易对（可选，空则返回所有）

        Returns:
            挂单列表
        """
        pass

    @abstractmethod
    async def fetch_my_trades(
        self,
        symbol: str,
        since: Optional[int] = None,
        limit: Optional[int] = None,
        user_address: Optional[str] = None
    ) -> List[Dict]:
        """获取成交记录

        Args:
            symbol: 交易对
            since: 起始时间戳（毫秒）
            limit: 返回数量限制
            user_address: 用户地址

        Returns:
            成交记录列表，包含 closed_pnl 和 direction 字段
        """
        pass

    @abstractmethod
    async def get_current_price(self, symbol: str) -> float:
        """获取当前市场价格

        Args:
            symbol: 交易对

        Returns:
            当前价格
        """
        pass
