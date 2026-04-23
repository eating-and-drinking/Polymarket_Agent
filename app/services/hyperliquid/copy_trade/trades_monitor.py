"""Follow 系统 - Trades WebSocket 监控器"""
import asyncio
import json
import random
import time
from typing import Dict, List, Set, Optional, Callable, Any
from dataclasses import dataclass

import aiohttp

from app.utils.logger import setup_logger

logger = setup_logger(__name__)

WS_URL = "wss://api.hyperliquid.xyz/ws"
INFO_URL = "https://api.hyperliquid.xyz/info"

RECONNECT_DELAYS = [5, 10, 20, 40, 60]

HEARTBEAT_INTERVAL = 30
RECEIVE_TIMEOUT = 75
SUBSCRIPTION_ACK_TIMEOUT = 15

# WebSocket 并发限制，避免服务器限流
WS_SEND_CONCURRENCY_LIMIT = 10


@dataclass
class TradesMonitorStats:
    is_running: bool = False
    is_connected: bool = False
    subscribed_coins: int = 0
    total_trades_received: int = 0
    reconnect_count: int = 0
    last_trade_time: float = 0
    start_time: float = 0
    last_heartbeat_time: float = 0
    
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


class TradesMonitor:
    """Trades WebSocket 监控器 - 订阅所有永续合约币种的 trades

    注意（stale-open 重连限制）:
    本类只负责连接层面的重连（网络断开、超时、订阅失败等），
    不负责业务层的 stale-open 持仓检测与重连。

    stale-open 场景：
    - 数据库中记录了某笔 HLOrder/HLCopyPosition（status=open），
      但交易所侧该仓位实际已被平掉（如手动平仓、强平、跨账户对冲等），
      此时 WS 层收不到任何通知，无法感知不一致。

    解决方案：
    stale-open 对账必须在业务对账层（FollowMaster 或独立定时任务）补充：
    定期查询 HL 交易所实际持仓（/info 或 /accountSummary），
    与本地 HLOrder/HLCopyPosition 比对，
    发现数据库有记录但交易所已无仓位时，触发重建持仓或标记异常。
    详见 follow_master.py 的 _stale_open_reconciliation_loop TODO。
    """
    
    def __init__(self):
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._is_running = False
        self._lock = asyncio.Lock()
        
        self._subscribed_coins: Set[str] = set()
        
        self._callbacks: List[Callable[[Dict], Any]] = []
        
        self._receive_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        
        self._stats = TradesMonitorStats()
        
        self._reconnect_index = 0
        self._reconnect_lock = asyncio.Lock()
        self._is_reconnecting = False
        self._pending_subscriptions: Set[str] = set()
        self._confirmed_subscriptions: Set[str] = set()
        self._failed_subscriptions: Set[str] = set()
        self._last_message_time: float = 0
    
    async def start(self):
        async with self._lock:
            if self._is_running:
                logger.warning("TradesMonitor 已在运行中")
                return

            self._is_running = True
            self._stats.is_running = True
            self._stats.start_time = time.time()
            self._last_message_time = time.time()

            self._session = self._create_session()

            coins = await self._fetch_perp_coins()
            if not coins:
                logger.error("无法获取永续合约币种列表")
                # 继续启动，后台会重连
            else:
                try:
                    await self._connect_and_subscribe(coins)
                except Exception as e:
                    logger.warning(f"WebSocket 初始连接失败，将自动重连: {e}")
                    # 继续启动，后台会重连

            self._receive_task = asyncio.create_task(self._receive_loop())

            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
    
    async def stop(self):
        async with self._lock:
            if not self._is_running:
                return
            
            self._is_running = False
            self._stats.is_running = False
            
            for task in [self._receive_task, self._heartbeat_task]:
                if task:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
            
            if self._ws and not self._ws.closed:
                await self._ws.close()
            
            if self._session and not self._session.closed:
                await self._session.close()
            
            self._ws = None
            self._session = None
            self._receive_task = None
            self._heartbeat_task = None
            self._subscribed_coins.clear()
            self._stats.is_connected = False
            
            logger.debug("TradesMonitor 已停止")
    
    def add_callback(self, callback: Callable[[Dict], Any]):
        if callback not in self._callbacks:
            self._callbacks.append(callback)
    
    def remove_callback(self, callback: Callable[[Dict], Any]):
        if callback in self._callbacks:
            self._callbacks.remove(callback)
    
    def get_stats(self) -> Dict[str, Any]:
        return self._stats.to_dict()

    def _create_session(self) -> aiohttp.ClientSession:
        timeout = aiohttp.ClientTimeout(total=30, connect=10, sock_connect=10, sock_read=RECEIVE_TIMEOUT)
        connector = aiohttp.TCPConnector(
            limit=20,
            limit_per_host=10,
            ttl_dns_cache=300,
            enable_cleanup_closed=True,
        )
        return aiohttp.ClientSession(timeout=timeout, connector=connector)

    async def _ensure_session(self):
        if self._session is None or self._session.closed:
            self._session = self._create_session()

    async def _reset_connection(self, rebuild_session: bool = False):
        if self._ws and not self._ws.closed:
            await self._ws.close()
        self._ws = None
        self._stats.is_connected = False

        if rebuild_session and self._session and not self._session.closed:
            await self._session.close()
            self._session = self._create_session()

    def _get_reconnect_delay(self) -> float:
        base_delay = RECONNECT_DELAYS[min(self._reconnect_index, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_index = min(self._reconnect_index + 1, len(RECONNECT_DELAYS) - 1)
        return base_delay * random.uniform(0.8, 1.2)

    def _track_subscriptions(self, coins: List[str]):
        self._pending_subscriptions = set(coins)
        self._confirmed_subscriptions.clear()
        self._failed_subscriptions.clear()

    async def _wait_for_subscription_acks(self):
        deadline = time.time() + SUBSCRIPTION_ACK_TIMEOUT
        while self._pending_subscriptions and time.time() < deadline and self._is_running:
            if not self._ws or self._ws.closed:
                break

            timeout = max(0.1, min(1.0, deadline - time.time()))
            try:
                msg = await asyncio.wait_for(self._ws.receive(), timeout=timeout)
            except asyncio.TimeoutError:
                continue

            if msg.type == aiohttp.WSMsgType.TEXT:
                self._last_message_time = time.time()
                await self._handle_message(msg.data)
            elif msg.type == aiohttp.WSMsgType.CLOSED:
                logger.warning("等待订阅 ACK 时 WebSocket 已关闭")
                self._stats.is_connected = False
                break
            elif msg.type == aiohttp.WSMsgType.ERROR:
                logger.error(f"等待订阅 ACK 时 WebSocket 异常: {self._ws.exception()}", exception=self._ws.exception())
                self._stats.is_connected = False
                break

    @staticmethod
    def _extract_subscription_coin(msg_data: Any) -> Optional[str]:
        if not isinstance(msg_data, dict):
            return None

        subscription = msg_data.get("subscription")
        if not isinstance(subscription, dict):
            return None

        if subscription.get("type") != "trades":
            return None

        return subscription.get("coin")
    
    async def _fetch_perp_coins(self) -> List[str]:
        try:
            await self._ensure_session()
            async with self._session.post(
                INFO_URL,
                json={"type": "meta"},
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status != 200:
                    logger.error(f"获取币种列表失败: {resp.status}")
                    return []
                
                data = await resp.json()
                universe = data.get("universe", [])
                
                perp_coins = []
                for item in universe:
                    name = item.get("name", "")
                    sz_decimals = item.get("szDecimals", 0)
                    
                    if name.startswith("@") or sz_decimals >= 10000:
                        continue
                    
                    perp_coins.append(name)
                
                return perp_coins
                
        except Exception as e:
            logger.error(f"获取币种列表异常: {type(e).__name__}: {str(e) or 'Unknown error'}")
            return []
    
    async def _connect_and_subscribe(self, coins: List[str]):
        try:
            await self._ensure_session()
            self._ws = await self._session.ws_connect(
                WS_URL,
                timeout=aiohttp.ClientTimeout(total=30)
            )

            self._stats.is_connected = True
            self._last_message_time = time.time()
            self._track_subscriptions(coins)

            # 分批顺序发送，避免重连后瞬时打满控制消息
            for index, coin in enumerate(coins, start=1):
                subscribe_msg = {
                    "method": "subscribe",
                    "subscription": {
                        "type": "trades",
                        "coin": coin
                    }
                }
                await self._ws.send_json(subscribe_msg)
                if index % WS_SEND_CONCURRENCY_LIMIT == 0:
                    await asyncio.sleep(0.1)

            await self._wait_for_subscription_acks()

            if self._pending_subscriptions:
                retry_coins = list(self._pending_subscriptions)
                logger.warning(f"部分 Hyperliquid 订阅未确认，准备补发: {len(retry_coins)} 个")
                for coin in retry_coins:
                    await self._ws.send_json({
                        "method": "subscribe",
                        "subscription": {
                            "type": "trades",
                            "coin": coin
                        }
                    })
                    await asyncio.sleep(0.05)
                await self._wait_for_subscription_acks()

            self._failed_subscriptions = set(self._pending_subscriptions)
            if self._failed_subscriptions:
                logger.warning(f"Hyperliquid 订阅仍有未确认币种: {len(self._failed_subscriptions)} 个")

            self._subscribed_coins.update(coins)

            self._stats.subscribed_coins = len(self._subscribed_coins)

            self._reconnect_index = 0

        except Exception as e:
            logger.exception(f"Hyperliquid WebSocket 连接失败: {e}")
            self._stats.is_connected = False
            raise
    
    async def _receive_loop(self):
        while self._is_running:
            try:
                if not self._ws or self._ws.closed:
                    await self._reconnect()
                    continue
                
                msg = await asyncio.wait_for(
                    self._ws.receive(),
                    timeout=RECEIVE_TIMEOUT
                )
                
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._last_message_time = time.time()
                    await self._handle_message(msg.data)
                    
                elif msg.type == aiohttp.WSMsgType.CLOSED:
                    logger.warning("WebSocket 连接关闭")
                    self._stats.is_connected = False
                    await self._reconnect()
                    
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error(f"WebSocket 错误: {self._ws.exception()}", exception=self._ws.exception())
                    self._stats.is_connected = False
                    await self._reconnect()
                    
            except asyncio.TimeoutError:
                logger.warning("WebSocket 接收超时，尝试重连")
                await self._reconnect()
                
            except asyncio.CancelledError:
                break
                
            except Exception as e:
                logger.exception(f"接收消息异常: {e}")
                await asyncio.sleep(1)
    
    async def _handle_message(self, data: str):
        try:
            msg = json.loads(data)
            
            channel = msg.get("channel")
            msg_data = msg.get("data")
            
            if channel == "pong":
                self._last_message_time = time.time()
                logger.debug("收到心跳 pong")
                return

            if channel == "subscriptionResponse":
                coin = self._extract_subscription_coin(msg_data)
                if coin:
                    self._pending_subscriptions.discard(coin)
                    self._confirmed_subscriptions.add(coin)
                return
            
            if channel == "trades" and msg_data:
                trades = msg_data if isinstance(msg_data, list) else [msg_data]

                for trade in trades:
                    self._stats.total_trades_received += 1
                    self._stats.last_trade_time = time.time()

                    # 并发执行所有回调
                    if self._callbacks:
                        semaphore = asyncio.Semaphore(WS_SEND_CONCURRENCY_LIMIT)

                        async def safe_callback(cb):
                            async with semaphore:
                                try:
                                    result = cb(trade)
                                    if asyncio.iscoroutine(result):
                                        await result
                                except Exception as e:
                                    logger.exception(f"回调执行失败: {e}")

                        await asyncio.gather(*(safe_callback(cb) for cb in self._callbacks))
            
            elif channel == "subscriptionResponse":
                pass
                
        except json.JSONDecodeError:
            logger.warning(f"JSON 解析失败: {data[:100]}")
        except Exception as e:
            logger.exception(f"处理消息异常: {e}")
    
    async def _heartbeat_loop(self):
        while self._is_running:
            try:
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                
                if self._ws and not self._ws.closed:
                    idle_seconds = time.time() - self._last_message_time
                    if idle_seconds >= RECEIVE_TIMEOUT:
                        logger.warning(f"WebSocket 已空闲 {idle_seconds:.1f} 秒，准备重连")
                        await self._reconnect()
                        continue

                    ping_msg = {"method": "ping"}
                    await self._ws.send_json(ping_msg)
                    self._stats.last_heartbeat_time = time.time()
                    logger.debug("发送心跳 ping")
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"心跳发送失败: {e}")
    
    async def _reconnect(self):
        if not self._is_running:
            return

        async with self._reconnect_lock:
            if not self._is_running:
                return

            if self._is_reconnecting:
                return

            if self._ws and not self._ws.closed and self._stats.is_connected:
                return

            self._is_reconnecting = True

            try:
                self._stats.reconnect_count += 1
                delay = self._get_reconnect_delay()

                logger.info(f"{delay:.1f}秒后重连 Hyperliquid... (第 {self._stats.reconnect_count} 次)")
                await self._reset_connection(rebuild_session=True)
                await asyncio.sleep(delay)

                coins = await self._fetch_perp_coins()
                if not coins:
                    coins = list(self._subscribed_coins) if self._subscribed_coins else []

                if coins:
                    await self._connect_and_subscribe(coins)
                    self._stats.last_heartbeat_time = time.time()
                    self._last_message_time = time.time()
                    self._reconnect_index = 0
                    logger.info("Hyperliquid 重连成功")
                else:
                    logger.error("Hyperliquid 重连失败: 无币种可订阅")

            except Exception as e:
                logger.exception(f"Hyperliquid 重连失败: {e}")
                self._stats.is_connected = False
            finally:
                self._is_reconnecting = False


_trades_monitor: Optional[TradesMonitor] = None


def get_trades_monitor() -> TradesMonitor:
    """获取 TradesMonitor 单例"""
    global _trades_monitor
    if _trades_monitor is None:
        _trades_monitor = TradesMonitor()
    return _trades_monitor
