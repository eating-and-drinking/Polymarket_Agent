"""Gate 交易服务

提供 Gate Futures REST API 客户端，包括：
- 签名认证
- 持仓查询
- 余额查询
- 下单交易
- 杠杆/保证金设置
"""
import hashlib
import hmac
import time
from typing import Dict, List, Optional
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class GateFuturesPosition(BaseModel):
    """Gate 持仓信息"""
    size: float = 0.0
    contract: str = ""  # 如 BTC_USDT
    entry_price: float = 0.0
    mark_price: float = 0.0
    leverage: int = 10
    pnl: float = 0.0
    auto_size: int = 0


class GateAccountBalance(BaseModel):
    """Gate 账户余额"""
    available: float = 0.0  # 可用余额
    locked: float = 0.0     # 冻结余额
    total: float = 0.0      # 总余额


class GateTradingService:
    """Gate 交易服务

    提供 Gate Futures API 的 Python 封装。
    认证方式：HMAC-SHA512 签名
    """

    # API 配置
    BASE_URL = "https://api.gateio.ws/api/v4"
    TESTNET_URL = "https://fx-api-testnet.gateio.ws/api/v4"

    # WebSocket 配置
    WS_URL = "wss://fx-ws.gateio.live/v4/ws"
    WS_TESTNET_URL = "wss://fx-ws-testnet.gateio.live/v4/ws"

    def __init__(self, is_testnet: bool = False):
        self.is_testnet = is_testnet
        self.base_url = self.TESTNET_URL if is_testnet else self.BASE_URL
        self.ws_url = self.WS_TESTNET_URL if is_testnet else self.WS_URL

    def _generate_signature(
        self,
        method: str,
        endpoint: str,
        query_string: str,
        api_secret: str
    ) -> str:
        """生成 HMAC-SHA512 签名

        Args:
            method: HTTP 方法 (GET, POST, etc.)
            endpoint: API 端点路径
            query_string: 查询参数字符串
            api_secret: API Secret

        Returns:
            签名字符串
        """
        t = str(int(time.time()))
        # Gate v4 签名格式: method + endpoint + query_string + t
        message = f"{method}{endpoint}?{query_string}{t}" if query_string else f"{method}{endpoint}{t}"

        sign = hmac.new(
            api_secret.encode('utf-8'),
            message.encode('utf-8'),
            hashlib.sha512
        ).hexdigest()

        return sign

    def _make_request(
        self,
        method: str,
        endpoint: str,
        api_key: str,
        api_secret: str,
        params: Optional[Dict] = None,
        data: Optional[Dict] = None
    ) -> Dict:
        """发起签名请求

        Args:
            method: HTTP 方法
            endpoint: API 端点
            api_key: API Key
            api_secret: API Secret
            params: 查询参数
            data: 请求体数据

        Returns:
            API 响应
        """
        query_string = urlencode(params) if params else ""
        sign = self._generate_signature(method, endpoint, query_string, api_secret)

        headers = {
            "Content-Type": "application/json",
            "KEY": api_key,
            "SIGN": sign,
            "Timestamp": str(int(time.time()))
        }

        url = f"{self.base_url}{endpoint}"
        if query_string:
            url += f"?{query_string}"

        try:
            if method == "GET":
                resp = httpx.get(url, headers=headers, timeout=30.0)
            elif method == "POST":
                resp = httpx.post(url, headers=headers, json=data, timeout=30.0)
            elif method == "DELETE":
                resp = httpx.delete(url, headers=headers, timeout=30.0)
            elif method == "PUT":
                resp = httpx.put(url, headers=headers, json=data, timeout=30.0)
            else:
                raise ValueError(f"不支持的 HTTP 方法: {method}")

            resp.raise_for_status()
            return resp.json()

        except httpx.HTTPStatusError as e:
            logger.error(f"Gate API 错误: {e.response.status_code} - {e.response.text}")
            raise
        except Exception as e:
            logger.exception(f"Gate API 请求失败: {e}")
            raise

    async def _make_async_request(
        self,
        method: str,
        endpoint: str,
        api_key: str,
        api_secret: str,
        params: Optional[Dict] = None,
        data: Optional[Dict] = None
    ) -> Dict:
        """发起异步签名请求

        Args:
            method: HTTP 方法
            endpoint: API 端点
            api_key: API Key
            api_secret: API Secret
            params: 查询参数
            data: 请求体数据

        Returns:
            API 响应
        """
        query_string = urlencode(params) if params else ""
        sign = self._generate_signature(method, endpoint, query_string, api_secret)

        headers = {
            "Content-Type": "application/json",
            "KEY": api_key,
            "SIGN": sign,
            "Timestamp": str(int(time.time()))
        }

        url = f"{self.base_url}{endpoint}"
        if query_string:
            url += f"?{query_string}"

        async with httpx.AsyncClient(timeout=30.0) as client:
            if method == "GET":
                resp = await client.get(url, headers=headers)
            elif method == "POST":
                resp = await client.post(url, headers=headers, json=data)
            elif method == "DELETE":
                resp = await client.delete(url, headers=headers)
            elif method == "PUT":
                resp = await client.put(url, headers=headers, json=data)
            else:
                raise ValueError(f"不支持的 HTTP 方法: {method}")

            resp.raise_for_status()
            return resp.json()

    # ============ 持仓相关 ============

    async def get_all_positions(
        self,
        api_key: str,
        api_secret: str,
        settle: str = "USDT"
    ) -> List[Dict]:
        """获取所有持仓

        Args:
            api_key: API Key
            api_secret: API Secret
            settle: 结算币种 (默认 USDT)

        Returns:
            持仓列表
        """
        endpoint = f"/futures/{settle}/positions"
        return await self._make_async_request("GET", endpoint, api_key, api_secret)

    async def get_position_info(
        self,
        symbol: str,
        api_key: str,
        api_secret: str,
        settle: str = "USDT"
    ) -> Optional[Dict]:
        """获取单个持仓信息

        Args:
            symbol: 合约名称 (如 BTC_USDT)
            api_key: API Key
            api_secret: API Secret
            settle: 结算币种

        Returns:
            持仓信息
        """
        endpoint = f"/futures/{settle}/positions"
        params = {"contract": symbol}
        result = await self._make_async_request("GET", endpoint, api_key, api_secret, params)

        for pos in result:
            if pos.get("contract") == symbol:
                return pos
        return None

    # ============ 余额相关 ============

    async def get_balance(
        self,
        api_key: str,
        api_secret: str,
        settle: str = "USDT"
    ) -> Dict:
        """获取账户余额

        Args:
            api_key: API Key
            api_secret: API Secret
            settle: 结算币种

        Returns:
            余额信息
        """
        endpoint = f"/futures/{settle}/accounts"
        return await self._make_async_request("GET", endpoint, api_key, api_secret)

    # ============ 下单相关 ============

    async def place_order(
        self,
        api_key: str,
        api_secret: str,
        contract: str,
        side: str,  # buy 或 sell
        size: float,
        price: Optional[float] = None,
        tif: str = "gtc",  # gtc, ioc, poc, fok
        reduce_only: bool = False,
        settle: str = "USDT"
    ) -> Dict:
        """下单

        Args:
            api_key: API Key
            api_secret: API Secret
            contract: 合约名称 (如 BTC_USDT)
            side: 方向 (buy/sell)
            size: 数量
            price: 价格 (市价单可不传)
            tif: 订单类型 (gtc, ioc, poc, fok)
            reduce_only: 是否只减仓
            settle: 结算币种

        Returns:
            订单响应
        """
        endpoint = f"/futures/{settle}/orders"

        data = {
            "contract": contract,
            "side": side,
            "size": str(int(size)),
            "time_in_force": tif,
            "reduce_only": reduce_only,
        }

        if price:
            data["price"] = str(price)

        return await self._make_async_request("POST", endpoint, api_key, api_secret, data=data)

    async def close_position(
        self,
        api_key: str,
        api_secret: str,
        contract: str,
        settle: str = "USDT"
    ) -> Dict:
        """平仓

        Args:
            api_key: API Key
            api_secret: API Secret
            contract: 合约名称
            settle: 结算币种

        Returns:
            平仓订单响应
        """
        # 先获取当前持仓
        position = await self.get_position_info(contract, api_key, api_secret, settle)
        if not position:
            raise ValueError(f"没有持仓: {contract}")

        size = float(position.get("size", 0))
        if size == 0:
            raise ValueError(f"持仓为 0，无需平仓: {contract}")

        # 反向下单平仓
        side = "sell" if size > 0 else "buy"
        return await self.place_order(
            api_key=api_key,
            api_secret=api_secret,
            contract=contract,
            side=side,
            size=abs(size),
            settle=settle
        )

    # ============ 杠杆/保证金设置 ============

    async def set_leverage(
        self,
        api_key: str,
        api_secret: str,
        contract: str,
        leverage: int,
        settle: str = "USDT"
    ) -> Dict:
        """设置杠杆

        Args:
            api_key: API Key
            api_secret: API Secret
            contract: 合约名称
            leverage: 杠杆倍数
            settle: 结算币种

        Returns:
            响应
        """
        endpoint = f"/futures/{settle}/positions/{contract}/leverage"

        data = {"leverage": str(leverage)}
        return await self._make_async_request("POST", endpoint, api_key, api_secret, data=data)

    async def set_margin_type(
        self,
        api_key: str,
        api_secret: str,
        contract: str,
        margin_type: str,  # crossed 或 isolated
        settle: str = "USDT"
    ) -> Dict:
        """设置保证金模式

        Args:
            api_key: API Key
            api_secret: API Secret
            contract: 合约名称
            margin_type: 保证金模式 (crossed/isolated)
            settle: 结算币种

        Returns:
            响应
        """
        endpoint = f"/futures/{settle}/positions/{contract}/margin_type"

        data = {"margin_mode": margin_type}
        return await self._make_async_request("POST", endpoint, api_key, api_secret, data=data)

    # ============ 合约信息 ============

    async def get_contracts(self, settle: str = "USDT") -> List[Dict]:
        """获取合约列表

        Args:
            settle: 结算币种

        Returns:
            合约列表
        """
        endpoint = f"/futures/{settle}/contracts"
        return await self._make_async_request("GET", endpoint, "", "")


# 单例模式
_gate_trading_service: Optional[GateTradingService] = None


def get_gate_trading_service(is_testnet: bool = False) -> GateTradingService:
    """获取 GateTradingService 单例"""
    global _gate_trading_service
    if _gate_trading_service is None or _gate_trading_service.is_testnet != is_testnet:
        _gate_trading_service = GateTradingService(is_testnet=is_testnet)
    return _gate_trading_service
