"""Redis 连接"""

import asyncio
import json
import sys
from typing import Any, Callable, Optional, Union

import redis.asyncio as redis
from .settings import get_settings
from loguru import logger

_module = sys.modules[__name__]
if __name__ == "backend.follower.core.redis":
    sys.modules.setdefault("follower.core.redis", _module)
elif __name__ == "follower.core.redis":
    sys.modules.setdefault("backend.follower.core.redis", _module)

_redis_client: Optional[redis.Redis] = None
_pubsub_client: Optional[redis.client.PubSub] = None

# 锁相关常量
LOCK_TTL = 30  # 锁过期时间（秒）
LOCK_PREFIX = "kol:lock:"


async def init_redis() -> None:
    """初始化 Redis"""
    global _redis_client, _pubsub_client

    settings = get_settings()

    _redis_client = redis.from_url(
        settings.REDIS_URL,
        encoding="utf-8",
        decode_responses=True,
    )

    _pubsub_client = _redis_client.pubsub()

    logger.info("Redis 连接已初始化")


async def close_redis() -> None:
    """关闭 Redis 连接"""
    global _redis_client, _pubsub_client

    if _pubsub_client:
        await _pubsub_client.close()
        _pubsub_client = None

    if _redis_client:
        await _redis_client.close()
        _redis_client = None

    logger.info("Redis 连接已关闭")


async def get_redis() -> redis.Redis:
    """获取 Redis 客户端"""
    if _redis_client is None:
        raise RuntimeError("Redis 未初始化")
    return _redis_client


async def publish(channel: str, message: Union[dict, str]) -> None:
    """发布消息"""
    client = await get_redis()

    if isinstance(message, dict):
        message = json.dumps(message)

    await client.publish(channel, message)
    logger.debug(f"发布消息到 {channel}: {message}")


# ============ 分布式锁操作 ============


async def try_acquire_lock(kol_id: int, instance_id: str) -> bool:
    """尝试获取 KOL 监控锁

    Args:
        kol_id: KOL ID
        instance_id: 实例 ID

    Returns:
        True 获取成功, False 已被其他实例持有
    """
    client = await get_redis()
    lock_key = f"{LOCK_PREFIX}{kol_id}"

    # SET NX EX - 仅当键不存在时设置，并设置过期时间
    acquired = await client.set(lock_key, instance_id, nx=True, ex=LOCK_TTL)

    if acquired:
        logger.info(f"获取锁成功: kol_id={kol_id}, instance_id={instance_id}")
    else:
        holder = await client.get(lock_key)
        logger.debug(f"获取锁失败: kol_id={kol_id}, 已持有者={holder}")

    return bool(acquired)


async def release_lock(kol_id: int, instance_id: str) -> bool:
    """释放 KOL 监控锁

    Args:
        kol_id: KOL ID
        instance_id: 实例 ID

    Returns:
        True 释放成功, False 锁不属于该实例
    """
    client = await get_redis()
    lock_key = f"{LOCK_PREFIX}{kol_id}"

    # Lua 脚本：仅当锁属于当前实例时释放
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    else
        return 0
    end
    """
    result = await client.eval(script, 1, lock_key, instance_id)  # type: ignore[misc]

    if result:
        logger.info(f"释放锁成功: kol_id={kol_id}, instance_id={instance_id}")
    else:
        logger.warning(f"释放锁失败: kol_id={kol_id}, instance_id={instance_id}, 不持有锁")

    return bool(result)


async def renew_lock(kol_id: int, instance_id: str) -> bool:
    """续期 KOL 监控锁

    Args:
        kol_id: KOL ID
        instance_id: 实例 ID

    Returns:
        True 续期成功, False 锁不属于该实例
    """
    client = await get_redis()
    lock_key = f"{LOCK_PREFIX}{kol_id}"

    # Lua 脚本：仅当锁属于当前实例时续期
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("expire", KEYS[1], ARGV[2])
    else
        return 0
    end
    """
    result = await client.eval(script, 1, lock_key, instance_id, LOCK_TTL)  # type: ignore[misc]

    if result:
        logger.debug(f"续期锁成功: kol_id={kol_id}, instance_id={instance_id}")
    else:
        logger.warning(f"续期锁失败: kol_id={kol_id}, instance_id={instance_id}, 不持有锁")

    return bool(result)


async def get_lock_holder(kol_id: int) -> Optional[str]:
    """获取锁的持有者

    Args:
        kol_id: KOL ID

    Returns:
        实例 ID 或 None (无锁)
    """
    client = await get_redis()
    lock_key = f"{LOCK_PREFIX}{kol_id}"
    result: Optional[str] = await client.get(lock_key)
    return result


async def subscribe_lock_release(kol_id: int, callback: Callable[[int], Any]) -> None:
    """订阅锁释放事件

    当锁被释放或过期时，通知回调函数

    Args:
        kol_id: KOL ID
        callback: 锁释放时的回调函数
    """
    if _redis_client is None:
        raise RuntimeError("Redis 未初始化")
    pubsub = _redis_client.pubsub()

    try:
        # 订阅键过期事件 (需 Redis 开启 keyspace notifications)
        await pubsub.psubscribe("__keyevent@0__:expired")

        logger.info(f"订阅锁释放事件: kol_id={kol_id}")

        while True:
            message = await pubsub.get_message(timeout=1.0)
            if message and message["type"] == "pmessage":
                expired_key = message["channel"].split(":")[-1]
                if int(expired_key) == kol_id:
                    logger.info(f"检测到锁释放: kol_id={kol_id}")
                    await callback(kol_id)

            await asyncio.sleep(0.1)

    except asyncio.CancelledError:
        pass
    finally:
        await pubsub.unsubscribe()
        await pubsub.close()


class RedisSubscriber:
    """Redis 订阅器"""

    def __init__(self, *channels: str) -> None:
        self._channels = channels
        self._pubsub: Optional[redis.client.PubSub] = None
        self._running = False

    async def subscribe(self, callback: Callable[[str, dict], Any]) -> None:
        """订阅频道"""
        if _redis_client is None:
            raise RuntimeError("Redis 未初始化")

        self._pubsub = _redis_client.pubsub()
        await self._pubsub.subscribe(*self._channels)
        self._running = True

        logger.info(f"订阅频道: {self._channels}")

        while self._running:
            try:
                message = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)

                if message and message["type"] == "message":
                    channel = message["channel"]
                    data = json.loads(message["data"])
                    await callback(channel, data)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Redis 订阅异常: {e}")
                await asyncio.sleep(1)

    async def unsubscribe(self) -> None:
        """取消订阅"""
        self._running = False
        if self._pubsub:
            await self._pubsub.unsubscribe(*self._channels)
            await self._pubsub.close()
