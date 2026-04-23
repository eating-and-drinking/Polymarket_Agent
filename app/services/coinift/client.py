"""
Coinift（币印）API 服务

提供异步接口访问币印平台数据：
- 交易员数据
- 报警列表
- 战斗室数据
"""
import httpx
import logging
import re
from typing import Optional
from datetime import datetime, timedelta
from asyncio import Lock, Semaphore

from app.core.config import settings

logger = logging.getLogger(__name__)


class CoiniftService:
    """Coinift API 服务"""

    BASE_URL = "https://coinift.net"
    LOGIN_URL = f"{BASE_URL}/api/auth/sign-in/email"

    # 有效值约束
    VALID_TRADING_TYPES = {"realtime", "intraday", "longterm"}
    VALID_TIMEFRAMES = {"15min", "1h"}
    VALID_ALERT_TYPES = {"long", "short"}

    def __init__(self):
        self._cookies: Optional[dict] = None
        self._cookie_expires: Optional[datetime] = None
        self._login_lock: Lock = Lock()  # 登录锁，防止并发登录
        self._request_semaphore: Semaphore = Semaphore(1)  # 请求队列，限制并发为1

    async def _ensure_cookies(self) -> dict:
        """确保有有效的 cookie，必要时重新登录"""
        # 检查 cookie 是否过期
        if self._cookies and self._cookie_expires:
            if datetime.now() < self._cookie_expires:
                return self._cookies

        # 使用锁防止并发登录
        async with self._login_lock:
            # 双重检查：获取锁后再次验证 cookie
            if self._cookies and self._cookie_expires:
                if datetime.now() < self._cookie_expires:
                    return self._cookies

            # 重新登录
            logger.info("Coinift cookie 已过期或不存在，重新登录...")
            await self._login()

        # 登录后 _cookies 必有值
        if not self._cookies:
            raise Exception("登录失败：未能获取 Cookie")
        return self._cookies

    async def _login(self):
        """登录获取 cookie"""
        payload = {
            "email": settings.COINIFT_EMAIL,
            "password": settings.COINIFT_PASSWORD,
            "callbackURL": "/dashboard",
            "rememberMe": True,
        }

        headers = {
            "Content-Type": "application/json",
            "Origin": self.BASE_URL,
            "Referer": f"{self.BASE_URL}/zh/signin",
        }

        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.post(
                    self.LOGIN_URL,
                    json=payload,
                    headers=headers,
                    timeout=30,
                )
                response.raise_for_status()

                # 解析 cookie
                set_cookie = response.headers.get("set-cookie", "")
                if "__Secure-better-auth.session_token" in set_cookie:
                    # 提取 cookie 值
                    match = re.search(r"(__Secure-better-auth\.session_token=[^;]+)", set_cookie)
                    if match:
                        cookie_str = match.group(1)
                        parts = cookie_str.split("=", 1)
                        if len(parts) == 2:
                            self._cookies = {"__Secure-better-auth.session_token": parts[1]}
                            # cookie 7天过期，缓存6天
                            self._cookie_expires = datetime.now() + timedelta(days=settings.COINIFT_COOKIE_CACHE_DAYS)
                            logger.info("Coinift 登录成功，cookie 已缓存")
                            return

                logger.error(f"Coinift 登录失败，未找到 cookie: {set_cookie}")
                raise Exception("登录失败：未获取到 cookie")

        except Exception as e:
            logger.exception(f"Coinift 登录失败: {e}")
            raise

    def _get_headers(self) -> dict:
        """获取通用请求头"""
        return {
            "Accept": "*/*",
            "Origin": self.BASE_URL,
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
        }

    async def get_banker(
        self,
        coinSymbol: str,
        tradingType: str = "realtime",
    ) -> dict:
        """
        获取交易员数据

        Args:
            coinSymbol: 币种，如 "BTC"
            tradingType: 交易类型，如 "realtime"/"intraday"/"longterm"

        Raises:
            ValueError: 参数验证失败
        """
        # 参数验证
        if not coinSymbol or not coinSymbol.strip():
            raise ValueError("coinSymbol 不能为空")
        if tradingType not in self.VALID_TRADING_TYPES:
            raise ValueError(f"tradingType 无效，支持的值: {', '.join(self.VALID_TRADING_TYPES)}")

        await self._ensure_cookies()

        payload = {"coinSymbol": coinSymbol.strip().upper(), "tradingType": tradingType}

        headers = {
            **self._get_headers(),
            "Content-Type": "text/plain;charset=UTF-8",
            "Referer": f"{self.BASE_URL}/zh/dashboard",
        }

        async with self._request_semaphore:
            try:
                async with httpx.AsyncClient(trust_env=False) as client:
                    response = await client.post(
                        f"{self.BASE_URL}/api/banker/query",
                        json=payload,
                        headers=headers,
                        cookies=self._cookies,
                        timeout=30,
                    )
                    # 打印响应状态和内容用于调试
                    logger.info(f"banker query 响应状态: {response.status_code}")
                    if response.status_code >= 400:
                        logger.error(f"banker query 错误响应: {response.text[:500]}")

                    response.raise_for_status()
                    return response.json()

            except httpx.HTTPStatusError as e:
                logger.error(f"获取交易员数据失败 (HTTP {e.response.status_code}): {e.response.text[:500]}")
                raise
            except Exception as e:
                logger.exception(f"获取交易员数据失败: {e}")
                raise

    async def get_alerts(
        self,
        page: int = 1,
        pageSize: int = 20,
        alertType: Optional[str] = None,
        coinSymbol: Optional[str] = None,
    ) -> dict:
        """
        获取报警列表

        Args:
            page: 页码
            pageSize: 每页数量
            alertType: 报警类型，可选 "long" 或 "short"
            coinSymbol: 币种，如 "BTC"

        Raises:
            ValueError: 参数验证失败
        """
        # 参数验证
        if page < 1:
            raise ValueError("page 必须大于等于 1")
        if pageSize < 1 or pageSize > 100:
            raise ValueError("pageSize 必须在 1-100 之间")
        if alertType is not None and alertType not in self.VALID_ALERT_TYPES:
            raise ValueError(f"alertType 无效，支持的值: {', '.join(self.VALID_ALERT_TYPES)}")

        await self._ensure_cookies()

        headers = {
            **self._get_headers(),
            "Referer": f"{self.BASE_URL}/zh/dashboard/radar",
        }

        # 构建请求参数
        params = {"page": page, "pageSize": pageSize}
        if alertType:
            params["alertType"] = alertType
        if coinSymbol:
            params["coinSymbol"] = coinSymbol.upper()

        async with self._request_semaphore:
            try:
                async with httpx.AsyncClient(trust_env=False) as client:
                    response = await client.get(
                        f"{self.BASE_URL}/api/banker/alerts",
                        params=params,
                        headers=headers,
                        cookies=self._cookies,
                        timeout=30,
                    )
                    response.raise_for_status()
                    return response.json()

            except Exception as e:
                logger.exception(f"获取报警列表失败: {e}")
                raise

    async def get_war_room(
        self,
        coinSymbol: str,
        timeframe: str = "15min",
    ) -> dict:
        """
        获取战斗室数据

        Args:
            coinSymbol: 币种，如 "BTC"
            timeframe: 时间周期，如 "15min", "1h", "4h"

        Raises:
            ValueError: 参数验证失败
        """
        # 参数验证
        if not coinSymbol or not coinSymbol.strip():
            raise ValueError("coinSymbol 不能为空")
        if timeframe not in self.VALID_TIMEFRAMES:
            raise ValueError(f"timeframe 无效，支持的值: {', '.join(self.VALID_TIMEFRAMES)}")

        await self._ensure_cookies()

        payload = {"coinSymbol": coinSymbol.strip().upper(), "timeframe": timeframe}

        headers = {
            **self._get_headers(),
            "Content-Type": "application/json",
            "Referer": f"{self.BASE_URL}/zh/dashboard/war-room",
        }

        async with self._request_semaphore:
            try:
                async with httpx.AsyncClient(trust_env=False) as client:
                    response = await client.post(
                        f"{self.BASE_URL}/api/war-room/query",
                        json=payload,
                        headers=headers,
                        cookies=self._cookies,
                        timeout=30,
                    )
                    response.raise_for_status()
                    return response.json()

            except Exception as e:
                logger.exception(f"获取战斗室数据失败: {e}")
                raise


# ========== 服务工厂函数 ==========
_service: Optional[CoiniftService] = None


def get_coinift_service() -> CoiniftService:
    """获取 Coinift 服务单例"""
    global _service
    if _service is None:
        _service = CoiniftService()
    return _service
