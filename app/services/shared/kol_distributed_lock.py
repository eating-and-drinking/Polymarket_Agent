"""
KOL 小号分布式锁

使用 Redis SET NX 实现分布式锁，防止多台服务器/进程重复监控同一小号
支持 platform 区分不同平台
"""
import asyncio
import logging
import os
import socket
from typing import Optional

import redis

logger = logging.getLogger(__name__)


class KolDistributedLock:
    """KOL 小号分布式锁"""

    LOCK_PREFIX = "kol:lock:"
    LOCK_TTL = 10  # 锁 TTL 10秒，快速过期
    HEARTBEAT_INTERVAL = 5  # 心跳续期间隔 5 秒

    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self.worker_id = self._generate_worker_id()
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._acquired_locks: dict = {}  # {(platform, kol_id): True}

    def _generate_worker_id(self) -> str:
        """生成唯一 Worker ID: hostname_pid_worker_id"""
        hostname = socket.gethostname()
        pid = os.getpid()
        worker_id = os.environ.get("UVICORN_WORKER_ID", "0")
        return f"{hostname}_{pid}_{worker_id}"

    def _decode_holder(self, holder) -> Optional[str]:
        """解码 holder 值，兼容 bytes 和 str"""
        if holder is None:
            return None
        if isinstance(holder, str):
            return holder
        return holder.decode()

    def _make_key(self, kol_account_id: str, platform: str) -> str:
        """生成锁 key: kol:lock:{platform}:{id}"""
        return f"{self.LOCK_PREFIX}{platform}:{kol_account_id}"

    def _make_lock_key(self, platform: str, kol_account_id: str) -> tuple:
        """生成锁的内部 key 元组"""
        return (platform, kol_account_id)

    async def _cleanup_stale_locks(self) -> None:
        """清理初始化时可能存在的陈旧锁"""
        try:
            pattern = f"{self.LOCK_PREFIX}*"
            cursor = 0
            while True:
                cursor, keys = await self.redis.scan(cursor, match=pattern, count=100)
                if keys:
                    for key in keys:
                        holder = await self.redis.get(key)
                        decoded = self._decode_holder(holder)
                        if decoded == self.worker_id:
                            await self.redis.delete(key)
                            logger.info(f"Cleaned up stale lock: {key}")
                if cursor == 0:
                    break
        except redis.RedisError as e:
            logger.exception(f"Error cleaning up stale locks: {e}")

    async def acquire(self, kol_account_id: str, platform: str) -> bool:
        """
        尝试获取指定小号的锁

        Args:
            kol_account_id: 小号账户 ID
            platform: 平台标识 (binance, gate, okx...)

        Returns:
            bool: 是否成功获取锁
        """
        key = self._make_key(kol_account_id, platform)
        lock_key = self._make_lock_key(platform, kol_account_id)

        try:
            result = await self.redis.set(
                key,
                self.worker_id,
                nx=True,
                ex=self.LOCK_TTL
            )
            if result:
                self._acquired_locks[lock_key] = True
                logger.info(f"Worker {self.worker_id} acquired lock for {platform}:{kol_account_id}")
                return True

            renewal_script = """
            if redis.call("get", KEYS[1]) == ARGV[1] then
                return redis.call("expire", KEYS[1], ARGV[2])
            else
                return 0
            end
            """
            result = await self.redis.eval(renewal_script, 1, key, self.worker_id, self.LOCK_TTL)
            if result:
                self._acquired_locks[lock_key] = True
                logger.info(f"Worker {self.worker_id} renewed lock for {platform}:{kol_account_id}")
                return True

            current_holder = await self.redis.get(key)
            decoded_holder = self._decode_holder(current_holder)
            logger.warning(f"Failed to acquire lock for {platform}:{kol_account_id}, holder: {decoded_holder}")
            return False
        except redis.RedisError as e:
            logger.exception(f"Redis error acquiring lock for {platform}:{kol_account_id}: {e}")
            return False

    async def release(self, kol_account_id: str, platform: str) -> bool:
        """释放指定小号的锁"""
        key = self._make_key(kol_account_id, platform)
        lock_key = self._make_lock_key(platform, kol_account_id)

        try:
            script = """
            if redis.call("get", KEYS[1]) == ARGV[1] then
                return redis.call("del", KEYS[1])
            else
                return 0
            end
            """
            result = await self.redis.eval(script, 1, key, self.worker_id)
            if lock_key in self._acquired_locks:
                del self._acquired_locks[lock_key]
            if result:
                logger.info(f"Worker {self.worker_id} released lock for {platform}:{kol_account_id}")
            return bool(result)
        except redis.RedisError as e:
            logger.exception(f"Redis error releasing lock for {platform}:{kol_account_id}: {e}")
            return False

    async def is_locked_by_me(self, kol_account_id: str, platform: str) -> bool:
        """检查指定小号的锁是否被当前 worker 持有"""
        key = self._make_key(kol_account_id, platform)
        try:
            holder = await self.redis.get(key)
            decoded = self._decode_holder(holder)
            return decoded == self.worker_id
        except redis.RedisError as e:
            logger.exception(f"Redis error checking lock for {platform}:{kol_account_id}: {e}")
            return False

    async def get_lock_holder(self, kol_account_id: str, platform: str) -> Optional[str]:
        """获取锁的持有者"""
        key = self._make_key(kol_account_id, platform)
        try:
            holder = await self.redis.get(key)
            return self._decode_holder(holder)
        except redis.RedisError as e:
            logger.exception(f"Redis error getting lock holder for {platform}:{kol_account_id}: {e}")
            return None

    async def register_worker(self, kol_account_ids: list[dict]) -> None:
        """批量获取锁"""
        results = await asyncio.gather(
            *[self.acquire(item["id"], item["platform"]) for item in kol_account_ids],
            return_exceptions=True
        )

        failed = []
        for item, result in zip(kol_account_ids, results):
            kol_id = item["id"]
            platform = item["platform"]
            if isinstance(result, Exception):
                logger.error(f"Exception acquiring lock for {platform}:{kol_id}: {result}")
                failed.append(f"{platform}:{kol_id}")
            elif not result:
                failed.append(f"{platform}:{kol_id}")

        if failed:
            logger.warning(f"Failed to acquire locks for: {failed}")

    async def unregister_worker(self, kol_account_ids: list[dict]) -> None:
        """批量释放锁"""
        await asyncio.gather(
            *[self.release(item["id"], item["platform"]) for item in kol_account_ids],
            return_exceptions=True
        )

    async def start_heartbeat(self) -> None:
        """启动心跳续期任务"""
        if self._heartbeat_task and not self._heartbeat_task.done():
            return

        await self._cleanup_stale_locks()

        async def heartbeat():
            while True:
                await asyncio.sleep(self.HEARTBEAT_INTERVAL)
                renewal_script = """
                if redis.call("get", KEYS[1]) == ARGV[1] then
                    return redis.call("expire", KEYS[1], ARGV[2])
                else
                    return 0
                end
                """
                for (platform, kol_id) in list(self._acquired_locks.keys()):
                    try:
                        key = self._make_key(kol_id, platform)
                        result = await self.redis.eval(
                            renewal_script, 1, key, self.worker_id, self.LOCK_TTL
                        )
                        if result:
                            logger.debug(f"Heartbeat renewed for {platform}:{kol_id}")
                    except redis.RedisError as e:
                        logger.exception(f"Redis error during heartbeat for {platform}:{kol_id}: {e}")

        self._heartbeat_task = asyncio.create_task(heartbeat())
        logger.info(f"Worker {self.worker_id} started heartbeat task")

    async def stop_heartbeat(self) -> None:
        """停止心跳续期任务"""
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None
        logger.info(f"Worker {self.worker_id} stopped heartbeat task")

    async def cleanup_all_locks(self) -> None:
        """清理当前 worker 持有的所有锁（包括 Redis 中可能存在的锁）"""
        logger.info(f"Worker {self.worker_id} 开始清理锁，内存中锁数量: {len(self._acquired_locks)}")

        # 先清理内存中记录的锁
        for (platform, kol_id) in list(self._acquired_locks.keys()):
            await self.release(kol_id, platform)

        # 再扫描 Redis，清理当前 worker 持有的所有锁
        try:
            pattern = f"{self.LOCK_PREFIX}*"
            cursor = 0
            while True:
                cursor, keys = await self.redis.scan(cursor, match=pattern, count=100)
                if keys:
                    for key in keys:
                        holder = await self.redis.get(key)
                        decoded = self._decode_holder(holder)
                        logger.info(f"检查锁 {key}, holder={decoded}, worker={self.worker_id}, match={decoded == self.worker_id}")
                        if decoded == self.worker_id:
                            # 提取 platform 和 kol_id
                            key_str = key.decode() if isinstance(key, bytes) else key
                            parts = key_str.replace(self.LOCK_PREFIX, "").split(":", 1)
                            if len(parts) == 2:
                                platform, kol_id = parts
                                await self.release(kol_id, platform)
                if cursor == 0:
                    break
        except Exception as e:
            logger.exception(f"清理 Redis 锁失败: {e}")
