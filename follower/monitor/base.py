"""WebSocket 监控器基类"""

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Any, Optional, Set

import websockets
from ..pubsub.publisher import SignalPublisher
from loguru import logger


class BaseMonitor(ABC):
    """WebSocket 监控器基类"""

    def __init__(self, kol_addresses: Optional[Set[str]] = None):
        """
        Args:
            kol_addresses: 需要监控的 KOL 钱包地址集合
        """
        self._ws: Optional[Any] = None
        self._running = False
        self._reconnect_task: Optional[asyncio.Task] = None
        self._receive_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._kol_addresses: Set[str] = kol_addresses or set()
        self._signal_publisher = SignalPublisher()

    def update_kol_addresses(self, addresses: Set[str]) -> None:
        """更新 KOL 钱包地址集合"""
        self._kol_addresses = addresses
        logger.info(f"更新 KOL 地址数量: {len(addresses)}")

    def add_kol_address(self, address: str) -> None:
        """添加 KOL 钱包地址"""
        self._kol_addresses.add(address.lower())

    def remove_kol_address(self, address: str) -> None:
        """移除 KOL 钱包地址"""
        self._kol_addresses.discard(address.lower())

    @abstractmethod
    async def start(self) -> None:
        """启动监控器"""
        pass

    @abstractmethod
    async def stop(self) -> None:
        """停止监控器"""
        pass

    @abstractmethod
    async def _connect(self) -> None:
        """建立 WebSocket 连接"""
        pass

    @abstractmethod
    async def _handle_message(self, data: str) -> None:
        """处理接收到的消息"""
        pass

    async def _receive_loop(self) -> None:
        """接收消息循环 - 使用 async for 无限等待消息"""
        try:
            # 等待 WebSocket 连接建立（初始连接可能还未完成）
            wait_count = 0
            while self._ws is None and self._running:
                wait_count += 1
                if wait_count > 60:  # 最多等待约30秒
                    logger.debug(f"{self.__class__.__name__}: WebSocket 未初始化，等待超时")
                    return
                await asyncio.sleep(0.5)

            if not self._running:
                return

            logger.info(f"{self.__class__.__name__}: 开始接收消息...")
            assert self._ws is not None
            async for msg in self._ws:
                if not self._running:
                    break
                try:
                    data = json.loads(msg)
                    await self._handle_message(data)
                except json.JSONDecodeError:
                    logger.warning(f"{self.__class__.__name__}: 收到无效JSON: {msg}")
                except Exception as e:
                    logger.exception(f"{self.__class__.__name__}: 处理消息异常: {e}")

            # async for 正常退出 = 对端主动关闭（clean close 1000/1001）
            if self._running:
                logger.warning(f"{self.__class__.__name__}: WebSocket 连接被对端关闭，准备重连")
                await self._schedule_reconnect()

        except websockets.exceptions.ConnectionClosed as e:
            logger.warning(f"{self.__class__.__name__}: 连接关闭: {e}")
            if self._running:
                await self._schedule_reconnect()
        except Exception as e:
            logger.exception(f"{self.__class__.__name__}: 接收异常: {e}")
            if self._running:
                await self._schedule_reconnect()

    async def _schedule_reconnect(self) -> None:
        """调度重连"""
        if not self._running:
            return

        self._reconnect_task = asyncio.create_task(self._reconnect())

    async def _reconnect(self) -> None:
        """重连逻辑"""
        delays = [1, 2, 5, 10, 30, 60]

        for delay in delays:
            if not self._running:
                return

            logger.info(f"{self.__class__.__name__}: {delay}秒后重连...")
            await asyncio.sleep(delay)

            try:
                await self._connect()
                logger.info(f"{self.__class__.__name__}: 重连成功")
                return
            except Exception as e:
                logger.warning(f"{self.__class__.__name__}: 重连失败: {e}")

        logger.error(f"{self.__class__.__name__}: 重连次数耗尽")

    async def _heartbeat_loop(self, interval: int = 30) -> None:
        """心跳循环"""
        while self._running:
            await asyncio.sleep(interval)

            if self._ws and self._ws.state.name == "OPEN":
                try:
                    await self._ws.ping()
                except Exception as e:
                    logger.warning(f"{self.__class__.__name__}: 发送心跳失败: {e}")
