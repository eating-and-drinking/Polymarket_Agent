"""
OKX 市场数据服务

提供 OKX 平台的公开市场数据接口
"""

import asyncio
import logging
import os
import ssl
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiohttp

from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# OKX API 基础 URL
OKX_BASE_URL = "https://www.okx.com"


class OKXMarketService:
    """OKX 市场数据服务"""

    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None
        self._proxy: Optional[str] = None

    def _get_proxy(self) -> Optional[str]:
        """获取代理配置"""
        if self._proxy is not None:
            return self._proxy

        self._proxy = (
            os.environ.get("HTTP_PROXY")
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("http_proxy")
            or os.environ.get("https_proxy")
        )
        if self._proxy:
            logger.info(f"OKX 服务使用代理: {self._proxy}")
        return self._proxy

    async def _get_session(self) -> aiohttp.ClientSession:
        """获取或创建 HTTP 会话"""
        if self._session is None or self._session.closed:
            proxy = self._get_proxy()
            # 创建 SSL 上下文
            ssl_context = ssl.create_default_context()

            timeout = aiohttp.ClientTimeout(total=30, connect=10)
            connector = aiohttp.TCPConnector(
                limit=100, limit_per_host=30, ttl_dns_cache=300, force_close=False, ssl=ssl_context
            )
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
                trust_env=True  # 允许从环境变量读取代理
            )
        return self._session

    async def close(self):
        """关闭 HTTP 会话"""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict] = None,
    ) -> Any:
        """发起 HTTP 请求"""
        url = f"{OKX_BASE_URL}{endpoint}"

        async with await self._get_session() as session:
            async with session.request(method, url, params=params) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(f"OKX API 请求失败: {response.status} - {error_text}")
                    raise Exception(f"OKX API 请求失败: {response.status}")

                data = await response.json()

                # OKX API 错误处理
                if data.get("code") != "0":
                    error_msg = data.get("msg", "Unknown error")
                    logger.error(f"OKX API 错误: {error_msg}")
                    raise Exception(f"OKX API 错误: {error_msg}")

                return data.get("data", [])

    def _convert_inst_id(self, symbol: str, inst_type: str = "futures") -> str:
        """
        将交易对符号转换为 OKX 格式

        Args:
            symbol: 交易对符号，如 BTC-USDT 或 BTCUSDT
            inst_type: 合约类型，futures(永续)/spot(现货)

        Returns:
            OKX 格式的交易对 ID，如 BTC-USDT-SWAP
        """
        # 如果已经是 OKX 格式，直接返回
        if "-" in symbol:
            # 已经是 OKX 格式 (如 BTC-USDT)
            if inst_type == "futures" and not symbol.endswith("-SWAP"):
                # 现货转永续: BTC-USDT -> BTC-USDT-SWAP
                return f"{symbol}-SWAP"
            return symbol

        # 标准格式转换 (如 BTCUSDT -> BTC-USDT-SWAP)
        # 尝试识别 USDT/USDC/USD 后缀
        if symbol.endswith("USDT"):
            base = symbol[:-4]
            suffix = "USDT"
        elif symbol.endswith("USDC"):
            base = symbol[:-4]
            suffix = "USDC"
        elif symbol.endswith("USD"):
            base = symbol[:-3]
            suffix = "USD"
        else:
            base = symbol
            suffix = "USDT"

        if inst_type == "futures":
            # 永续合约
            return f"{base}-{suffix}-SWAP"
        elif inst_type == "spot":
            return f"{base}-{suffix}"
        else:
            return f"{base}-{suffix}-SWAP"

    async def get_24hr_ticker(self, symbol: str) -> Dict:
        """
        获取24小时价格变动

        Args:
            symbol: 交易对符号，如 BTCUSDT

        Returns:
            24小时行情数据
        """
        inst_id = self._convert_inst_id(symbol, "futures")
        params = {"instId": inst_id}

        data = await self._make_request("GET", "/api/v5/market/ticker", params)

        if not data:
            raise Exception(f"未找到 {symbol} 的行情数据")

        ticker = data[0]

        # 计算24小时变化百分比
        last_price = float(ticker.get("last", 0) or 0)
        open_price = float(ticker.get("open24h", 0) or 0)
        if open_price > 0:
            price_change_percent = str(round((last_price - open_price) / open_price * 100, 2))
        else:
            price_change_percent = "0"

        return {
            "symbol": symbol,
            "lastPrice": ticker.get("last", "0"),
            "priceChange": str(round(last_price - open_price, 2)),
            "priceChangePercent": price_change_percent,
            "highPrice": ticker.get("high24h", "0"),
            "lowPrice": ticker.get("low24h", "0"),
            "volume": ticker.get("vol24h", "0"),
            "quoteVolume": ticker.get("volCcy24h", "0"),
            "openPrice": ticker.get("open24h", "0"),
        }

    async def get_all_24hr_tickers(self, inst_type: str = "futures") -> List[Dict]:
        """
        获取所有交易对的24小时行情

        Args:
            inst_type: 合约类型，futures(永续)/spot(现货)

        Returns:
            所有交易对的24小时行情列表
        """
        # OKX 永续合约 instType
        inst_type_map = {
            "futures": "SWAP",
            "spot": "SPOT",
        }

        oKx_inst_type = inst_type_map.get(inst_type, "SWAP")
        params = {"instType": oKx_inst_type}

        data = await self._make_request("GET", "/api/v5/market/tickers", params)

        tickers = []
        for ticker in data:
            symbol = ticker.get("instId", "")

            # 只保留 USDT 合约
            if inst_type == "futures" and not symbol.endswith("-USDT-SWAP"):
                continue
            elif inst_type == "spot" and not symbol.endswith("-USDT"):
                continue

            # 转换回标准格式
            if inst_type == "futures":
                standard_symbol = symbol.replace("-USDT-SWAP", "USDT")
            else:
                standard_symbol = symbol.replace("-USDT", "USDT")

            # 计算24小时变化百分比
            last_price = float(ticker.get("last", 0) or 0)
            open_price = float(ticker.get("open24h", 0) or 0)
            if open_price > 0:
                price_change_percent = str(round((last_price - open_price) / open_price * 100, 2))
            else:
                price_change_percent = "0"

            tickers.append({
                "symbol": standard_symbol,
                "lastPrice": ticker.get("last", "0"),
                "priceChange": str(round(last_price - open_price, 2)),
                "priceChangePercent": price_change_percent,
                "highPrice": ticker.get("high24h", "0"),
                "lowPrice": ticker.get("low24h", "0"),
                "volume": ticker.get("vol24h", "0"),
                "quoteVolume": ticker.get("volCcy24h", "0"),
            })

        return tickers

    async def get_klines(
        self,
        symbol: str,
        interval: str,
        limit: int = 500,
    ) -> List[List]:
        """
        获取K线数据

        Args:
            symbol: 交易对符号，如 BTCUSDT
            interval: K线周期，如 1m, 5m, 15m, 1h, 4h, 1d
            limit: 返回数量

        Returns:
            K线数据列表
        """
        # OKX K线周期映射
        interval_map = {
            "1m": "1m",
            "5m": "5m",
            "15m": "15m",
            "30m": "30m",
            "1h": "1H",
            "4h": "4H",
            "1d": "1D",
            "1w": "1W",
        }

        okx_interval = interval_map.get(interval, "1h")

        inst_id = self._convert_inst_id(symbol, "futures")
        params = {
            "instId": inst_id,
            "bar": okx_interval,
            "limit": limit,
        }

        data = await self._make_request("GET", "/api/v5/market/candles", params)

        # 转换为与 Binance 相同格式
        # Binance 格式: [openTime, open, high, low, close, volume, closeTime, ...]
        # OKX 格式: [timestamp, open, high, low, close, volume, confirm]
        klines = []
        for item in data:
            timestamp = int(item[0])
            # OKX 时间戳是毫秒，需要转换为秒
            open_time = timestamp // 1000

            klines.append([
                open_time,           # openTime
                item[1],             # open
                item[2],             # high
                item[3],             # low
                item[4],             # close
                item[5],             # volume
                open_time * 1000,    # closeTime (毫秒)
                item[5],             # quoteVolume (使用 volume)
                1                    # count
            ])

        return klines

    async def get_market_depth(
        self,
        symbol: str,
        depth: int = 20,
    ) -> Dict:
        """
        获取市场深度

        Args:
            symbol: 交易对符号
            depth: 深度级别

        Returns:
            深度数据
        """
        inst_id = self._convert_inst_id(symbol, "futures")
        params = {
            "instId": inst_id,
            "sz": str(depth),
        }

        data = await self._make_request("GET", "/api/v5/market/books", params)

        if not data:
            raise Exception(f"未找到 {symbol} 的深度数据")

        books = data[0]

        return {
            "symbol": symbol,
            "bids": [[b[0], b[1]] for b in books.get("bids", [])],  # [price, qty]
            "asks": [[a[0], a[1]] for a in books.get("asks", [])],  # [price, qty]
            "timestamp": books.get("ts", ""),
        }


# 全局服务实例
_okx_market_service: Optional[OKXMarketService] = None


async def get_okx_market_service() -> OKXMarketService:
    """获取 OKX 市场服务实例"""
    global _okx_market_service
    if _okx_market_service is None:
        _okx_market_service = OKXMarketService()
    return _okx_market_service
