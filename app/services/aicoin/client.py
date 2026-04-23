"""
Aicoin（比特灯）API 服务

提供异步接口访问 aicoin.com 平台数据：
- 主力总持 (whale stats)
- 交易所资金流向 (exchange btc balances)
- 鲸鱼动态 (whale events)
- 最赚钱仓位榜 (smart money positions)
"""
import httpx
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class AicoinService:
    """Aicoin API 服务"""

    BASE_URL = "https://www.aicoin.com"

    # 有效排序字段
    VALID_SORT_FIELDS = {"positionValue", "floatingPnl", "returnOnEquity", "leverageValue"}
    VALID_ORDERS = {"asc", "desc"}

    def __init__(self):
        pass

    def _get_headers(self, lan: str = "cn") -> dict:
        """获取通用请求头"""
        return {
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": self.BASE_URL,
            "Referer": f"https://www.aicoin.com/{'zh' if lan == 'cn' else 'en'}",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }

    async def get_whale_stats(self, lan: str = "cn") -> dict:
        """
        获取主力总持 (Whale Stats)

        Args:
            lan: 语言，默认 "cn"

        Returns:
            dict: 主力总持数据
        """
        url = f"{self.BASE_URL}/napi/data"
        params = {"module": "upgrade.hyperliquid.whale.stats"}
        payload = {"lan": lan}
        headers = self._get_headers(lan)
        headers["Content-Type"] = "application/json"

        try:
            async with httpx.AsyncClient(trust_env=False, http2=False) as client:
                response = await client.post(url, params=params, json=payload, headers=headers, timeout=30)
                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.exception(f"获取主力总持失败: {e}")
            raise

    async def get_exchange_btc_balances(self, lan: str = "cn") -> dict:
        """
        获取交易所资金流向 (Exchange BTC Balances)

        Args:
            lan: 语言，默认 "cn"

        Returns:
            dict: 交易所资金流向数据
        """
        url = f"{self.BASE_URL}/napi/data"
        params = {"module": "upgrade.hyperliquid.exchange.btc.balances"}
        payload = {"lan": lan}
        headers = self._get_headers(lan)
        headers["Content-Type"] = "application/json"

        try:
            async with httpx.AsyncClient(trust_env=False, http2=False) as client:
                response = await client.post(url, params=params, json=payload, headers=headers, timeout=30)
                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.exception(f"获取交易所资金流向失败: {e}")
            raise

    async def get_whale_events(self, lan: str = "cn") -> dict:
        """
        获取鲸鱼动态 (Whale Events)

        Args:
            lan: 语言，默认 "cn"

        Returns:
            dict: 鲸鱼动态数据
        """
        url = f"{self.BASE_URL}/napi/data"
        params = {"module": "upgrade.hyperliquid.whale.events"}
        payload = {"lan": lan}
        headers = self._get_headers(lan)
        headers["Content-Type"] = "application/json"

        try:
            async with httpx.AsyncClient(trust_env=False, http2=False) as client:
                response = await client.post(url, params=params, json=payload, headers=headers, timeout=30)
                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.exception(f"获取鲸鱼动态失败: {e}")
            raise

    async def get_smart_money_positions(
        self,
        lan: str = "cn",
        page: int = 1,
        page_size: int = 20,
        sort: str = "positionValue",
        order: str = "desc",
    ) -> dict:
        """
        获取最赚钱仓位榜 (Smart Money Positions)

        Args:
            lan: 语言，默认 "cn"
            page: 页码，默认 1
            page_size: 每页数量，默认 20
            sort: 排序字段，可选 positionValue/floatingPnl/returnOnEquity/leverageValue
            order: 排序方向，可选 asc/desc

        Returns:
            dict: 最赚钱仓位榜数据
        """
        # 参数验证
        if page < 1:
            raise ValueError("page 必须大于等于 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size 必须在 1-100 之间")
        if sort not in self.VALID_SORT_FIELDS:
            raise ValueError(f"sort 无效，支持的值: {', '.join(self.VALID_SORT_FIELDS)}")
        if order not in self.VALID_ORDERS:
            raise ValueError(f"order 无效，支持的值: {', '.join(self.VALID_ORDERS)}")

        url = f"{self.BASE_URL}/napi/data"
        params = {"module": "upgrade.hyperliquid.smart-money.positions"}
        payload = {
            "lan": lan,
            "page": page,
            "pageSize": page_size,
            "sort": sort,
            "order": order,
        }
        headers = self._get_headers(lan)
        headers["Content-Type"] = "application/json"

        try:
            async with httpx.AsyncClient(trust_env=False, http2=False) as client:
                response = await client.post(url, params=params, json=payload, headers=headers, timeout=30)
                response.raise_for_status()
                return response.json()

        except Exception as e:
            logger.exception(f"获取最赚钱仓位榜失败: {e}")
            raise


# ========== 服务工厂函数 ==========
_service: Optional[AicoinService] = None


def get_aicoin_service() -> AicoinService:
    """获取 Aicoin 服务单例"""
    global _service
    if _service is None:
        _service = AicoinService()
    return _service
