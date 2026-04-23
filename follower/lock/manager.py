"""分布式锁管理器"""

import asyncio
from typing import Awaitable, Callable, List, Optional, Set

from ..core.redis import (
    get_lock_holder,
    release_lock,
    renew_lock,
    try_acquire_lock,
)
from ..core.settings import get_settings
from loguru import logger


class LockManager:
    """分布式锁管理器

    职责：
    - 获取/释放 KOL 监控锁
    - 锁续期 (心跳)
    - 监听锁释放事件
    """

    def __init__(
        self,
        on_lock_acquired: Callable[[int], Awaitable[None]],
        on_lock_released: Callable[[int], Awaitable[None]],
    ):
        """
        Args:
            on_lock_acquired: 获取锁成功后的回调 (kol_id)
            on_lock_released: 锁释放后的回调 (kol_id)
        """
        self._instance_id = get_settings().FOLLOWER_INSTANCE_ID
        self._held_locks: Set[int] = set()  # 当前持有的 kol_id 集合
        self._on_lock_acquired = on_lock_acquired
        self._on_lock_released = on_lock_released
        self._running = False
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._release_listener_task: Optional[asyncio.Task] = None

    @property
    def instance_id(self) -> str:
        return self._instance_id

    @property
    def held_locks(self) -> Set[int]:
        """当前持有的锁集合"""
        return self._held_locks.copy()

    async def try_acquire(self, kol_id: int) -> bool:
        """尝试获取 KOL 锁

        Args:
            kol_id: KOL ID

        Returns:
            True 获取成功, False 已被其他实例持有
        """
        if kol_id in self._held_locks:
            logger.debug(f"已持有 kol_id={kol_id} 的锁")
            return True

        success = await try_acquire_lock(kol_id, self._instance_id)

        if success:
            self._held_locks.add(kol_id)
            logger.debug(f"获取锁成功: kol_id={kol_id}")
            await self._on_lock_acquired(kol_id)
        else:
            holder = await get_lock_holder(kol_id)
            logger.debug(f"获取锁失败: kol_id={kol_id}, 已持有者={holder}")

        return success

    async def release(self, kol_id: int) -> bool:
        """释放 KOL 锁

        Args:
            kol_id: KOL ID

        Returns:
            True 释放成功, False 释放失败
        """
        if kol_id not in self._held_locks:
            logger.warning(f"未持有 kol_id={kol_id} 的锁，无法释放")
            return False

        success = await release_lock(kol_id, self._instance_id)

        if success:
            self._held_locks.discard(kol_id)
            logger.info(f"释放锁成功: kol_id={kol_id}")
            await self._on_lock_released(kol_id)
        else:
            logger.warning(f"释放锁失败: kol_id={kol_id}")

        return success

    async def release_all(self) -> None:
        """释放所有持有的锁"""
        logger.info(f"释放所有锁: {len(self._held_locks)} 个")
        for kol_id in list(self._held_locks):
            await self.release(kol_id)

    async def renew(self, kol_id: int) -> bool:
        """续期 KOL 锁

        Args:
            kol_id: KOL ID

        Returns:
            True 续期成功, False 失败
        """
        if kol_id not in self._held_locks:
            return False

        success = await renew_lock(kol_id, self._instance_id)

        if not success:
            # 续期失败，可能锁已丢失
            logger.warning(f"续期锁失败，可能已丢失: kol_id={kol_id}")
            self._held_locks.discard(kol_id)
            await self._on_lock_released(kol_id)

        return success

    async def renew_all(self) -> None:
        """续期所有锁"""
        for kol_id in list(self._held_locks):
            await self.renew(kol_id)

    async def is_lock_held_by_me(self, kol_id: int) -> bool:
        """检查锁是否由我持有"""
        return kol_id in self._held_locks

    async def start_heartbeat(self, interval: int = 10) -> None:
        """启动心跳续期任务

        Args:
            interval: 续期间隔秒数
        """
        if self._heartbeat_task:
            logger.warning("心跳任务已在运行")
            return

        self._running = True
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(interval))
        logger.info(f"启动心跳任务，间隔 {interval} 秒")

    async def stop_heartbeat(self) -> None:
        """停止心跳任务"""
        self._running = False

        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None

        logger.info("停止心跳任务")

    async def _heartbeat_loop(self, interval: int) -> None:
        """心跳循环"""
        while self._running:
            await asyncio.sleep(interval)

            if not self._running:
                break

            try:
                await self.renew_all()
            except Exception as e:
                logger.exception(f"心跳续期异常: {e}")

    async def monitor_lock_release(self, kol_id: int) -> None:
        """监听锁释放事件

        当锁被释放或过期时，重新尝试获取

        Args:
            kol_id: KOL ID
        """
        while self._running:
            try:
                holder = await get_lock_holder(kol_id)

                if holder is None and kol_id not in self._held_locks:
                    # 锁已释放且不在我手中，尝试抢锁
                    logger.info(f"检测到锁释放，重新抢锁: kol_id={kol_id}")
                    success = await self.try_acquire(kol_id)

                    if success:
                        logger.info(f"重新抢锁成功: kol_id={kol_id}")
                    else:
                        # 没抢到，继续监听
                        await asyncio.sleep(1)
                else:
                    # 锁仍被持有或我已有锁
                    await asyncio.sleep(1)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"监听锁释放异常: {e}")
                await asyncio.sleep(1)

    async def start_release_listener(self, kol_ids: List[int]) -> None:
        """启动锁释放监听任务

        Args:
            kol_ids: 要监听的 kol_id 列表
        """
        if self._release_listener_task:
            logger.warning("释放监听任务已在运行")
            return

        self._running = True
        self._release_listener_task = asyncio.create_task(self._release_listener_loop(kol_ids))
        logger.info(f"启动锁释放监听任务: {len(kol_ids)} 个 KOL")

    async def stop_release_listener(self) -> None:
        """停止锁释放监听任务"""
        self._running = False

        if self._release_listener_task:
            self._release_listener_task.cancel()
            try:
                await self._release_listener_task
            except asyncio.CancelledError:
                pass
            self._release_listener_task = None

        logger.info("停止锁释放监听任务")

    async def stop(self) -> None:
        """停止所有后台任务"""
        self._running = False
        await self.stop_heartbeat()
        await self.stop_release_listener()
        logger.info("LockManager 已停止")

    async def _release_listener_loop(self, kol_ids: List[int]) -> None:
        """锁释放监听循环"""

        async def monitor_one(kol_id: int) -> None:
            while self._running:
                try:
                    holder = await get_lock_holder(kol_id)

                    if holder is None and kol_id not in self._held_locks:
                        # 锁已释放，尝试抢锁
                        success = await self.try_acquire(kol_id)
                        if success:
                            logger.debug(f"抢锁成功: kol_id={kol_id}")
                        else:
                            await asyncio.sleep(1)
                    else:
                        await asyncio.sleep(1)

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.exception(f"监听 kol_id={kol_id} 异常: {e}")
                    await asyncio.sleep(1)

        tasks = [asyncio.create_task(monitor_one(kol_id)) for kol_id in kol_ids]

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
