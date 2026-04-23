"""
分布式锁集成测试

测试真实 Redis 环境下的分布式锁行为
"""
import asyncio
import multiprocessing
import socket
import time
from urllib.parse import urlparse

import pytest
from redis.asyncio import Redis

from app.core.config import REDIS_URL
from app.services.shared.kol_distributed_lock import KolDistributedLock


def _redis_available(redis_url: str) -> bool:
    parsed = urlparse(redis_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _redis_available(REDIS_URL),
    reason="Redis not available for distributed lock integration tests",
)


def make_redis_client(redis_url: str) -> Redis:
    return Redis.from_url(
        redis_url,
        decode_responses=False,
        socket_connect_timeout=1,
        socket_timeout=1,
    )


def worker_acquire_lock(redis_url: str, kol_id: str, result_queue: multiprocessing.Queue, delay: float = 0):
    """子进程函数：尝试获取锁"""
    time.sleep(delay)

    async def _acquire():
        client = make_redis_client(redis_url)
        lock = KolDistributedLock(client)
        result = await lock.acquire(kol_id, "binance")
        await client.aclose()
        return result

    result = asyncio.run(_acquire())
    result_queue.put(result)


def worker_release_lock(redis_url: str, kol_id: str, result_queue: multiprocessing.Queue):
    """子进程函数：释放锁"""
    async def _release():
        client = make_redis_client(redis_url)
        lock = KolDistributedLock(client)
        result = await lock.release(kol_id, "binance")
        await client.aclose()
        return result

    result = asyncio.run(_release())
    result_queue.put(result)


