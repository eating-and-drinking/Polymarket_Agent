"""Redis Pub/Sub 订阅器"""

import asyncio
import json
from typing import Any, Awaitable, Callable, Dict, List, Optional

import redis.asyncio as aioredis
from ..core.redis import get_redis
from loguru import logger


class ConfigSubscriber:
    """配置订阅器

    订阅 FastAPI 发送的配置变更消息
    """

    def __init__(self) -> None:
        self._running = False
        self._pubsub: Optional[aioredis.client.PubSub] = None
        self._callbacks: Dict[str, Callable[[Any], Awaitable[None]]] = {}

    def register_callback(self, message_type: str, callback: Callable[[Any], Awaitable[None]]) -> None:
        """注册消息回调

        Args:
            message_type: 消息类型 (kol_add, kol_remove, kol_update, shutdown)
            callback: 回调函数
        """
        self._callbacks[message_type] = callback
        logger.debug(f"注册回调: {message_type}")

    async def _handle_message(self, channel: str, data: Dict[str, Any]) -> None:
        """处理接收到的消息"""
        try:
            msg_type = data.get("type", "")

            if msg_type in self._callbacks:
                await self._callbacks[msg_type](data)
            else:
                logger.debug(f"未注册的消息类型: {msg_type}")

        except Exception as e:
            logger.exception(f"处理消息异常: {e}")

    async def subscribe(self, channels: List[str]) -> None:
        """订阅频道

        Args:
            channels: 频道列表
        """
        if self._running:
            logger.warning("ConfigSubscriber 已在运行中")
            return

        redis_client = await get_redis()
        self._pubsub = redis_client.pubsub()

        await self._pubsub.subscribe(*channels)
        self._running = True

        logger.info(f"订阅频道: {channels}")

    async def listen(self) -> None:
        """监听消息"""
        if not self._running or self._pubsub is None:
            raise RuntimeError("ConfigSubscriber 未启动")

        logger.info("开始监听消息...")

        while self._running:
            try:
                message = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)

                if message and message["type"] == "message":
                    channel = message["channel"]
                    try:
                        data = json.loads(message["data"])
                    except json.JSONDecodeError:
                        data = message["data"]

                    await self._handle_message(channel, data)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"监听异常: {e}")
                await asyncio.sleep(1)

    async def unsubscribe(self) -> None:
        """取消订阅"""
        self._running = False

        if self._pubsub:
            await self._pubsub.unsubscribe()
            await self._pubsub.close()
            self._pubsub = None

        logger.info("ConfigSubscriber 已停止")

    @property
    def is_running(self) -> bool:
        return self._running
