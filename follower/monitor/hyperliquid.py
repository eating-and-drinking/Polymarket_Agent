"""Hyperliquid WebSocket 监控器 - 多路复用"""

import asyncio
import json
import random
import time
from typing import Any, Dict, List, Optional, Set

import websockets
from ..core.settings import get_settings
from .base import BaseMonitor
from ..schemas.kol import KolAccount, KolTradeEvent
from loguru import logger

# 重连退避配置
RECONNECT_DELAYS = [1, 2, 5, 10, 30, 60]
HEARTBEAT_INTERVAL = 30
RECEIVE_TIMEOUT = 75
SUBSCRIPTION_ACK_TIMEOUT = 15

# WebSocket 并发限制
WS_SEND_CONCURRENCY_LIMIT = 10


class HyperliquidMonitorStats:
    """Hyperliquid 监控统计"""

    def __init__(self) -> None:
        self.is_running: bool = False
        self.is_connected: bool = False
        self.subscribed_coins: int = 0
        self.total_trades_received: int = 0
        self.reconnect_count: int = 0
        self.last_trade_time: float = 0
        self.start_time: float = 0
        self.last_heartbeat_time: float = 0

    def to_dict(self) -> Dict[str, Any]:
        uptime = time.time() - self.start_time if self.start_time > 0 else 0
        return {
            "is_running": self.is_running,
            "is_connected": self.is_connected,
            "subscribed_coins": self.subscribed_coins,
            "total_trades_received": self.total_trades_received,
            "reconnect_count": self.reconnect_count,
            "last_trade_time": self.last_trade_time,
            "uptime_seconds": uptime,
            "trades_per_second": self.total_trades_received / uptime if uptime > 0 else 0,
        }