class TestKolDistributedLockIntegration:
    """分布式锁集成测试（需要真实 Redis）"""

    @pytest.fixture(autouse=True)
    async def ensure_redis_available(self):
        client = make_redis_client(REDIS_URL)
        try:
            await client.ping()
        except Exception:
            pytest.skip("Redis not available for distributed lock integration tests")
        finally:
            await client.aclose()

    @pytest.fixture(autouse=True)
    async def cleanup(self):
        """每个测试前清理测试数据"""
        client = make_redis_client(REDIS_URL)
        # 清理所有测试锁
        test_patterns = ["kol:lock:*test_kol*", "kol:worker:*test_kol*"]
        for pattern in test_patterns:
            try:
                keys = await client.keys(pattern)
                if keys:
                    await client.delete(*keys)
            except:
                pass
        await client.aclose()
        yield

    @pytest.fixture
    async def lock1(self):
        """创建第一个分布式锁实例"""
        client = make_redis_client(REDIS_URL)
        lock = KolDistributedLock(client)
        yield lock
        await lock.cleanup_all_locks()
        await client.aclose()

    @pytest.mark.asyncio
    async def test_lock_acquire_release(self, lock1):
        """测试锁的获取和释放"""
        kol_id = "test_kol_001"

        # 获取锁
        acquired = await lock1.acquire(kol_id, "binance")
        assert acquired is True

        # 验证锁被持有
        is_held = await lock1.is_locked_by_me(kol_id, "binance")
        assert is_held is True

        # 释放锁
        released = await lock1.release(kol_id, "binance")
        assert released is True

        # 验证锁已释放
        is_held = await lock1.is_locked_by_me(kol_id, "binance")
        assert is_held is False

    @pytest.mark.asyncio
    async def test_exclusive_lock_with_different_workers(self):
        """测试互斥锁：两个不同 worker 不能同时持有同一把锁"""
        kol_id = "test_kol_003"

        # 启动第一个进程获取锁
        result_queue1 = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=worker_acquire_lock, args=(REDIS_URL, kol_id, result_queue1))
        p1.start()
        p1.join()
        acquired1 = result_queue1.get()
        assert acquired1 is True, "第一个 worker 应该成功获取锁"

        # 等待一小段时间确保 Redis 写入完成
        time.sleep(0.2)

        # 启动第二个进程尝试获取锁（应该失败）
        result_queue2 = multiprocessing.Queue()
        p2 = multiprocessing.Process(target=worker_acquire_lock, args=(REDIS_URL, kol_id, result_queue2))
        p2.start()
        p2.join()
        acquired2 = result_queue2.get()
        assert acquired2 is False, "第二个 worker 不应该成功获取锁"

    @pytest.mark.asyncio
    async def test_multi_lock(self):
        """测试多把锁"""
        # 清理之前的测试数据
        client = make_redis_client(REDIS_URL)
        lock = KolDistributedLock(client)
        
        # 清理测试用的锁
        test_keys = ["kol:lock:binance:test_kol_100", "kol:lock:binance:test_kol_101", "kol:lock:gate:test_kol_102"]
        for key in test_keys:
            try:
                await client.delete(key)
            except:
                pass

        kol_ids = [
            {"id": "test_kol_100", "platform": "binance"},
            {"id": "test_kol_101", "platform": "binance"},
            {"id": "test_kol_102", "platform": "gate"},
        ]

        # 批量获取锁
        await lock.register_worker(kol_ids)

        # 验证所有锁都被持有
        for item in kol_ids:
            is_held = await lock.is_locked_by_me(item["id"], item["platform"])
            assert is_held is True

        # 批量释放锁
        await lock.unregister_worker([kol_ids[0], kol_ids[1]])

        # 验证前两个已释放，第三个仍持有
        assert await lock.is_locked_by_me(kol_ids[0]["id"], kol_ids[0]["platform"]) is False
        assert await lock.is_locked_by_me(kol_ids[1]["id"], kol_ids[1]["platform"]) is False
        assert await lock.is_locked_by_me(kol_ids[2]["id"], kol_ids[2]["platform"]) is True

        await lock.release(kol_ids[2]["id"], kol_ids[2]["platform"])
        await client.aclose()

    @pytest.mark.asyncio
    async def test_heartbeat(self):
        """测试心跳续期"""
        client = make_redis_client(REDIS_URL)
        lock = KolDistributedLock(client)

        kol_id = "test_kol_300"

        # 获取锁
        await lock.acquire(kol_id, "binance")

        # 手动实现一个简化版的心跳续期
        async def heartbeat():
            while True:
                await asyncio.sleep(1)  # 缩短间隔用于测试
                renewal_script = """
                if redis.call("get", KEYS[1]) == ARGV[1] then
                    return redis.call("expire", KEYS[1], ARGV[2])
                else
                    return 0
                end
                """
                for kol_account_id in list(lock._acquired_locks):
                    try:
                        key = f"{lock.LOCK_PREFIX}{kol_account_id}"
                        await lock.redis.eval(renewal_script, 1, key, lock.worker_id, lock.LOCK_TTL)
                    except Exception:
                        pass

        # 启动心跳任务
        heartbeat_task = asyncio.create_task(heartbeat())

        # 等待一段时间
        await asyncio.sleep(2)

        # 验证锁仍然被持有
        is_held = await lock.is_locked_by_me(kol_id, "binance")
        assert is_held is True

        # 停止心跳
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass

        # 清理
        await lock.release(kol_id, "binance")
        await client.aclose()

    @pytest.mark.asyncio
    async def test_concurrent_acquire_from_multiple_workers(self):
        """测试多个 worker 并发获取锁（使用多进程）"""
        kol_id = "test_kol_500"

        # 启动两个进程并发获取锁
        result_queue1 = multiprocessing.Queue()
        result_queue2 = multiprocessing.Queue()

        p1 = multiprocessing.Process(target=worker_acquire_lock, args=(REDIS_URL, kol_id, result_queue1))
        p2 = multiprocessing.Process(target=worker_acquire_lock, args=(REDIS_URL, kol_id, result_queue2))

        p1.start()
        p2.start()

        p1.join()
        p2.join()

        acquired1 = result_queue1.get()
        acquired2 = result_queue2.get()

        # 只有一个成功
        success_count = sum([acquired1, acquired2])
        assert success_count == 1, f"只有一个 worker 应该成功获取锁，实际成功: {success_count}"
