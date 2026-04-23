"""Follower - 跟单服务入口 (仅监控，无执行)"""

import asyncio
import json
import signal
from types import FrameType
from typing import Any, Dict, Optional

import aiohttp
from .core.logging import setup_logging
from .core.redis import close_redis, get_redis, init_redis
from .core.settings import get_settings
from .core.websocket_compat import apply_websocket_connection_lost_patch
from .lock.manager import LockManager
from .monitor.manager import MonitorManager
from .pubsub.subscriber import ConfigSubscriber
from .schemas.kol import KolAccount
from loguru import logger

# Redis 数据集 key（与 backend 保持一致）
FOLLOWER_KOL_ACCOUNTS_KEY = "follower:kol_accounts"
FOLLOWER_USER_WALLETS_KEY = "follower:user_wallets"


class FollowerService:
    """跟单服务 (仅监控)"""

    def __init__(self) -> None:
        self._running = False
        self._lock_manager: Optional[LockManager] = None
        self._monitor_manager: Optional[MonitorManager] = None
        self._config_subscriber: Optional[ConfigSubscriber] = None
        self._config_listener_task: Optional[asyncio.Task[None]] = None
        self._reconcile_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        """启动服务"""
        logger.info("启动跟单服务 (监控模式)...")
        apply_websocket_connection_lost_patch()
        self._running = True

        # 初始化 Redis
        await init_redis()

        # 创建 LockManager
        self._lock_manager = LockManager(
            on_lock_acquired=self._on_lock_acquired,
            on_lock_released=self._on_lock_released,
        )

        # 创建 MonitorManager
        self._monitor_manager = MonitorManager(
            on_lock_acquired=self._on_lock_acquired,
            on_lock_released=self._on_lock_released,
        )

        # 加载 KOL 和钱包：优先 Redis 数据集，空则降级 API
        loaded_from_cache = await self._load_from_redis_cache()
        if not loaded_from_cache:
            await self._load_initial_kols()
            await self._load_initial_user_wallets()

        # 初始化 MonitorManager
        await self._monitor_manager.initialize(
            lock_manager=self._lock_manager,
            kol_accounts=list(self._monitor_manager._kol_accounts.values()),
        )

        # 启动配置订阅 (监听 kol:add, kol:remove, kol:update, wallet:add, wallet:remove)
        self._config_subscriber = ConfigSubscriber()
        await self._config_subscriber.subscribe(["kol:add", "kol:remove", "kol:update", "wallet:add", "wallet:remove"])
        self._config_subscriber.register_callback("kol:add", self._handle_kol_add)
        self._config_subscriber.register_callback("kol:remove", self._handle_kol_remove)
        self._config_subscriber.register_callback("kol:update", self._handle_kol_update)
        self._config_subscriber.register_callback("wallet:add", self._handle_wallet_add)
        self._config_subscriber.register_callback("wallet:remove", self._handle_wallet_remove)
        # 启动后台任务监听配置消息
        self._config_listener_task = asyncio.create_task(self._config_subscriber.listen())

        # 启动所有监控
        await self._monitor_manager.start_all()

        # 启动 LockManager 心跳和锁释放监听
        await self._lock_manager.start_heartbeat()
        kol_ids = list(self._monitor_manager._kol_accounts.keys())
        if kol_ids:
            await self._lock_manager.start_release_listener(kol_ids)

        # 后台对账：确保 Redis 缓存数据与 API 一致
        if loaded_from_cache:
            self._reconcile_task = asyncio.create_task(self._reconcile_with_api())

        logger.info("跟单服务已启动 (监控模式)")

        # 等待停止事件
        await self._stop_event.wait()

    async def stop(self) -> None:
        """停止服务"""
        logger.info("停止跟单服务...")
        self._running = False

        # 停止 LockManager（取消心跳和监听任务）
        if self._lock_manager:
            await self._lock_manager.stop()

        # 通知停止
        self._stop_event.set()

        # 停止配置订阅
        if self._config_listener_task:
            self._config_listener_task.cancel()
            try:
                await self._config_listener_task
            except asyncio.CancelledError:
                pass
            self._config_listener_task = None
        if self._config_subscriber:
            await self._config_subscriber.unsubscribe()

        # 停止所有监控
        if self._monitor_manager:
            await self._monitor_manager.stop_all()

        # 停止后台对账任务
        if self._reconcile_task:
            self._reconcile_task.cancel()
            try:
                await self._reconcile_task
            except asyncio.CancelledError:
                pass
            self._reconcile_task = None

        # 关闭 Redis
        await close_redis()

        logger.info("跟单服务已停止")

    async def _load_from_redis_cache(self) -> bool:
        """从 Redis 数据集加载 KOL 和钱包

        Returns:
            True 如果成功加载了数据，False 如果缓存为空需降级 API
        """
        try:
            if self._monitor_manager is None:
                return False

            redis = await get_redis()

            # 加载 KOL 账户
            kol_raw = await redis.hgetall(FOLLOWER_KOL_ACCOUNTS_KEY)  # type: ignore[misc]
            # 加载用户钱包
            wallets_raw = await redis.smembers(FOLLOWER_USER_WALLETS_KEY)  # type: ignore[misc]

            if not kol_raw and not wallets_raw:
                logger.info("Redis 缓存为空，降级到 API 加载")
                return False

            # 解析 KOL 账户
            for kol_id_str, kol_json in kol_raw.items():
                try:
                    data = json.loads(kol_json)
                    kol_account = KolAccount(**data)
                    self._monitor_manager._kol_accounts[kol_account.id] = kol_account
                    if kol_account.platform == "hyperliquid" and kol_account.kol_address:
                        self._monitor_manager._kol_addresses[kol_account.kol_address.lower()] = kol_account.id
                except Exception as e:
                    logger.warning(f"解析 KOL 缓存失败: kol_id={kol_id_str}, error={e}")

            # 加载用户钱包
            if wallets_raw:
                await self._monitor_manager.load_user_wallets(list(wallets_raw))

            logger.info(f"从 Redis 缓存加载: KOL={len(self._monitor_manager._kol_accounts)}, 钱包={len(wallets_raw)}")
            return True

        except Exception as e:
            logger.warning(f"从 Redis 缓存加载失败，降级到 API: {e}")
            return False

    async def _reconcile_with_api(self) -> None:
        """后台对账：用 API 数据与已加载数据做 diff，增量更新"""
        try:
            if self._monitor_manager is None:
                return

            await asyncio.sleep(5)  # 等 monitors 稳定运行

            settings = get_settings()
            headers = {"X-Follower-Key": settings.FOLLOWER_API_KEY}

            # 1. 对账 KOL 账户
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        f"{settings.FASTAPI_BASE_URL}/api/v1/follower/kol/accounts",
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status == 200:
                            api_accounts = await resp.json()
                            api_kol_ids = set()

                            for data in api_accounts:
                                try:
                                    account = KolAccount(**data)
                                    api_kol_ids.add(account.id)
                                    if account.id not in self._monitor_manager._kol_accounts:
                                        await self._monitor_manager.add_kol(account)
                                        logger.info(f"对账: 新增 KOL {account.id}")
                                except Exception as e:
                                    logger.warning(f"对账: 解析 KOL 失败: {e}")

                            # 移除 API 中已不存在的 KOL
                            stale_ids = set(self._monitor_manager._kol_accounts.keys()) - api_kol_ids
                            for kol_id in stale_ids:
                                await self._monitor_manager.remove_kol(kol_id)
                                logger.info(f"对账: 移除过期 KOL {kol_id}")
            except Exception as e:
                logger.warning(f"对账 KOL 失败: {e}")

            # 2. 对账用户钱包
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        f"{settings.FASTAPI_BASE_URL}/api/v1/follower/wallets",
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            api_wallets = {w["wallet_address"].lower() for w in data.get("wallets", [])}
                            current_wallets = {w.lower() for w in self._monitor_manager._cached_user_wallets}

                            # 新增
                            for addr in api_wallets - current_wallets:
                                await self._monitor_manager.add_user_wallet(addr)
                                logger.info(f"对账: 新增钱包 {addr[:10]}...")

                            # 移除
                            for addr in current_wallets - api_wallets:
                                await self._monitor_manager.remove_user_wallet(addr)
                                logger.info(f"对账: 移除过期钱包 {addr[:10]}...")
            except Exception as e:
                logger.warning(f"对账钱包失败: {e}")

            logger.info("后台对账完成")

        except Exception as e:
            logger.exception(f"后台对账异常: {e}")

    async def _load_initial_kols(self) -> None:
        """从 FastAPI 加载初始 KOL 列表"""
        if self._monitor_manager is None:
            return

        settings = get_settings()
        url = f"{settings.FASTAPI_BASE_URL}/api/v1/follower/kol/accounts"

        headers = {"X-Follower-Key": settings.FOLLOWER_API_KEY}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        accounts = await resp.json()
                        for account in accounts:
                            kol_account = KolAccount(**account)
                            self._monitor_manager._kol_accounts[kol_account.id] = kol_account
                            if kol_account.platform == "hyperliquid" and kol_account.kol_address:
                                self._monitor_manager._kol_addresses[kol_account.kol_address.lower()] = kol_account.id
                        logger.info(f"从 FastAPI 加载了 {len(accounts)} 个 KOL 账户")
                    elif resp.status == 401:
                        logger.error("Follower API Key 无效")
                    else:
                        logger.warning(f"从 FastAPI 加载 KOL 失败: status={resp.status}")
        except Exception as e:
            logger.warning(f"从 FastAPI 加载 KOL 异常: {e}")

    async def _load_initial_user_wallets(self) -> None:
        """从 FastAPI 加载初始用户钱包列表"""
        if self._monitor_manager is None:
            return

        settings = get_settings()
        url = f"{settings.FASTAPI_BASE_URL}/api/v1/follower/wallets"

        headers = {"X-Follower-Key": settings.FOLLOWER_API_KEY}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        wallets = [w["wallet_address"] for w in data.get("wallets", [])]
                        await self._monitor_manager.load_user_wallets(wallets)
                        logger.info(f"从 FastAPI 加载了 {len(wallets)} 个用户钱包")
                    elif resp.status == 401:
                        logger.error("Follower API Key 无效")
                    else:
                        logger.warning(f"从 FastAPI 加载用户钱包失败: status={resp.status}")
        except Exception as e:
            logger.warning(f"从 FastAPI 加载用户钱包异常: {e}")

    async def _on_lock_acquired(self, kol_id: int, account: Optional[Any] = None) -> None:
        """锁获取成功回调"""
        logger.info(f"锁获取成功，开始监控: kol_id={kol_id}")

    async def _on_lock_released(self, kol_id: int) -> None:
        """锁释放回调"""
        logger.info(f"锁释放，停止监控: kol_id={kol_id}")

    async def _handle_kol_add(self, data: Dict[str, Any]) -> None:
        """处理 KOL 添加"""
        if not self._monitor_manager:
            return
        account = KolAccount(**data)
        await self._monitor_manager.add_kol(account)

    async def _handle_kol_remove(self, data: Dict[str, Any]) -> None:
        """处理 KOL 移除"""
        if not self._monitor_manager:
            return
        kol_id = data.get("kol_id")
        if kol_id:
            await self._monitor_manager.remove_kol(kol_id)

    async def _handle_kol_update(self, data: Dict[str, Any]) -> None:
        """处理 KOL 更新"""
        if not self._monitor_manager:
            return
        account = KolAccount(**data)
        await self._monitor_manager.update_kol(account)

    async def _handle_wallet_add(self, data: Dict[str, Any]) -> None:
        """处理钱包添加"""
        if not self._monitor_manager:
            return
        wallet_address = data.get("wallet_address")
        if wallet_address:
            await self._monitor_manager.add_user_wallet(wallet_address)
            logger.info(f"收到钱包添加事件: {wallet_address[:10]}...")

    async def _handle_wallet_remove(self, data: Dict[str, Any]) -> None:
        """处理钱包移除"""
        if not self._monitor_manager:
            return
        wallet_address = data.get("wallet_address")
        if wallet_address:
            await self._monitor_manager.remove_user_wallet(wallet_address)
            logger.info(f"收到钱包移除事件: {wallet_address[:10]}...")


def setup_signal_handlers(service: FollowerService) -> None:
    """设置信号处理器"""

    def signal_handler(sig: int, frame: Optional[FrameType]) -> None:
        logger.info(f"收到信号 {sig}")
        asyncio.create_task(service.stop())

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal_handler)


async def main() -> None:
    """主函数"""
    setup_logging()
    logger.info("初始化跟单服务...")

    service = FollowerService()
    setup_signal_handlers(service)

    try:
        await service.start()
    except Exception as e:
        logger.exception(f"跟单服务异常: {e}")
        await service.stop()


if __name__ == "__main__":
    asyncio.run(main())