class HyperliquidMonitor(BaseMonitor):
    """Hyperliquid WebSocket 监控器

    支持在单个连接上订阅多个 coin，实现多路复用
    通过钱包地址匹配 KOL
    """

    def __init__(self) -> None:
        super().__init__()
        self._settings = get_settings()
        self._coins: Set[str] = set()
        # 钱包地址到 KOL ID 的映射
        self._address_to_kol_id: Dict[str, int] = {}

        # 订阅状态跟踪
        self._pending_subscriptions: Set[str] = set()
        self._confirmed_subscriptions: Set[str] = set()
        self._failed_subscriptions: Set[str] = set()
        self._last_message_time: float = 0

        # 重连状态
        self._reconnect_index: int = 0
        self._reconnect_lock = asyncio.Lock()
        self._is_reconnecting: bool = False

        # 统计
        self._stats = HyperliquidMonitorStats()

        # 已订阅的币种
        self._subscribed_coins: Set[str] = set()

    def get_stats(self) -> Dict[str, Any]:
        """获取监控统计"""
        return self._stats.to_dict()

    def update_kol_accounts(self, accounts: List[KolAccount]) -> None:
        """更新 KOL 账户列表

        Args:
            accounts: KOL 账户列表
        """
        self._address_to_kol_id.clear()
        for account in accounts:
            if account.platform == "hyperliquid" and account.kol_address:
                addr = account.kol_address.lower()
                self._address_to_kol_id[addr] = account.id

        self.update_kol_addresses(set(self._address_to_kol_id.keys()))
        logger.info(f"更新 Hyperliquid KOL 映射: {len(self._address_to_kol_id)} 个")

    def get_kol_id_by_address(self, address: str) -> Optional[int]:
        """通过钱包地址获取 KOL ID

        Args:
            address: 钱包地址

        Returns:
            KOL ID 或 None
        """
        return self._address_to_kol_id.get(address.lower())

    async def start(self) -> None:
        """启动监控器"""
        if self._running:
            logger.warning("HyperliquidMonitor 已在运行中")
            return

        self._running = True
        self._stats.is_running = True
        self._stats.start_time = time.time()
        self._last_message_time = time.time()
        logger.info("启动 HyperliquidMonitor...")

        # 启动接收循环，让订阅 ACK 始终由主读取循环处理
        self._receive_task = asyncio.create_task(self._receive_loop())

        # 连接并订阅
        try:
            await self._connect()
        except Exception as e:
            logger.warning(f"WebSocket 初始连接失败，将自动重连: {e}")
            # 继续启动，后台会重连

        # 启动心跳
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        logger.info("HyperliquidMonitor 已启动")

    async def stop(self) -> None:
        """停止监控器"""
        if not self._running:
            return

        self._running = False
        self._stats.is_running = False

        # 取消任务
        for task in [self._receive_task, self._heartbeat_task, self._reconnect_task]:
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

        self._stats.is_connected = False
        self._subscribed_coins.clear()
        logger.info("HyperliquidMonitor 已停止")

    def _get_reconnect_delay(self) -> float:
        """获取重连延迟（带随机抖动）"""
        base_delay = RECONNECT_DELAYS[min(self._reconnect_index, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_index = min(self._reconnect_index + 1, len(RECONNECT_DELAYS) - 1)
        return base_delay * random.uniform(0.8, 1.2)

    def _track_subscriptions(self, coins: List[str]) -> None:
        """跟踪订阅状态"""
        self._pending_subscriptions = set(coins)
        self._confirmed_subscriptions.clear()
        self._failed_subscriptions.clear()

    async def _wait_for_subscription_acks(self) -> None:
        """等待订阅确认，由主接收循环消费 ACK"""
        deadline = time.time() + SUBSCRIPTION_ACK_TIMEOUT
        while self._pending_subscriptions and time.time() < deadline and self._running:
            if not self._ws or self._ws.state.name != "OPEN":
                break
            await asyncio.sleep(0.1)

    async def _handle_subscription_response(self, msg: Dict[str, Any]) -> None:
        """处理订阅响应"""
        channel = msg.get("channel")
        if channel != "subscriptionResponse":
            return

        msg_data = msg.get("data", {})
        subscription = msg_data.get("subscription", {}) if isinstance(msg_data, dict) else {}

        if subscription.get("type") != "trades":
            return

        coin = subscription.get("coin")
        if coin:
            self._pending_subscriptions.discard(coin)
            self._confirmed_subscriptions.add(coin)

    async def _connect(self) -> None:
        """建立 WebSocket 连接"""
        url = self._settings.HYPERLIQUID_WS_URL

        try:
            self._ws = await websockets.connect(url)
        except (ConnectionResetError, OSError, websockets.exceptions.InvalidMessage) as e:
            # TLS/TCP 握手失败，连接对象未完全建立，不需要关闭
            self._ws = None
            self._stats.is_connected = False
            logger.warning(f"Hyperliquid WebSocket 连接失败: {e}")
            return

        self._stats.is_connected = True
        self._last_message_time = time.time()
        logger.info(f"已连接到 Hyperliquid WebSocket: {url}")

        # 获取所有永续合约币种
        coins = await self._fetch_perp_coins()
        self._coins = set(coins)
        logger.info(f"获取到 {len(coins)} 个永续合约币种")

        # 订阅所有币种的 trades（带确认）
        await self._subscribe_all(coins)

    async def _subscribe_all(self, coins: List[str]) -> None:
        """订阅所有币种并等待确认"""
        self._track_subscriptions(coins)

        # 分批顺序发送，避免瞬时打满控制消息
        for index, coin in enumerate(coins, start=1):
            if not self._running or not self._ws:
                return
            await self._subscribe_trades(coin)
            if index % WS_SEND_CONCURRENCY_LIMIT == 0:
                await asyncio.sleep(0.1)

        # 等待订阅确认
        await self._wait_for_subscription_acks()

        # 补发未确认的订阅
        if self._pending_subscriptions:
            retry_coins = list(self._pending_subscriptions)
            logger.warning(f"部分 Hyperliquid 订阅未确认，准备补发: {len(retry_coins)} 个")
            for coin in retry_coins:
                if not self._running or not self._ws:
                    return
                await self._subscribe_trades(coin)
                await asyncio.sleep(0.05)
            await self._wait_for_subscription_acks()

        self._failed_subscriptions = set(self._pending_subscriptions)
        if self._failed_subscriptions:
            logger.warning(f"Hyperliquid 订阅仍有未确认币种: {len(self._failed_subscriptions)} 个")

        self._subscribed_coins.update(coins)
        self._stats.subscribed_coins = len(self._subscribed_coins)
        self._reconnect_index = 0

    async def _fetch_perp_coins(self) -> List[str]:
        """获取所有永续合约币种"""
        import aiohttp

        url = self._settings.HYPERLIQUID_INFO_URL
        body = {"type": "meta"}

        # 代理配置
        if self._settings.USE_PROXY and self._settings.HTTPS_PROXY:
            proxy = self._settings.HTTPS_PROXY
        else:
            proxy = None  # 直连

        timeout = aiohttp.ClientTimeout(total=30, connect=10)
        async with aiohttp.ClientSession(trust_env=False) as session:
            async with session.post(url, json=body, proxy=proxy, timeout=timeout) as resp:
                if resp.status != 200:
                    logger.error(f"获取币种列表失败: {resp.status}")
                    return []

                data = await resp.json()
                universe = data.get("universe", [])

                coins = []
                for item in universe:
                    name = item.get("name", "")
                    sz_decimals = item.get("szDecimals", 0)

                    # 跳过法币和特殊币种
                    if name.startswith("@") or sz_decimals >= 10000:
                        continue

                    coins.append(name)

                return coins

    async def _subscribe_trades(self, coin: str) -> None:
        """订阅单个币种的 trades"""
        if self._ws is None:
            return

        subscribe_msg = {"method": "subscribe", "subscription": {"type": "trades", "coin": coin}}

        await self._ws.send(json.dumps(subscribe_msg))
        logger.debug(f"订阅 {coin} trades")

    async def _handle_message(self, data: Any) -> None:
        """处理接收到的消息"""
        try:
            msg = json.loads(data) if isinstance(data, str) else data

            channel = msg.get("channel")
            msg_data = msg.get("data")

            # 处理订阅响应
            if channel == "subscriptionResponse":
                await self._handle_subscription_response(msg)
                return

            # 处理心跳响应
            if channel == "pong":
                self._last_message_time = time.time()
                logger.debug("收到心跳 pong")
                return

            if channel == "trades" and msg_data:
                trades = msg_data if isinstance(msg_data, list) else [msg_data]

                for trade in trades:
                    await self._process_trade(trade)

        except json.JSONDecodeError:
            logger.warning(f"JSON 解析失败: {data[:100]}")
        except Exception as e:
            logger.exception(f"处理消息异常: {e}")

    async def _process_trade(self, trade: Dict[str, Any]) -> None:
        """处理单个交易"""
        try:
            coin = trade.get("coin", "")
            side = trade.get("side", "")
            size = float(trade.get("sz", 0))
            price = float(trade.get("px", 0))
            tid = int(trade.get("tid", 0))
            hash_val = trade.get("hash", "")
            time_val = int(trade.get("time", 0))
            users = trade.get("users", [])

            if len(users) < 2:
                return

            # 更新统计
            self._stats.total_trades_received += 1
            self._stats.last_trade_time = time.time()

            # 判断是买方还是卖方
            buyer = users[0].lower()
            seller = users[1].lower()

            # 匹配 KOL 地址
            for address in [buyer, seller]:
                kol_id = self.get_kol_id_by_address(address)
                if kol_id is not None:
                    # users[0]=买方(做多), users[1]=卖方(做空)，与 taker/maker 无关
                    # 必须用 KOL 在 users 中的位置确定其实际方向，
                    # 不能用原始 side（side 代表 taker 方向，KOL 可能是 maker）
                    kol_side = "B" if address == buyer else "A"
                    event = KolTradeEvent(
                        type="kol_trade",
                        platform="hyperliquid",
                        kol_id=kol_id,
                        wallet=address,
                        coin=coin,
                        side=kol_side,
                        sz=str(size),
                        px=str(price),
                        value=str(size * price),
                        tid=tid,
                        hash=hash_val,
                        time=time_val,
                    )

                    await self._signal_publisher.publish_trade_signal(event)
                    logger.debug(
                        f"发布 HL KOL 交易信号: kol_id={kol_id}, wallet={address}, {kol_side} {size} {coin} @ {price}"
                    )
                    break

        except Exception as e:
            logger.exception(f"处理交易异常: {e}")

    async def _heartbeat_loop(self, interval: int = 30) -> None:
        """心跳循环"""
        while self._running:
            await asyncio.sleep(HEARTBEAT_INTERVAL)

            if not self._running:
                break

            if self._ws and self._ws.state.name == "OPEN":
                idle_seconds = time.time() - self._last_message_time
                if idle_seconds >= RECEIVE_TIMEOUT:
                    logger.warning(f"WebSocket 已空闲 {idle_seconds:.1f} 秒，准备重连")
                    await self._schedule_reconnect()
                    continue

                try:
                    await self._ws.send(json.dumps({"method": "ping"}))
                    self._stats.last_heartbeat_time = time.time()
                    logger.debug("发送心跳 ping")
                except Exception as e:
                    logger.warning(f"发送心跳失败: {e}")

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
            if self._ws and self._ws.state.name == "OPEN" and self._stats.is_connected:
                return

            self._is_reconnecting = True

        try:
            self._stats.reconnect_count += 1
            delay = self._get_reconnect_delay()

            logger.info(f"{delay:.1f}秒后重连 Hyperliquid... (第 {self._stats.reconnect_count} 次)")

            # 关闭旧连接
            if self._ws:
                try:
                    await self._ws.close()
                except Exception:
                    pass
                self._ws = None
                self._stats.is_connected = False

            await asyncio.sleep(delay)

            if not self._running:
                return

            if self._receive_task is None or self._receive_task.done():
                self._receive_task = asyncio.create_task(self._receive_loop())

            # 重新连接
            coins = await self._fetch_perp_coins()
            if not coins:
                coins = list(self._subscribed_coins) if self._subscribed_coins else []

            if coins:
                await self._connect_and_subscribe(coins)
                # 检查连接是否真的成功了
                if self._ws and self._ws.state.name == "OPEN":
                    self._stats.last_heartbeat_time = time.time()
                    self._last_message_time = time.time()
                    self._reconnect_index = 0
                    self._stats.is_connected = True
                    logger.info("Hyperliquid 重连成功")
                else:
                    self._stats.is_connected = False
                    logger.warning("Hyperliquid 连接未建立，继续调度下一次重连")
                    await self._schedule_reconnect()

                # 重连成功后，重启接收循环（旧的已退出）
                if self._ws and (self._receive_task is None or self._receive_task.done()):
                    self._receive_task = asyncio.create_task(self._receive_loop())
                    logger.info("HyperliquidMonitor 重启接收循环")
            else:
                logger.error("Hyperliquid 重连失败: 无币种可订阅")

        except Exception as e:
            logger.exception(f"Hyperliquid 重连失败: {e}")
            self._stats.is_connected = False
            # 重连失败，继续尝试
            await self._schedule_reconnect()
        finally:
            self._is_reconnecting = False

    async def _connect_and_subscribe(self, coins: List[str]) -> None:
        """连接并订阅"""
        url = self._settings.HYPERLIQUID_WS_URL
        try:
            self._ws = await websockets.connect(url, close_timeout=5)
        except (ConnectionResetError, OSError, websockets.exceptions.InvalidMessage) as e:
            # TLS/TCP 握手失败，连接对象未完全建立，不需要关闭
            self._ws = None
            self._stats.is_connected = False
            logger.warning(f"Hyperliquid WebSocket 连接失败: {e}")
            return
        self._stats.is_connected = True
        self._last_message_time = time.time()
        logger.info(f"已连接到 Hyperliquid WebSocket: {url}")

        self._track_subscriptions(coins)

        # 分批发送订阅
        for index, coin in enumerate(coins, start=1):
            if not self._running:
                return
            await self._subscribe_trades(coin)
            if index % WS_SEND_CONCURRENCY_LIMIT == 0:
                await asyncio.sleep(0.1)

        # 等待确认
        await self._wait_for_subscription_acks()

        # 补发
        if self._pending_subscriptions:
            for coin in list(self._pending_subscriptions):
                if not self._running:
                    return
                await self._subscribe_trades(coin)
                await asyncio.sleep(0.05)
            await self._wait_for_subscription_acks()

        self._failed_subscriptions = set(self._pending_subscriptions)
        if self._failed_subscriptions:
            logger.warning(f"Hyperliquid 订阅仍有未确认币种: {len(self._failed_subscriptions)} 个")

        self._subscribed_coins.update(coins)
        self._stats.subscribed_coins = len(self._subscribed_coins)
