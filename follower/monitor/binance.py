"""Binance WebSocket 监控器 - 每个 KOL 独立连接"""

import asyncio
import json
import os
import random
from typing import Any, Dict, Optional

import websockets
from ..core.settings import get_settings
from .base import BaseMonitor
from ..schemas.kol import KolAccount, KolTradeEvent
from loguru import logger

# 重连退避配置
RECONNECT_DELAYS = [1, 2, 5, 10, 30, 60]


class BinanceKOLMonitor(BaseMonitor):
    """单个 Binance KOL 的 WebSocket 监控器

    每个 KOL 独立连接，独立管理 listenKey
    """

    def __init__(self, kol_id: int, api_key: str, api_secret: str, is_testnet: bool = False):
        super().__init__()
        self._kol_id = kol_id
        self._api_key = api_key
        self._api_secret = api_secret
        self._is_testnet = is_testnet
        self._settings = get_settings()
        self._listen_key: Optional[str] = None
        self._renew_task: Optional[asyncio.Task] = None

        # 重连状态
        self._reconnect_index: int = 0
        self._reconnect_lock = asyncio.Lock()
        self._is_reconnecting: bool = False

    @property
    def kol_id(self) -> int:
        return self._kol_id

    def _get_reconnect_delay(self) -> float:
        """获取重连延迟（带随机抖动）"""
        base_delay = RECONNECT_DELAYS[min(self._reconnect_index, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_index = min(self._reconnect_index + 1, len(RECONNECT_DELAYS) - 1)
        return base_delay * random.uniform(0.8, 1.2)

    async def start(self) -> None:
        """启动监控器"""
        if self._running:
            logger.warning(f"BinanceKOLMonitor-{self._kol_id} 已在运行中")
            return

        self._running = True
        logger.info(f"启动 BinanceKOLMonitor-{self._kol_id}...")

        # 获取 listenKey
        self._listen_key = await self._get_listen_key()
        if not self._listen_key:
            logger.error(f"获取 listenKey 失败: kol_id={self._kol_id}")
            # 调度重连，重连成功后会自动启动任务
            await self._schedule_reconnect()
            # 仍然启动其他后台任务
        else:
            # 连接 WebSocket
            try:
                await self._connect()
            except Exception as e:
                logger.warning(f"WebSocket 初始连接失败，将自动重连: {e}")
                await self._schedule_reconnect()

        # 启动接收循环
        self._receive_task = asyncio.create_task(self._receive_loop())

        # 启动心跳
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        # 启动 listenKey 续期任务
        self._renew_task = asyncio.create_task(self._renew_loop())

        logger.info(f"BinanceKOLMonitor-{self._kol_id} 已启动")

    async def stop(self) -> None:
        """停止监控器"""
        if not self._running:
            return

        self._running = False

        # 取消任务
        for task in [
            self._receive_task,
            self._heartbeat_task,
            self._renew_task,
            self._reconnect_task,
        ]:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        # 关闭连接
        if self._ws:
            await self._ws.close()
            self._ws = None

        logger.info(f"BinanceKOLMonitor-{self._kol_id} 已停止")

    async def _get_listen_key(self) -> str:
        """获取 listenKey"""
        import aiohttp

        # 根据测试网/生产网选择 URL
        if self._is_testnet:
            base_url = self._settings.BINANCE_FUTURES_TESTNET_INFO_URL
        else:
            base_url = self._settings.BINANCE_FUTURES_INFO_URL

        url = f"{base_url}/fapi/v1/listenKey"
        headers = {"X-MBX-APIKEY": self._api_key}

        # 代理配置
        if self._settings.USE_PROXY and self._settings.HTTPS_PROXY:
            proxy = self._settings.HTTPS_PROXY
        else:
            proxy = None  # 直连，不使用代理

        timeout = aiohttp.ClientTimeout(total=30, connect=10)

        try:
            async with aiohttp.ClientSession(trust_env=False, timeout=timeout) as session:
                async with session.post(url, headers=headers, proxy=proxy) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        listen_key: str = data["listenKey"]
                        logger.info(f"获取 listenKey 成功: kol_id={self._kol_id}")
                        return listen_key
                    else:
                        logger.error(f"获取 listenKey 失败: kol_id={self._kol_id}, status={resp.status}")
                        return ""
        except Exception as e:
            logger.exception(f"获取 listenKey 异常: kol_id={self._kol_id}, {e}")
            return ""

    async def _renew_listen_key(self) -> None:
        """续期 listenKey"""
        import aiohttp
        from aiohttp import ClientConnectorError, ServerDisconnectedError

        # 根据测试网/生产网选择 URL
        if self._is_testnet:
            base_url = self._settings.BINANCE_FUTURES_TESTNET_INFO_URL
        else:
            base_url = self._settings.BINANCE_FUTURES_INFO_URL

        url = f"{base_url}/fapi/v1/listenKey?listenKey={self._listen_key}"
        headers = {"X-MBX-APIKEY": self._api_key}

        # 代理配置
        if self._settings.USE_PROXY and self._settings.HTTPS_PROXY:
            proxy = self._settings.HTTPS_PROXY
        else:
            proxy = None

        timeout = aiohttp.ClientTimeout(total=30, connect=10)

        try:
            async with aiohttp.ClientSession(trust_env=False, timeout=timeout) as session:
                async with session.put(url, headers=headers, proxy=proxy) as resp:
                    if resp.status == 200:
                        logger.debug(f"续期 listenKey 成功: kol_id={self._kol_id}")
                    else:
                        # 400 表示 listenKey 无效/过期，需要重新创建
                        logger.warning(f"续期 listenKey 失败 (400)，将重新创建: kol_id={self._kol_id}")
                        new_key = await self._get_listen_key()
                        if new_key:
                            self._listen_key = new_key
                            logger.info(f"listenKey 已重新创建: kol_id={self._kol_id}")
                        else:
                            logger.error(f"listenKey 重新创建失败: kol_id={self._kol_id}")
        except ClientConnectorError:
            # 代理连接失败（代理未运行/端口不通/网络不通）
            logger.warning(f"代理连接失败，无法续期 listenKey: kol_id={self._kol_id}, proxy={proxy}, 将在下次循环重试")
        except (ServerDisconnectedError, ConnectionResetError) as e:
            # 服务器断开连接
            logger.warning(f"Binance 服务器断开: kol_id={self._kol_id}, {e}, 将在下次循环重试")
        except asyncio.TimeoutError:
            logger.warning(f"续期 listenKey 超时: kol_id={self._kol_id}, 将在下次循环重试")
        except Exception as e:
            logger.warning(f"续期 listenKey 异常: kol_id={self._kol_id}, {e}, 将在下次循环重试")

    async def _renew_loop(self) -> None:
        """listenKey 续期循环 (每 50 分钟，在过期前 10 分钟续期)

        Binance listenKey 有效期 60 分钟，提前 10 分钟续期
        """
        while self._running:
            await asyncio.sleep(50 * 60)  # 50 分钟

            if not self._running:
                break

            await self._renew_listen_key()

    async def _schedule_reconnect(self) -> None:
        """调度重连"""
        if not self._running:
            return
        self._reconnect_task = asyncio.create_task(self._reconnect())

    async def _reconnect(self) -> None:
        """重连逻辑"""
        if not self._running:
            return

        async with self._reconnect_lock:
            if not self._running:
                return
            if self._is_reconnecting:
                return
            if self._ws and self._ws.state.name == "OPEN":
                return

            self._is_reconnecting = True

        try:
            delay = self._get_reconnect_delay()
            logger.info(f"{delay:.1f}秒后重连 Binance kol_id={self._kol_id}...")

            # 关闭旧连接
            if self._ws:
                try:
                    await self._ws.close()
                except Exception:
                    pass
                self._ws = None

            await asyncio.sleep(delay)

            if not self._running:
                return

            # 重新获取 listenKey
            self._listen_key = await self._get_listen_key()
            if not self._listen_key:
                logger.warning(f"重连获取 listenKey 失败: kol_id={self._kol_id}")
                await self._schedule_reconnect()
                return

            # 重新连接
            await self._connect()
            self._reconnect_index = 0
            self._is_reconnecting = False
            logger.info(f"Binance 重连成功: kol_id={self._kol_id}")

            # 重连成功后，重启接收循环（旧的可能已退出）
            if self._receive_task is None or self._receive_task.done():
                self._receive_task = asyncio.create_task(self._receive_loop())
                logger.debug(f"重启接收循环: kol_id={self._kol_id}")

        except asyncio.TimeoutError:
            logger.warning(f"Binance WebSocket 重连超时: kol_id={self._kol_id}")
            await self._schedule_reconnect()
        except Exception as e:
            logger.warning(f"Binance 重连失败: kol_id={self._kol_id}, {e}")
            await self._schedule_reconnect()
        finally:
            self._is_reconnecting = False

    async def _connect(self) -> None:
        """建立 WebSocket 连接"""
        # 清除可能残留的代理环境变量，确保直连
        for var in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]:
            os.environ.pop(var, None)

        if not self._listen_key:
            raise ValueError(f"listenKey 为空: kol_id={self._kol_id}")

        # 根据测试网/生产网选择 WebSocket URL
        if self._is_testnet:
            ws_url = self._settings.BINANCE_WS_TESTNET_URL
        else:
            ws_url = self._settings.BINANCE_WS_URL

        url = f"{ws_url}/{self._listen_key}"
        logger.info(f"正在连接 Binance WebSocket (直连): kol_id={self._kol_id}, url={url}")

        # WebSocket 不使用代理，直连
        # 设置 ping_interval 和 ping_timeout 让库自动处理 ping/pong，保持连接活跃
        try:
            self._ws = await asyncio.wait_for(
                websockets.connect(
                    url,
                    ping_interval=60,  # 每60秒发送ping，保持连接活跃
                    ping_timeout=30,  # 等待pong的超时时间
                    close_timeout=30,
                ),
                timeout=15,
            )
        except asyncio.TimeoutError:
            logger.error(f"Binance WebSocket 连接超时: kol_id={self._kol_id}, url={url}")
            raise
        logger.info(f"已连接到 Binance WebSocket: kol_id={self._kol_id}")

    async def _handle_message(self, data: Any) -> None:
        """处理接收到的消息"""
        try:
            msg = json.loads(data) if isinstance(data, str) else data

            # Binance 用户数据流事件类型
            event_type = msg.get("e")
            logger.info(f"[Binance WS] 收到消息: event_type={event_type}, kol_id={self._kol_id}")

            if event_type == "ORDER_TRADE_UPDATE":
                await self._handle_order_trade_update(msg)
            elif event_type == "ACCOUNT_UPDATE":
                await self._handle_account_update(msg)
            elif event_type == "MARGIN_CALL":
                await self._handle_margin_call(msg)
            else:
                logger.info(f"[Binance WS] 未处理类型: {event_type}, kol_id={self._kol_id}")

        except json.JSONDecodeError:
            logger.warning(f"JSON 解析失败: {data[:100]}")
        except Exception as e:
            logger.exception(f"处理消息异常: {e}")

    async def _handle_order_trade_update(self, msg: Dict) -> None:
        """处理订单/成交更新"""
        try:
            event_time = msg.get("E", 0)
            order = msg.get("o", {})

            order_id = str(order.get("i", ""))
            symbol = order.get("s", "")
            side = order.get("S", "")  # BUY or SELL
            size = float(order.get("l", 0))  # 本次成交量
            price = float(order.get("L", 0))  # 成交价格

            if size <= 0:
                logger.info(f"[Binance WS] 订单被过滤: size={size} <= 0, order_id={order_id}, kol_id={self._kol_id}")
                return

            # 转换币种格式 BTCUSDT -> BTC
            coin = symbol.replace("USDT", "").replace("USDC", "")

            event = KolTradeEvent(
                type="kol_trade",
                platform="binance",
                kol_id=self._kol_id,
                wallet=f"kol_{self._kol_id}",  # Backend 期望的格式
                coin=coin,
                side=side,  # Buy / Sell (保持原始)
                sz=str(size),
                px=str(price),
                value=str(size * price),
                tid=int(f"{order_id}{event_time}"),
                hash=f"bn_{order_id}",
                time=event_time,
            )

            # 发布到 Redis
            await self._signal_publisher.publish_trade_signal(event)
            logger.info(f"[Binance WS] 发布交易信号: kol_id={self._kol_id}, {side} {size} {coin} @ {price}")

        except Exception as e:
            logger.exception(f"处理订单更新异常: {e}")

    async def _handle_account_update(self, msg: Dict) -> None:
        """处理账户更新"""
        # TODO: 根据需要实现
        pass

    async def _handle_margin_call(self, msg: Dict) -> None:
        """处理保证金追加通知"""
        # TODO: 根据需要实现
        pass


class BinanceMonitor:
    """Binance KOL 监控管理器

    管理所有 Binance KOL 的 WebSocket 连接
    """

    def __init__(self) -> None:
        self._kol_monitors: Dict[int, BinanceKOLMonitor] = {}

    async def add_kol(self, account: KolAccount) -> None:
        """添加 KOL 监控

        Args:
            account: KOL 账户
        """
        if account.platform != "binance":
            raise ValueError(f"不是 Binance 账户: {account.platform}")

        if account.id in self._kol_monitors:
            logger.warning(f"KOL {account.id} 已在监控中")
            return

        monitor = BinanceKOLMonitor(
            kol_id=account.id,
            api_key=account.api_key or "",
            api_secret=account.api_secret or "",
            is_testnet=getattr(account, "is_testnet", False),
        )

        self._kol_monitors[account.id] = monitor
        try:
            await monitor.start()
            logger.info(f"添加 Binance KOL 监控: kol_id={account.id}")
        except Exception as e:
            logger.error(f"启动 Binance KOL {account.id} 监控失败: {e}")
            # 不影响其他 KOL 继续运行

    async def remove_kol(self, kol_id: int) -> None:
        """移除 KOL 监控

        Args:
            kol_id: KOL ID
        """
        if kol_id not in self._kol_monitors:
            logger.warning(f"KOL {kol_id} 不在监控中")
            return

        monitor = self._kol_monitors.pop(kol_id)
        await monitor.stop()
        logger.info(f"移除 Binance KOL 监控: kol_id={kol_id}")

    async def stop_all(self) -> None:
        """停止所有监控"""
        for kol_id, monitor in list(self._kol_monitors.items()):
            await monitor.stop()
        self._kol_monitors.clear()
        logger.info("停止所有 Binance KOL 监控")
