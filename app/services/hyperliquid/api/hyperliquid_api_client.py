"""Hyperliquid API 客户端"""
import aiohttp
import asyncio
from typing import Dict, List, Optional, Any
from datetime import datetime
import time
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger
from app.services.hyperliquid.api.hl_rate_limiter import HLRateLimiter, Priority

logger = setup_logger(__name__)

# 全局限流器实例
_rate_limiter = HLRateLimiter()


class HyperliquidAPIClient:
    """Hyperliquid API 客户端"""

    MAINNET_URL = "https://api.hyperliquid.xyz"
    UI_API_URL = "https://api-ui.hyperliquid.xyz"
    TESTNET_URL = "https://api.hyperliquid-testnet.xyz"
    META_AND_ASSET_CTXS_LOCAL_CACHE_TTL_SECONDS = 60 * 60
    META_AND_ASSET_CTXS_REDIS_CACHE_TTL_SECONDS = 24 * 60 * 60
    META_AND_ASSET_CTXS_CACHE_KEY_PREFIX = "hyperliquid:meta_and_asset_ctxs"

    def __init__(self, use_testnet: bool = False):
        """初始化 Hyperliquid API 客户端"""
        self.base_url = self.TESTNET_URL if use_testnet else self.MAINNET_URL
        self.session: Optional[aiohttp.ClientSession] = None
        self._meta_and_asset_ctxs_cache: Optional[Dict[str, Any] | List[Any]] = None
        self._meta_and_asset_ctxs_cached_at: float = 0.0
        self._meta_and_asset_ctxs_lock = asyncio.Lock()
        self._meta_and_asset_ctxs_refresh_task: Optional[asyncio.Task] = None
        logger.info(f"初始化 Hyperliquid API 客户端: {self.base_url}")

    async def _ensure_session(self):
        """确保 session 已创建"""
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()

    async def close(self):
        """关闭 session"""
        if self.session and not self.session.closed:
            await self.session.close()
            logger.info("Hyperliquid API 客户端已关闭")

    async def _post(self, body: Dict[str, Any]) -> Any:
        """通用 POST 请求到 /info 端点"""
        await self._ensure_session()

        # 从 body 中提取请求类型
        request_type = body.get("type", "unknown")

        # 获取限流配额（低优先级，等待最多0.5秒）
        acquired = await _rate_limiter.acquire(request_type, priority=Priority.LOW, timeout=0.5)
        if not acquired:
            logger.warning(f"限流器拒绝请求: {request_type}，跳过请求")
            return None  # 限流时返回 None

        try:
            logger.debug(f"Hyperliquid API 请求: {body}")
            async with self.session.post(
                f"{self.base_url}/info",
                json=body,
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=30)
            ) as response:
                if response.status == 429:
                    logger.warning(f"Hyperliquid API 限流: {body.get('type')}")
                    return None  # 限流返回 None
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(f"Hyperliquid API 请求失败: status={response.status}, body={body}, error={error_text}")
                    raise Exception(f"Hyperliquid API Error: {response.status} - {error_text}")

                return await response.json()
        except asyncio.TimeoutError:
            logger.error("Hyperliquid API 请求超时")
            raise Exception("API 请求超时")
        except Exception as e:
            logger.exception(f"Hyperliquid API 请求失败: {e}")
            raise

    async def post_exchange_action(
        self,
        action: Dict[str, Any],
        nonce: int,
        signature: Dict[str, Any],
        vault_address: Optional[str] = None,
        expires_after: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        提交 Hyperliquid /exchange 动作。
        当前只用于资金钱包激活链路里的 setReferrer / approveAgent / approveBuilderFee。
        真实交易下单流程暂时不走这里
        """
        await self._ensure_session()

        payload = {
            "action": action,
            "nonce": nonce,
            "signature": signature,
            "vaultAddress": vault_address,
            "expiresAfter": expires_after
        }

        try:
            logger.debug(f"Hyperliquid Exchange 请求: {payload}")
            async with self.session.post(
                f"{self.base_url}/exchange",
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=30)
            ) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(
                        f"Hyperliquid Exchange 请求失败: status={response.status}, action={action.get('type')}, error={error_text}"
                    )
                    raise Exception(f"Hyperliquid Exchange Error: {response.status} - {error_text}")
                response_data = await response.json()
                if isinstance(response_data, dict) and str(response_data.get("status", "")).lower() == "err":
                    error_text = str(response_data.get("response") or response_data)
                    if self._is_idempotent_exchange_business_error(action_type=str(action.get("type") or ""), error_text=error_text):
                        logger.info(
                            f"Hyperliquid Exchange 业务幂等返回: action={action.get('type')}, error={error_text}"
                        )
                    else:
                        logger.error(
                            f"Hyperliquid Exchange 业务失败: action={action.get('type')}, error={error_text}"
                        )
                    raise Exception(f"Hyperliquid Exchange Business Error: {error_text}")
                return response_data
        except asyncio.TimeoutError:
            logger.error(f"Hyperliquid Exchange 请求超时: {action.get('type')}")
            raise Exception("Exchange 请求超时")
        except Exception as e:
            if self._is_idempotent_exchange_business_error(
                action_type=str(action.get("type") or ""),
                error_text=str(e),
            ):
                logger.info(f"Hyperliquid Exchange 请求幂等返回: {e}")
            else:
                logger.exception(f"Hyperliquid Exchange 请求失败: {e}")
            raise

    @staticmethod
    def _is_idempotent_exchange_business_error(action_type: str, error_text: str) -> bool:
        normalized_action_type = (action_type or "").strip()
        normalized_error_text = (error_text or "").strip()
        return normalized_action_type == "setReferrer" and "Referrer already set" in normalized_error_text

    async def get_clearinghouse_state(self, user: str) -> Dict[str, Any]:
        """
        获取用户账户状态（clearinghouseState）
        返回账户价值、持仓、保证金等信息
        """
        logger.debug(f"获取账户状态: {user[:8]}...")
        return await self._post({
            "type": "clearinghouseState",
            "user": user
        })

    async def get_user_fills(self, user: str, aggregate_by_time: bool = False, limit: int = 10) -> List[Dict[str, Any]]:
        """
        获取用户成交记录（userFills）
        最多返回2000条最近成交，默认只获取最近10条
        """
        logger.debug(f"获取成交记录: {user[:8]}..., limit={limit}")
        return await self._post({
            "type": "userFills",
            "user": user,
            "aggregateByTime": aggregate_by_time,
            "limit": limit
        })

    async def get_open_orders(self, user: str) -> List[Dict[str, Any]]:
        """
        获取用户未平仓订单（openOrders）
        """
        logger.debug(f"获取未平仓订单: {user[:8]}...")
        return await self._post({
            "type": "openOrders",
            "user": user
        })

    async def get_frontend_open_orders(self, user: str) -> List[Dict[str, Any]]:
        """
        获取用户未平仓订单（带前端额外信息）
        """
        logger.debug(f"获取前端订单信息: {user[:8]}...")
        return await self._post({
            "type": "frontendOpenOrders",
            "user": user
        })

    async def get_user_portfolio(self, user: str) -> List[Any]:
        """
        获取用户投资组合数据（portfolio）
        包含账户价值历史、盈亏历史等
        """
        logger.debug(f"获取投资组合: {user[:8]}...")
        return await self._post({
            "type": "portfolio",
            "user": user
        })

    async def get_meta_and_asset_ctxs(
        self,
        force_refresh: bool = False,
    ) -> Dict[str, Any] | List[Any]:
        """
        获取市场元数据（metaAndAssetCtxs）
        返回所有币种信息
       """
        if not force_refresh and self._is_meta_and_asset_ctxs_cache_valid():
            logger.debug("命中 Hyperliquid 市场元数据缓存")
            return self._meta_and_asset_ctxs_cache

        if not force_refresh:
            cached = await self._get_meta_and_asset_ctxs_from_redis()
            if cached is not None:
                logger.debug("命中 Hyperliquid 市场元数据 Redis 缓存，后台刷新远端")
                self._set_meta_and_asset_ctxs_local_cache(cached)
                self._schedule_meta_and_asset_ctxs_refresh()
                return cached

        async with self._meta_and_asset_ctxs_lock:
            if not force_refresh and self._is_meta_and_asset_ctxs_cache_valid():
                logger.debug("命中 Hyperliquid 市场元数据缓存（锁内复检）")
                return self._meta_and_asset_ctxs_cache
            return await self._refresh_meta_and_asset_ctxs()

    async def get_all_mids(self) -> Dict[str, str]:
        """
        获取所有币种的中间价（allMids）
        """
        logger.debug("获取所有币种中间价")
        return await self._post({
            "type": "allMids"
        })

    async def get_approved_builders(self, user: str) -> List[Dict[str, Any]]:
        """
        获取用户当前已批准的 builder 列表。
        这里用于校验配置中的 builder 地址是否仍处于有效授权状态。
        """
        logger.debug(f"查询已批准的 builders: {user[:8]}...")
        result = await self._post({
            "type": "approvedBuilders",
            "user": user
        })
        return result or []

    async def get_max_builder_fee(self, user: str, builder: str) -> Optional[str]:
        """
        获取用户对指定 builder 地址的最大费率授权。
        builder 地址来自环境变量 HYPERLIQUID_BUILDER_ADDRESS。
        """
        logger.debug(f"查询 builder 最大费率授权: {user[:8]}... -> {builder[:8]}...")
        result = await self._post({
            "type": "maxBuilderFee",
            "user": user,
            "builder": builder
        })
        if result is None:
            return None
        return str(result)

    async def get_portfolio(self, user: str) -> Dict[str, Any]:
        """
        获取用户投资组合（portfolio）
        返回账户历史、盈亏等数据，包含 day/week/month/allTime 等周期
        使用 UI API 端点
        """
        logger.debug(f"获取投资组合: {user[:8]}...")
        await self._ensure_session()

        try:
            async with self.session.post(
                f"{self.UI_API_URL}/info",
                json={"type": "portfolio", "user": user},
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=30)
            ) as response:
                if response.status != 200:
                    error_text = await response.text()
                    raise Exception(f"Hyperliquid Portfolio API Error: {response.status} - {error_text}")
                return await response.json()
        except Exception as e:
            logger.exception(f"获取投资组合失败: {e}")
            raise

    async def batch_get_users(
        self,
        addresses: List[str],
        batch_size: int = 10,
        delay_ms: int = 200
    ) -> List[Dict[str, Any]]:
        """批量获取多个用户数据"""
        results = []
        total_batches = (len(addresses) + batch_size - 1) // batch_size

        logger.info(f"开始批量获取 {len(addresses)} 个用户数据，分 {total_batches} 批")

        for i in range(0, len(addresses), batch_size):
            batch = addresses[i:i + batch_size]
            batch_num = i // batch_size + 1

            logger.info(f"正在获取第 {i + 1}-{min(i + batch_size, len(addresses))} 个地址... (批次 {batch_num}/{total_batches})")

            # 并发获取当前批次
            tasks = []
            for address in batch:
                tasks.append(self._get_user_data(address))

            batch_results = await asyncio.gather(*tasks, return_exceptions=True)

            # 处理结果
            for address, result in zip(batch, batch_results):
                if isinstance(result, Exception):
                    logger.error(f"地址 {address[:8]}... 获取失败: {result}", exception=result)
                    results.append({
                        "address": address,
                        "state": None,
                        "fills": [],
                        "success": False,
                        "error": str(result)
                    })
                else:
                    results.append(result)

            # 批次间延迟
            if i + batch_size < len(addresses):
                await asyncio.sleep(delay_ms / 1000)

        success_count = sum(1 for r in results if r["success"])
        logger.info(f"批量获取完成！成功: {success_count}/{len(addresses)}")

        return results

    async def _get_user_data(self, address: str) -> Dict[str, Any]:
        """获取单个用户的完整数据"""
        try:
            # 并发获取状态和成交记录
            state, fills = await asyncio.gather(
                self.get_clearinghouse_state(address),
                self.get_user_fills(address)
            )

            return {
                "address": address,
                "state": state,
                "fills": fills,
                "success": True,
                "error": None
            }
        except Exception as e:
            logger.exception(f"获取用户 {address[:8]}... 数据失败: {e}")
            raise

    async def health_check(self) -> bool:
        """健康检查 """
        try:
            await self.get_all_mids()
            logger.info("Hyperliquid API 健康检查通过")
            return True
        except Exception as e:
            logger.exception(f"Hyperliquid API 健康检查失败: {e}")
            return False

    def _is_meta_and_asset_ctxs_cache_valid(self) -> bool:
        return (
            self._meta_and_asset_ctxs_cache is not None
            and (time.time() - self._meta_and_asset_ctxs_cached_at) < self.META_AND_ASSET_CTXS_LOCAL_CACHE_TTL_SECONDS
        )

    def _set_meta_and_asset_ctxs_local_cache(self, value: Dict[str, Any] | List[Any]) -> None:
        self._meta_and_asset_ctxs_cache = value
        self._meta_and_asset_ctxs_cached_at = time.time()

    def _get_meta_and_asset_ctxs_cache_key(self) -> str:
        network = "testnet" if self.base_url == self.TESTNET_URL else "mainnet"
        return f"{self.META_AND_ASSET_CTXS_CACHE_KEY_PREFIX}:{network}"

    async def _get_meta_and_asset_ctxs_from_redis(self) -> Optional[Dict[str, Any] | List[Any]]:
        try:
            return await redis_client.get(self._get_meta_and_asset_ctxs_cache_key())
        except Exception as e:
            logger.warning(f"读取 Hyperliquid 市场元数据 Redis 缓存失败: {e}")
            return None

    async def _set_meta_and_asset_ctxs_to_redis(self, value: Dict[str, Any] | List[Any]) -> None:
        try:
            await redis_client.setex(
                self._get_meta_and_asset_ctxs_cache_key(),
                self.META_AND_ASSET_CTXS_REDIS_CACHE_TTL_SECONDS,
                value,
            )
        except Exception as e:
            logger.warning(f"写入 Hyperliquid 市场元数据 Redis 缓存失败: {e}")

    def _schedule_meta_and_asset_ctxs_refresh(self) -> None:
        task = self._meta_and_asset_ctxs_refresh_task
        if task and not task.done():
            return
        self._meta_and_asset_ctxs_refresh_task = asyncio.create_task(self._refresh_meta_and_asset_ctxs_background())

    async def _refresh_meta_and_asset_ctxs_background(self) -> None:
        try:
            async with self._meta_and_asset_ctxs_lock:
                await self._refresh_meta_and_asset_ctxs()
        except Exception as e:
            logger.warning(f"后台刷新 Hyperliquid 市场元数据失败: {e}")

    async def _refresh_meta_and_asset_ctxs(self) -> Dict[str, Any] | List[Any]:
        logger.debug("获取市场元数据")
        result = await self._post({
            "type": "metaAndAssetCtxs"
        })
        if result is not None:
            self._set_meta_and_asset_ctxs_local_cache(result)
            await self._set_meta_and_asset_ctxs_to_redis(result)
        return result


# 全局单例
_hyperliquid_client: Optional[HyperliquidAPIClient] = None


def get_hyperliquid_client(use_testnet: bool = False) -> HyperliquidAPIClient:
    """获取 Hyperliquid API 客户端单例"""
    global _hyperliquid_client
    if _hyperliquid_client is None:
        _hyperliquid_client = HyperliquidAPIClient(use_testnet=use_testnet)
    return _hyperliquid_client


async def close_hyperliquid_client():
    """关闭 Hyperliquid API 客户端"""
    global _hyperliquid_client
    if _hyperliquid_client:
        await _hyperliquid_client.close()
        _hyperliquid_client = None
