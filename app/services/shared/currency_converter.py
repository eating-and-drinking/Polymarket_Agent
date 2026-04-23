"""
汇率转换服务

提供 USDT 到 BTC、CNY 的汇率转换功能

数据源:
- BTC: 币安 BTCUSDT 实时价格
- CNY: 币安 USDCUSDT (≈1) × exchangerate-api USD/CNY
"""
import httpx
import logging
import os
from typing import Optional

from app.core.redis_client import redis_client

# 清除 SOCKS 代理，避免 httpx 需要额外依赖
# 保留 HTTP/HTTPS 代理设置（如果有的话）
for key in ["all_proxy", "ALL_PROXY"]:
    if os.environ.get(key, "").startswith("socks"):
        del os.environ[key]

logger = logging.getLogger(__name__)

# 汇率缓存时间（秒）
CACHE_TTL = 300  # 5分钟


class CurrencyConverter:
    """汇率转换服务"""

    def __init__(self):
        self._btc_rate: Optional[float] = None
        self._cny_rate: Optional[float] = None
        self._cache_time: Optional[float] = None

    async def get_btc_rate(self, force_refresh: bool = False) -> float:
        """
        获取 USDT -> BTC 汇率

        Args:
            force_refresh: 是否强制刷新缓存

        Returns:
            float: 1 USDT = X BTC
        """
        cache_key = "currency:usdt_to_btc"

        # 检查内存缓存
        if not force_refresh and self._btc_rate is not None:
            return self._btc_rate

        # 尝试从 Redis 获取
        try:
            if redis_client and redis_client.redis_client:
                cached = await redis_client.get(cache_key)
                if cached:
                    self._btc_rate = float(cached)
                    return self._btc_rate
        except Exception as e:
            logger.debug(f"从 Redis 获取 BTC 汇率失败: {e}")

        # 从币安获取
        proxy = os.environ.get("HTTP_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("http_proxy") or os.environ.get("https_proxy")
        try:
            async with httpx.AsyncClient(trust_env=True) as client:
                response = await client.get(
                    "https://api.binance.com/api/v3/ticker/price",
                    params={"symbol": "BTCUSDT"},
                    timeout=10
                )
                response.raise_for_status()
                data = response.json()
                btc_price = float(data["price"])  # 1 BTC = X USDT
                self._btc_rate = 1.0 / btc_price  # 1 USDT = X BTC

                # 缓存到 Redis
                try:
                    if redis_client and redis_client.redis_client:
                        await redis_client.setex(cache_key, CACHE_TTL, str(self._btc_rate))
                except Exception as e:
                    logger.debug(f"缓存 BTC 汇率失败: {e}")

                logger.info(f"获取 USDT->BTC 汇率: {self._btc_rate}")
                return self._btc_rate

        except Exception as e:
            logger.exception(f"获取 BTC 汇率失败: {e}")
            # 返回缓存值或默认值
            return self._btc_rate or 0.00001

    async def get_cny_rate(self, force_refresh: bool = False) -> float:
        """
        获取 USDT -> CNY 汇率

        通过 USDCUSDT (≈1) × USD/CNY 计算

        Args:
            force_refresh: 是否强制刷新缓存

        Returns:
            float: 1 USDT = X CNY
        """
        cache_key = "currency:usdt_to_cny"

        # 检查内存缓存
        if not force_refresh and self._cny_rate is not None:
            return self._cny_rate

        # 尝试从 Redis 获取
        try:
            if redis_client and redis_client.redis_client:
                cached = await redis_client.get(cache_key)
                if cached:
                    self._cny_rate = float(cached)
                    return self._cny_rate
        except Exception as e:
            logger.debug(f"从 Redis 获取 CNY 汇率失败: {e}")

        try:
            # 步骤1: 获取 USDCUSDT (应该 ≈ 1)
            async with httpx.AsyncClient(trust_env=True) as client:
                response = await client.get(
                    "https://api.binance.com/api/v3/ticker/price",
                    params={"symbol": "USDCUSDT"},
                    timeout=10
                )
                response.raise_for_status()
                usdc_usdt = float(response.json()["price"])

                # 步骤2: 获取 USD/CNY
                response = await client.get(
                    "https://api.exchangerate-api.com/v4/latest/USD",
                    timeout=10
                )
                response.raise_for_status()
                data = response.json()
                usd_cny = float(data["rates"]["CNY"])

                # 计算 USDT/CNY
                self._cny_rate = usdc_usdt * usd_cny

                # 缓存到 Redis
                try:
                    if redis_client and redis_client.redis_client:
                        await redis_client.setex(cache_key, CACHE_TTL, str(self._cny_rate))
                except Exception as e:
                    logger.debug(f"缓存 CNY 汇率失败: {e}")

                logger.info(f"获取 USDT->CNY 汇率: {self._cny_rate} (USDCUSDT={usdc_usdt}, USDCNY={usd_cny})")
                return self._cny_rate

        except Exception as e:
            logger.exception(f"获取 CNY 汇率失败: {e}")
            return self._cny_rate or 7.0  # 默认汇率

    async def convert(self, amount: float, target_currency: str) -> float:
        """
        转换金额到目标货币

        Args:
            amount: USDT 金额
            target_currency: 目标货币 (CNY/BTC/USDT)

        Returns:
            float: 转换后的金额
        """
        if amount is None:
            return None

        if target_currency.upper() == "USDT":
            return amount

        if target_currency.upper() == "CNY":
            rate = await self.get_cny_rate()
            return round(amount * rate, 2)

        if target_currency.upper() == "BTC":
            rate = await self.get_btc_rate()
            # BTC 精度较高，保留更多小数位
            return round(amount * rate, 8)

        logger.warning(f"不支持的货币类型: {target_currency}, 返回原值")
        return amount


# ========== 服务工厂函数 ==========
_converter: Optional[CurrencyConverter] = None


def get_currency_converter() -> CurrencyConverter:
    """获取汇率转换服务单例"""
    global _converter
    if _converter is None:
        _converter = CurrencyConverter()
    return _converter
