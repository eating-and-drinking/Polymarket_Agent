"""
Redis客户端管理
"""

import redis.asyncio as redis
from app.core.config import REDIS_URL
import logging
import json

logger = logging.getLogger(__name__)


class RedisClient:
    """Redis客户端封装"""

    def __init__(self):
        self.redis_client = None

    async def connect(self):
        try:
            self.redis_client = redis.from_url(
                REDIS_URL,
                decode_responses=True,
                max_connections=100,
                socket_keepalive=True,
                socket_connect_timeout=5,
                retry_on_timeout=True,
            )
            await self.redis_client.ping()
            logger.info("Redis连接成功（连接池：100）")
        except Exception as e:
            logger.warning(f"Redis连接失败（服务继续启动）: {e}")
            self.redis_client = None

    async def disconnect(self):
        if self.redis_client:
            await self.redis_client.close()
            logger.info("Redis连接已关闭")

    async def set(self, key: str, value: any, expire: int = None, nx: bool = False, ex: int = None):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，跳过SET")
                return False
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            expire_time = ex if ex is not None else expire
            result = await self.redis_client.set(key, value, ex=expire_time, nx=nx)
            return result is not None if nx else True
        except Exception as e:
            logger.exception(f"Redis SET失败: {e}")
            raise

    async def get(self, key: str):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，返回None")
                return None
            value = await self.redis_client.get(key)
            if value is not None:
                # Only parse JSON objects/arrays; keep scalar strings as strings.
                if isinstance(value, str):
                    stripped = value.lstrip()
                    if stripped.startswith("{") or stripped.startswith("["):
                        try:
                            return json.loads(value)
                        except json.JSONDecodeError:
                            return value
                return value
            return None
        except Exception as e:
            logger.exception(f"Redis GET失败: {e}")
            raise

    async def delete(self, key: str):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，跳过DELETE")
                return
            await self.redis_client.delete(key)
        except Exception as e:
            logger.exception(f"Redis DELETE失败: {e}")
            raise

    async def exists(self, key: str):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，返回0")
                return 0
            return await self.redis_client.exists(key)
        except Exception as e:
            logger.exception(f"Redis EXISTS失败: {e}")
            raise

    async def hset(self, name: str, mapping: dict):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，跳过HSET")
                return 0
            await self.redis_client.hset(name, mapping=mapping)
        except Exception as e:
            logger.exception(f"Redis HSET失败: {e}")
            raise

    async def hget(self, name: str, key: str):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，返回None")
                return None
            return await self.redis_client.hget(name, key)
        except Exception as e:
            logger.exception(f"Redis HGET失败: {e}")
            raise

    async def hgetall(self, name: str):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，返回空字典")
                return {}
            return await self.redis_client.hgetall(name)
        except Exception as e:
            logger.exception(f"Redis HGETALL失败: {e}")
            raise

    async def setex(self, key: str, time: int, value: any):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，跳过SETEX")
                return
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, tuple):
                # 将 tuple 转为 dict 存储，如 (list, int) -> {"data": list, "total": int}
                value = json.dumps({"data": list(value[0]), "total": value[1]}, ensure_ascii=False)
            await self.redis_client.setex(key, time, value)
        except Exception as e:
            logger.exception(f"Redis SETEX失败: {e}")
            raise

    async def publish(self, channel: str, message: any):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，跳过PUBLISH")
                return 0
            if isinstance(message, (dict, list)):
                message = json.dumps(message, ensure_ascii=False)
            await self.redis_client.publish(channel, message)
        except Exception as e:
            logger.exception(f"Redis PUBLISH失败: {e}")
            raise

    def pubsub(self):
        try:
            if self.redis_client is None:
                logger.warning("Redis客户端未初始化，无法创建PUBSUB")
                return None
            return self.redis_client.pubsub()
        except Exception as e:
            logger.exception(f"Redis PUBSUB失败: {e}")
            raise

    async def sadd(self, name: str, *values):
        try:
            return await self.redis_client.sadd(name, *values)
        except Exception as e:
            logger.exception(f"Redis SADD失败: {e}")
            raise

    async def srem(self, name: str, *values):
        try:
            return await self.redis_client.srem(name, *values)
        except Exception as e:
            logger.exception(f"Redis SREM失败: {e}")
            raise

    async def smembers(self, name: str):
        try:
            return await self.redis_client.smembers(name)
        except Exception as e:
            logger.exception(f"Redis SMEMBERS失败: {e}")
            raise

    async def sismember(self, name: str, value):
        try:
            return await self.redis_client.sismember(name, value)
        except Exception as e:
            logger.exception(f"Redis SISMEMBER失败: {e}")
            raise

    async def incr(self, key: str, amount: int = 1):
        try:
            return await self.redis_client.incr(key, amount)
        except Exception as e:
            logger.exception(f"Redis INCR失败: {e}")
            raise

    async def expire(self, key: str, time: int):
        try:
            return await self.redis_client.expire(key, time)
        except Exception as e:
            logger.exception(f"Redis EXPIRE失败: {e}")
            raise

    def pipeline(self):
        """返回 Redis pipeline 对象"""
        if self.redis_client is None:
            logger.warning("Redis客户端未初始化，无法创建PIPELINE")
            return None
        return self.redis_client.pipeline()

    async def get_pool_stats(self) -> dict:
        try:
            if self.redis_client and hasattr(self.redis_client, "connection_pool"):
                pool = self.redis_client.connection_pool

                stats = {
                    "max_connections": pool.max_connections if hasattr(pool, "max_connections") else 100,
                    "status": "connected",
                }

                try:
                    if hasattr(pool, "_created_connections"):
                        stats["created_connections"] = len(pool._created_connections)
                    if hasattr(pool, "_available_connections"):
                        available = len(pool._available_connections)
                        stats["available_connections"] = available
                        stats["in_use_connections"] = stats["max_connections"] - available
                        stats["usage_percent"] = round(
                            (stats["in_use_connections"] / stats["max_connections"]) * 100, 2
                        )
                except:
                    pass

                return stats
            return {"status": "disconnected"}
        except Exception as e:
            logger.exception(f"获取连接池统计失败: {e}")
            return {"status": "error", "error": str(e)}


redis_client = RedisClient()


async def init_redis():
    await redis_client.connect()


async def ensure_redis() -> bool:
    if redis_client.redis_client is not None:
        return True
    try:
        await init_redis()
        return True
    except Exception as e:
        logger.warning(f"Redis懒初始化失败，将继续走降级路径: {e}")
        return False


async def close_redis():
    await redis_client.disconnect()
