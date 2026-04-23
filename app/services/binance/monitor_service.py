"""币安用户数据监控服务

用于监控用户的实时交易数据，包括：
- 订单更新 (ORDER_TRADE_UPDATE)
- 账户余额/持仓更新 (ACCOUNT_UPDATE)
- listenKey 过期处理

架构设计：
- 分层架构：Source Layer（连接管理） → Transport Layer（队列） → Output Layer（回调）
- 参考 Hyperliquid copy_trade 架构，保持一致性
"""

import asyncio
import json
import random
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, Optional, Set

import httpx
import websockets
from sqlalchemy import select
from websockets.asyncio.connection import Connection

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import BinanceKolAccount
from app.services.binance.monitor_errors import (
    BinanceMonitorErrorType,
    get_error_category,
    parse_exception_error,
    should_stop_monitoring,
)
from app.services.kol.monitor_base import BaseMonitorService
from app.services.shared.kol_distributed_lock import KolDistributedLock
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

# 修复 websockets 库的 bug：connection_lost 可能在 connection_made 之前被调用
_original_connection_lost = Connection.connection_lost


def _fixed_connection_lost(self, exc):
    if hasattr(self, "recv_messages"):
        _original_connection_lost(self, exc)
    else:
        self.protocol.receive_eof()


Connection.connection_lost = _fixed_connection_lost


logger = setup_logger(__name__)


class UserConnectionState(Enum):
    """用户连接状态"""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


class BinanceEventType(Enum):
    """币安用户数据流事件类型"""

    ORDER_TRADE_UPDATE = "ORDER_TRADE_UPDATE"
    ACCOUNT_UPDATE = "ACCOUNT_UPDATE"
    LISTEN_KEY_EXPIRED = "listenKeyExpired"
    MARGIN_CALL = "MARGIN_CALL"
    STRATEGY_UPDATE = "STRATEGY_UPDATE"
    GRID_UPDATE = "GRID_UPDATE"
    ALGO_ORDER_UPDATE = "ALGO_ORDER_UPDATE"


class BinanceMonitorError(Exception):
    """监控服务异常"""

    pass


class ConnectionError(BinanceMonitorError):
    """连接错误"""

    pass


class ListenKeyExpiredError(BinanceMonitorError):
    """listenKey 过期错误"""

    pass


class UserConnection:
    """单个用户的连接管理"""

    def __init__(
        self,
        user_id: str,
        api_key: str,
        event_callback: Callable[[Dict], Any],
        kol_account_id: Optional[int] = None,
        is_testnet: bool = False,
        account_type: str = "futures",  # futures 或 spot
    ):
        self.user_id = user_id
        self.api_key = api_key
        self.event_callback = event_callback
        self.kol_account_id = kol_account_id  # KOL 账户 ID（用于熔断器）
        self.is_testnet = is_testnet
        self.account_type = account_type

        # 根据账户类型选择正确的 URL
        if is_testnet:
            if account_type == "spot":
                self.ws_url = settings.BINANCE_MONITOR_SPOT_WS_TESTNET_URL
                self.rest_url = settings.BINANCE_MONITOR_SPOT_REST_TESTNET_URL
            else:
                self.ws_url = settings.BINANCE_MONITOR_WS_TESTNET_URL
                self.rest_url = settings.BINANCE_MONITOR_REST_TESTNET_URL
        else:
            if account_type == "spot":
                self.ws_url = settings.BINANCE_MONITOR_SPOT_WS_URL
                self.rest_url = settings.BINANCE_MONITOR_SPOT_REST_URL
            else:
                self.ws_url = settings.BINANCE_MONITOR_WS_URL
                self.rest_url = settings.BINANCE_MONITOR_REST_URL

        self.listen_key_validity = settings.BINANCE_MONITOR_LISTENKEY_VALIDITY
        self.heartbeat_interval = settings.BINANCE_MONITOR_HEARTBEAT_INTERVAL
        self.pong_timeout = settings.BINANCE_MONITOR_PONG_TIMEOUT
        self.ping_interval = settings.BINANCE_MONITOR_PING_INTERVAL
        self.reconnect_delays = [int(d) for d in settings.BINANCE_MONITOR_RECONNECT_DELAYS.split(",")]

        # 熔断器 - 延迟导入以避免循环导入
        self._circuit_breaker = None

        self.state = UserConnectionState.DISCONNECTED
        self.listen_key: Optional[str] = None
        self.websocket = None
        self.last_pong_time = 0
        self.last_heartbeat_send = 0
        self.reconnect_index = 0
        self.listen_key_renew_task: Optional[asyncio.Task] = None
        self.heartbeat_task: Optional[asyncio.Task] = None
        self.receive_task: Optional[asyncio.Task] = None
        self._running = False
        self._reconnect_lock = asyncio.Lock()
        self._is_reconnecting = False

        self.stats = {
            "events_received": 0,
            "reconnect_count": 0,
            "error_count": 0,
            "last_event_time": None,
            "last_error_type": None,
        }

    @property
    def is_connected(self) -> bool:
        return self.state == UserConnectionState.CONNECTED

    def _get_circuit_breaker(self):
        """获取熔断器（延迟导入以避免循环导入）"""
        if self._circuit_breaker is None:
            from app.services.binance.binance_circuit_breaker import get_binance_circuit_breaker

            self._circuit_breaker = get_binance_circuit_breaker()
        return self._circuit_breaker

    def _get_error_type(self, error: Exception) -> BinanceMonitorErrorType:
        """从异常中解析错误类型"""
        return parse_exception_error(error)

    def _is_non_recoverable_error(self, error: Exception) -> bool:
        """判断是否为不可恢复错误"""
        error_type = self._get_error_type(error)
        return should_stop_monitoring(error_type)

    def _get_reconnect_delay(self) -> float:
        """在现有退避配置上增加随机抖动，避免多连接同频重连。"""
        base_delay = self.reconnect_delays[self.reconnect_index]
        jittered_delay = base_delay * random.uniform(0.8, 1.2)
        max_delay = max(self.reconnect_delays) if self.reconnect_delays else base_delay
        return round(min(jittered_delay, max_delay), 1)

    def _log_connection_error(self, prefix: str, error: Exception, extra_context: str = ""):
        """区分常见网络异常，便于判断连接失败类型。"""
        suffix = f" | {extra_context}" if extra_context else ""
        if isinstance(error, asyncio.TimeoutError):
            logger.warning(f"[{self.user_id}] {prefix}: 连接超时{suffix}")
        elif isinstance(error, ConnectionRefusedError):
            logger.warning(f"[{self.user_id}] {prefix}: TCP 连接被拒绝{suffix}")
        elif isinstance(error, websockets.exceptions.ConnectionClosed):
            logger.warning(f"[{self.user_id}] {prefix}: 连接关闭 {error}{suffix}")
        elif isinstance(error, OSError):
            logger.warning(f"[{self.user_id}] {prefix}: 网络异常 {type(error).__name__}: {error}{suffix}")
        else:
            logger.exception(f"[{self.user_id}] {prefix}: {error}{suffix}")

    async def start(self):
        """启动用户连接"""
        if self._running:
            return

        self._running = True
        self.state = UserConnectionState.CONNECTING

        try:
            # 1. 创建 listenKey
            self.listen_key = await self._create_listen_key()
            logger.info(f"[{self.user_id}] listenKey创建成功")

            # 2. 连接 WebSocket
            await self._connect()

            # 3. 启动后台任务
            self.listen_key_renew_task = asyncio.create_task(self._listen_key_renew_loop())
            self.heartbeat_task = asyncio.create_task(self._heartbeat_loop())

            self.state = UserConnectionState.CONNECTED
            self.stats["last_error_type"] = None
            logger.info(f"[{self.user_id}] 用户监控已启动")

        except Exception as e:
            self.state = UserConnectionState.ERROR
            self.stats["error_count"] += 1
            error_type = self._get_error_type(e)
            self.stats["last_error_type"] = error_type.value
            category = get_error_category(error_type)

            logger.exception(
                f"[{self.user_id}] 启动失败: {e} | "
                f"错误类型: {error_type.value}, 类别: {category.value}"
            )

            await self.stop()
            raise

    async def stop(self):
        """停止用户连接"""
        self._running = False
        self.state = UserConnectionState.DISCONNECTED

        # 取消后台任务
        for task in [self.listen_key_renew_task, self.heartbeat_task, self.receive_task]:
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        # 关闭 WebSocket
        if self.websocket:
            try:
                await self.websocket.close()
            except Exception:
                pass
            self.websocket = None

        # 删除 listenKey
        if self.listen_key:
            try:
                await self._close_listen_key()
            except Exception:
                pass
            self.listen_key = None

        logger.info(f"[{self.user_id}] 用户监控已停止")

    async def _create_listen_key(self) -> str:
        """创建 listenKey (异步方式)"""
        # 根据账户类型选择正确的 listenKey API 路径
        if self.account_type == "spot":
            listen_key_path = "/api/v3/listenKey"
        else:
            listen_key_path = "/fapi/v1/listenKey"

        url = f"{self.rest_url}{listen_key_path}"
        headers = {"X-MBX-APIKEY": self.api_key}

        try:
            # 使用 trust_env=False 和 proxy=None 确保不走代理
            async with httpx.AsyncClient(timeout=35.0, trust_env=False, proxy=None) as client:
                resp = await client.post(url, headers=headers)
                if resp.status_code != 200:
                    raise ConnectionError(f"创建listenKey失败: {resp.status_code}")
                return resp.json()["listenKey"]
        except httpx.ConnectTimeout:
            err_msg = "连接币安 API 超时，请检查网络连接"
            logger.error(f"[{self.user_id}] {err_msg}")
            raise ConnectionError(err_msg)
        except httpx.ConnectError as e:
            err_msg = f"连接币安 API 失败: {str(e)}"
            logger.error(f"[{self.user_id}] {err_msg}")
            raise ConnectionError(err_msg)
        except Exception as e:
            err_msg = f"创建 listenKey 失败: {type(e).__name__}: {str(e)}"
            logger.error(f"[{self.user_id}] {err_msg}")
            raise ConnectionError(err_msg)

    async def _keep_alive_listen_key(self):
        """续期 listenKey (异步方式)"""
        if not self.listen_key:
            return

        # 根据账户类型选择正确的 listenKey API 路径
        if self.account_type == "spot":
            listen_key_path = "/api/v3/listenKey"
        else:
            listen_key_path = "/fapi/v1/listenKey"

        url = f"{self.rest_url}{listen_key_path}?listenKey={self.listen_key}"
        headers = {"X-MBX-APIKEY": self.api_key}

        try:
            async with httpx.AsyncClient(timeout=30.0, trust_env=False, proxy=None) as client:
                resp = await client.put(url, headers=headers)
                if resp.status_code == 200:
                    logger.debug(f"[{self.user_id}] listenKey续期成功")
                else:
                    logger.warning(f"[{self.user_id}] listenKey续期失败: {resp.status_code}")
        except Exception as e:
            logger.warning(f"[{self.user_id}] listenKey续期异常: {e}")

    async def _close_listen_key(self):
        """关闭 listenKey (异步方式)"""
        if not self.listen_key:
            return

        # 根据账户类型选择正确的 listenKey API 路径
        if self.account_type == "spot":
            listen_key_path = "/api/v3/listenKey"
        else:
            listen_key_path = "/fapi/v1/listenKey"

        url = f"{self.rest_url}{listen_key_path}?listenKey={self.listen_key}"
        headers = {"X-MBX-APIKEY": self.api_key}

        try:
            async with httpx.AsyncClient(timeout=30.0, trust_env=False, proxy=None) as client:
                resp = await client.delete(url, headers=headers)
                if resp.status_code == 200:
                    logger.debug(f"[{self.user_id}] listenKey已关闭")
        except Exception as e:
            logger.warning(f"[{self.user_id}] 关闭listenKey异常: {e}")

    async def _connect(self):
        """连接 WebSocket"""
        url = f"{self.ws_url}/{self.listen_key}"

        # 设置 ping_interval 让库自动处理 ping/pong
        # 库会自动：1. 每60秒发送ping 2. 自动回复服务器的ping
        # 这样连接就不会因为超时而被关闭
        self.websocket = await websockets.connect(
            url,
            ping_interval=60,  # 每60秒发送ping，保持连接活跃
            ping_timeout=30,  # 等待pong的超时时间
            close_timeout=30,
        )

        # 重置心跳计时器
        self.last_pong_time = time.time()

        # 启动接收任务
        self.receive_task = asyncio.create_task(self._receive_loop())
        logger.debug(f"[{self.user_id}] WebSocket已连接")

    async def _receive_loop(self):
        """接收消息循环"""
        try:
            ws = self.websocket  # type: ignore[assignment]
            assert ws is not None, "WebSocket not initialized"
            logger.info(f"[{self.user_id}] 开始接收消息...")
            async for message in ws:
                # 不打印所有事件，由 _handle_message 只打印成交订单
                try:
                    data = json.loads(message)
                    await self._handle_message(data)
                except json.JSONDecodeError:
                    logger.warning(f"[{self.user_id}] 收到无效JSON: {message}")
                except Exception as e:
                    logger.exception(f"[{self.user_id}] 处理消息异常: {e}")
                    self.stats["error_count"] += 1

        except websockets.exceptions.ConnectionClosed as e:
            self._log_connection_error("连接关闭", e)
            if self._running:
                await self._reconnect()
        except Exception as e:
            self._log_connection_error("接收异常", e)
            if self._running:
                await self._reconnect()

    async def _handle_message(self, data: Dict):
        """处理消息"""
        event_type = data.get("e", "unknown")

        # 更新统计
        self.stats["events_received"] += 1
        self.stats["last_event_time"] = time.time()
        self.last_pong_time = time.time()

        # 只处理关键事件类型
        if event_type == BinanceEventType.LISTEN_KEY_EXPIRED.value:
            logger.info(f"[{self.user_id}] listenKey已过期，需要重建连接")
            await self._handle_listen_key_expired(data)
        elif event_type == "ORDER_TRADE_UPDATE":
            order_data = data.get("o", {})
            order_status = order_data.get("X", "")

            # 只打印成交订单
            if order_status == "FILLED":
                symbol = order_data.get("s", "")
                side = order_data.get("S", "")
                logger.info(f"[{self.user_id}] 订单成交: {symbol} {side}")

                # 只在成交时回调
                data["_user_id"] = self.user_id
                data["_receive_time"] = time.time()
                result = self.event_callback(data)
                if asyncio.iscoroutine(result):
                    await result
        elif event_type == "ACCOUNT_UPDATE":
            # 账户更新事件需要回调以同步余额和持仓
            data["_user_id"] = self.user_id
            data["_receive_time"] = time.time()
            result = self.event_callback(data)
            if asyncio.iscoroutine(result):
                await result
        else:
            pass

    async def _send_pong(self):
        """发送 pong 回复"""
        ws = self.websocket
        if ws and getattr(ws, "open", False):
            try:
                await ws.send('{"pong": ""}')
                self.last_pong_time = time.time()
                logger.debug(f"[{self.user_id}] 发送pong")
            except Exception as e:
                logger.warning(f"[{self.user_id}] 发送pong失败: {e}")

    async def _handle_listen_key_expired(self, data: Dict):
        """处理 listenKey 过期"""
        self.listen_key = None
        await self.stop()
        raise ListenKeyExpiredError(f"listenKey过期: {data.get('listenKey')}")

    async def _heartbeat_loop(self):
        """心跳检测循环 - 依赖 websockets 库自动处理 ping/pong

        注意：websockets 库会自动处理 WebSocket 层的 ping/pong。
        如果连接断开，会在 _receive_loop 中触发 ConnectionClosed 异常并重连。
        这里只做简单的日志记录，不做实际的心跳检测。
        """
        while self._running:
            try:
                # 每 5 分钟打印一次心跳日志
                await asyncio.sleep(300)

                if not self._running:
                    break

                # 检查连接是否还活着
                if self.websocket and self.websocket.state.name == "OPEN":
                    logger.debug(f"[{self.user_id}] 心跳: 连接正常")
                else:
                    logger.warning(f"[{self.user_id}] 心跳: 连接已断开，准备重连")
                    await self._reconnect()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"[{self.user_id}] 心跳异常: {e}")

    async def _listen_key_renew_loop(self):
        """listenKey 续期循环（每50分钟续期一次，确保持续有效）"""
        renew_interval = self.listen_key_validity - 600  # 50分钟

        while self._running:
            try:
                await asyncio.sleep(renew_interval)

                if not self._running:
                    break

                await self._keep_alive_listen_key()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"[{self.user_id}] listenKey续期异常: {e}")

    async def _reconnect(self):
        """重连逻辑（带错误分类和熔断器）"""
        async with self._reconnect_lock:
            if not self._running:
                return
            if self._is_reconnecting:
                logger.debug(f"[{self.user_id}] 重连进行中，跳过重复重连请求")
                return
            if self.websocket and self.websocket.state.name == "OPEN" and self.state == UserConnectionState.CONNECTED:
                logger.debug(f"[{self.user_id}] 连接已恢复，跳过重复重连")
                return

            self._is_reconnecting = True
            try:
                self.state = UserConnectionState.RECONNECTING
                self.reconnect_index = min(self.reconnect_index + 1, len(self.reconnect_delays) - 1)
                self.stats["reconnect_count"] += 1

                delay = self._get_reconnect_delay()
                logger.info(f"[{self.user_id}] {delay}秒后重连...")

                # 检查熔断器状态
                if self.kol_account_id and await self._get_circuit_breaker().is_open(self.kol_account_id):
                    logger.warning(f"[{self.user_id}] 熔断器已打开，停止重试")
                    self.state = UserConnectionState.ERROR
                    await self.stop()
                    return

                # 关闭旧连接
                if self.websocket:
                    try:
                        await self.websocket.close()
                    except Exception:
                        pass
                    self.websocket = None

                await asyncio.sleep(delay)

                # 重置 listenKey
                self.listen_key = None

                # 重新连接
                try:
                    self.listen_key = await self._create_listen_key()
                    await self._connect()
                    self.state = UserConnectionState.CONNECTED
                    self.reconnect_index = 0  # 重置重连计数
                    self.stats["last_error_type"] = None

                    # 成功，重置熔断器
                    if self.kol_account_id:
                        await self._get_circuit_breaker().record_success(self.kol_account_id)

                    # 重置心跳计时器（关键！否则会误判超时）
                    self.last_pong_time = time.time()

                    logger.info(f"[{self.user_id}] 重连成功")

                except Exception as e:
                    error_type = self._get_error_type(e)
                    self.stats["error_count"] += 1
                    self.stats["last_error_type"] = error_type.value
                    category = get_error_category(error_type)

                    self._log_connection_error(
                        "重连失败",
                        e,
                        extra_context=f"错误类型: {error_type.value}, 类别: {category.value}"
                    )

                    # 检查是否应该触发熔断器
                    if self.kol_account_id:
                        async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                            triggered = await self._get_circuit_breaker().record_failure(
                                self.kol_account_id, error_type.value, session
                            )

                        if triggered:
                            logger.error(f"[{self.user_id}] 熔断器已触发，停止监控")
                            self.state = UserConnectionState.ERROR
                            await self.stop()
                            return

                    # 判断是否为不可恢复错误（如果没有触发熔断器）
                    if should_stop_monitoring(error_type):
                        logger.error(f"[{self.user_id}] 不可恢复错误，停止监控")
                        self.state = UserConnectionState.ERROR
                        await self.stop()
                    else:
                        self.state = UserConnectionState.ERROR
            finally:
                self._is_reconnecting = False

    def get_stats(self) -> Dict:
        """获取统计信息"""
        return {
            "user_id": self.user_id,
            "state": self.state.value,
            "events_received": self.stats["events_received"],
            "reconnect_count": self.stats["reconnect_count"],
            "error_count": self.stats["error_count"],
            "last_event_time": self.stats["last_event_time"],
            "last_error_type": self.stats.get("last_error_type"),
            "listen_key": self.listen_key[:10] + "..." if self.listen_key else None,
        }


class BinanceUserMonitor(BaseMonitorService):
    """币安用户数据监控管理器

    职责：
    1. 管理多个用户的连接
    2. 接收并分发用户数据流事件
    3. 提供回调机制供上层消费事件
    """

    TYPE_CHECKING = False  # 避免循环导入

    def __init__(self):
        self._connections: Dict[str, UserConnection] = {}  # user_id -> UserConnection
        self._kol_account_ids: Set[int] = set()  # 监控中的 KOL 账户 ID
        self._callbacks: Set[Callable[[Dict], Any]] = set()
        self._queue = None  # Optional[AsyncMessageQueue]，延迟初始化
        self._running = False
        self.distributed_lock: Optional[Any] = None  # 分布式锁

    @property
    def platform(self) -> str:
        return "binance"

    async def _update_kol_error_status(
        self, kol_account_id: int, error_type: BinanceMonitorErrorType, error_message: str, error_count: int = 0
    ):
        """更新 KOL 账户的错误状态到数据库"""
        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                result = await session.execute(select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id))
                kol_account = result.scalar_one_or_none()

                if kol_account:
                    kol_account.monitor_status = "error"
                    kol_account.error_message = error_message
                    kol_account.last_error_at = datetime.now(timezone.utc)
                    kol_account.last_error_type = error_type.value
                    kol_account.consecutive_errors = error_count

                    await session.commit()
                    logger.debug(f"[kol_{kol_account_id}] 错误状态已更新: {error_type.value}")

        except Exception as e:
            logger.exception(f"[kol_{kol_account_id}] 更新错误状态失败: {e}")

    async def _reset_kol_error_status(self, kol_account_id: int):
        """重置 KOL 账户的错误状态（成功时调用）"""
        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                result = await session.execute(select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id))
                kol_account = result.scalar_one_or_none()

                if kol_account:
                    kol_account.consecutive_errors = 0
                    kol_account.last_error_type = None
                    kol_account.last_error_at = None
                    kol_account.error_message = None

                    await session.commit()

        except Exception as e:
            logger.exception(f"[kol_{kol_account_id}] 重置错误状态失败: {e}")

    async def initialize(self):
        """初始化监控服务"""
        # 延迟导入以避免循环导入
        from app.services.hyperliquid.copy_trade.async_message_queue import AsyncMessageQueue

        # 创建异步消息队列（参考 Hyperliquid 架构）
        self._queue = AsyncMessageQueue(
            handler=self._process_queue_message, queue_size=10000, worker_count=5, name="binance_monitor"
        )
        await self._queue.start()
        logger.debug("币安用户监控服务初始化完成")

    async def close(self):
        """关闭监控服务"""
        self._running = False

        # 停止所有用户连接
        for user_id in list(self._connections.keys()):
            await self.remove_user(user_id)

        # 停止队列
        if self._queue:
            await self.stop()

        logger.info("币安用户监控服务已关闭")

    def add_callback(self, callback: Callable[[Dict], Any]):
        """添加事件回调"""
        if callback not in self._callbacks:
            self._callbacks.add(callback)
            logger.debug(f"添加回调函数: {callback.__name__}")

    def remove_callback(self, callback: Callable[[Dict], Any]):
        """移除事件回调"""
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    async def add_user(
        self,
        user_id: str,
        api_key: str,
        kol_account_id: Optional[int] = None,
        is_testnet: bool = False,
        account_type: str = "futures",
    ):
        """添加用户监控

        Args:
            user_id: 用户标识
            api_key: API Key
            kol_account_id: KOL 账户 ID（用于熔断器）
            is_testnet: 是否使用测试网
            account_type: 账户类型 (futures 或 spot)
        """
        if user_id in self._connections:
            logger.warning(f"[{user_id}] 用户已在监控中")
            await self.remove_user(user_id)

        logger.info(
            f"[{user_id}] 添加用户监控 (kol_account_id: {kol_account_id}, is_testnet: {is_testnet}, account_type: {account_type})"
        )

        # 创建用户连接
        connection = UserConnection(
            user_id=user_id,
            api_key=api_key,
            event_callback=self._on_user_event,
            kol_account_id=kol_account_id,
            is_testnet=is_testnet,
            account_type=account_type,
        )

        self._connections[user_id] = connection

        # 启动连接
        if self._running:
            await connection.start()

    async def remove_user(self, user_id: str):
        """移除用户监控"""
        if user_id not in self._connections:
            return

        connection = self._connections[user_id]
        await connection.stop()

        del self._connections[user_id]
        logger.info(f"[{user_id}] 已移除用户监控")

    async def load_kol_accounts_from_db(self):
        """从数据库加载所有活跃的 KOL 账户

        查询 is_active=True 的 BinanceKolAccount，解密 API Key 并添加到监控
        """
        logger.debug("从数据库加载 KOL 账户...")

        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                # 查询所有活跃的 KOL 账户
                result = await session.execute(select(BinanceKolAccount).where(BinanceKolAccount.is_active.is_(True)))
                kol_accounts = result.scalars().all()

                loaded_count = 0
                skipped_count = 0

                for kol_account in kol_accounts:
                    kol_id_str = str(kol_account.id)

                    # 尝试获取锁
                    if self.distributed_lock:
                        if not await self.distributed_lock.acquire(kol_id_str, "binance"):
                            holder = await self.distributed_lock.get_lock_holder(kol_id_str, "binance")
                            logger.warning(f"跳过 KOL {kol_account.id}，已被 {holder} 监控")
                            skipped_count += 1
                            continue
                        # 注意：分布式锁设计为长期持有（通过心跳续期），
                        # 目的是在整个监控周期内阻止其他 worker 监控同一个 KOL。
                        # 只有在 remove_kol_account 或服务停止时才释放锁。

                    try:
                        # 解密 API Key
                        api_key = encryption_service.decrypt_if_needed(kol_account.api_key)

                        # 使用 kol_account.id 作为 user_id（确保唯一性）
                        user_id = f"kol_{kol_account.id}"
                        account_type = getattr(kol_account, "account_type", "futures")

                        await self.add_user(
                            user_id,
                            api_key,
                            kol_account_id=kol_account.id,
                            is_testnet=kol_account.is_testnet,
                            account_type=account_type,
                        )
                        self._kol_account_ids.add(kol_account.id)

                        # 更新监控状态
                        kol_account.monitor_status = "running"
                        loaded_count += 1

                        logger.debug(f"加载 KOL 账户: {kol_account.name} (ID: {kol_account.id})")

                    except Exception as e:
                        logger.exception(f"加载 KOL 账户 {kol_account.id} 失败: {e}")
                        kol_account.monitor_status = "error"
                        kol_account.error_message = str(e)
                        # 释放锁
                        if self.distributed_lock:
                            await self.distributed_lock.release(kol_id_str, "binance")

                await session.commit()
                log_message = f"KOL 账户加载完成: {loaded_count}/{len(kol_accounts)} 个，跳过 {skipped_count} 个"
                if loaded_count > 0 or skipped_count > 0:
                    logger.info(log_message)
                else:
                    logger.debug(log_message)

        except Exception as e:
            logger.exception(f"从数据库加载 KOL 账户失败: {e}")

    async def add_kol_account(self, kol_account_id: int):
        """添加单个 KOL 账户到监控

        Args:
            kol_account_id: BinanceKolAccount 的数据库 ID
        """
        if kol_account_id in self._kol_account_ids:
            logger.warning(f"KOL 账户 {kol_account_id} 已在监控中")
            return

        kol_id_str = str(kol_account_id)

        # 尝试获取锁
        if self.distributed_lock:
            if not await self.distributed_lock.acquire(kol_id_str, "binance"):
                holder = await self.distributed_lock.get_lock_holder(kol_id_str, "binance")
                logger.warning(f"无法获取锁，KOL {kol_account_id} 已被 {holder} 监控")
                return
            # 注意：分布式锁设计为长期持有（通过心跳续期），
            # 目的是在整个监控周期内阻止其他 worker 监控同一个 KOL。
            # 只有在 remove_kol_account 或服务停止时才释放锁。

        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                result = await session.execute(select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id))
                kol_account = result.scalar_one_or_none()

                if not kol_account:
                    logger.error(f"KOL 账户 {kol_account_id} 不存在")
                    if self.distributed_lock:
                        await self.distributed_lock.release(kol_id_str, "binance")
                    return

                if not kol_account.is_active:
                    logger.warning(f"KOL 账户 {kol_account_id} 未启用")
                    if self.distributed_lock:
                        await self.distributed_lock.release(kol_id_str, "binance")
                    return

                # 解密 API Key
                api_key = encryption_service.decrypt_if_needed(kol_account.api_key)
                user_id = f"kol_{kol_account.id}"
                account_type = getattr(kol_account, "account_type", "futures")

                await self.add_user(
                    user_id,
                    api_key,
                    kol_account_id=kol_account_id,
                    is_testnet=kol_account.is_testnet,
                    account_type=account_type,
                )
                self._kol_account_ids.add(kol_account.id)

                # 🔴 获取初始持仓并同步到 optimized_kol_tracker
                try:
                    from app.services.hyperliquid.copy_trade.binance_integration import get_binance_integration

                    binance_integration = get_binance_integration()
                    await binance_integration.add_kol_account_async(kol_account_id)
                except Exception as e:
                    logger.warning(f"同步 KOL 初始持仓失败: {e}")

                # 更新状态
                kol_account.monitor_status = "running"
                kol_account.error_message = None
                await session.commit()

                logger.info(f"添加 KOL 账户成功: {kol_account.name} (ID: {kol_account_id})")

        except Exception as e:
            logger.exception(f"添加 KOL 账户 {kol_account_id} 失败: {e}")
            # 释放锁
            if self.distributed_lock:
                await self.distributed_lock.release(kol_id_str, "binance")
            # 更新错误状态
            try:
                async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                    result = await session.execute(
                        select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id)
                    )
                    kol_account = result.scalar_one_or_none()
                    if kol_account:
                        kol_account.monitor_status = "error"
                        kol_account.error_message = str(e)
                        await session.commit()
            except Exception:
                pass

    async def add_kol(self, kol_id: int, api_key: str, api_secret: str, is_testnet: bool, config: dict) -> bool:
        """添加小号到监控（基类接口）"""
        if kol_id in self._kol_account_ids:
            return False

        user_id = f"kol_{kol_id}"
        account_type = config.get("account_type", "futures")

        try:
            await self.add_user(user_id, api_key, kol_id, is_testnet, account_type)
            self._kol_account_ids.add(kol_id)
            logger.info(f"添加小号成功: binance:{kol_id}")
            return True
        except Exception as e:
            logger.exception(f"添加小号失败: binance:{kol_id} - {e}")
            return False

    async def remove_kol(self, kol_id: int) -> bool:
        """移除小号监控（基类接口）"""
        if kol_id not in self._kol_account_ids:
            return False

        user_id = f"kol_{kol_id}"
        try:
            await self.remove_user(user_id)
            self._kol_account_ids.discard(kol_id)
            logger.info(f"移除小号成功: binance:{kol_id}")
            return True
        except Exception as e:
            logger.exception(f"移除小号失败: binance:{kol_id} - {e}")
            return False

    async def remove_kol_account(self, kol_account_id: int):
        """从监控中移除 KOL 账户

        Args:
            kol_account_id: BinanceKolAccount 的数据库 ID
        """
        if kol_account_id not in self._kol_account_ids:
            logger.warning(f"KOL 账户 {kol_account_id} 不在监控中")
            return

        kol_id_str = str(kol_account_id)
        user_id = f"kol_{kol_account_id}"
        await self.remove_user(user_id)
        self._kol_account_ids.discard(kol_account_id)

        # 释放锁
        if self.distributed_lock:
            await self.distributed_lock.release(kol_id_str, "binance")

        # 更新状态
        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                result = await session.execute(select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id))
                kol_account = result.scalar_one_or_none()
                if kol_account:
                    kol_account.monitor_status = "stopped"
                    await session.commit()
        except Exception as e:
            logger.exception(f"更新 KOL 账户状态失败: {e}")

        logger.info(f"移除 KOL 账户: {kol_account_id}")

    async def start(self):
        """启动监控服务"""
        if self._running:
            return

        # 初始化分布式锁
        redis = await redis_client.redis_client
        self.distributed_lock = KolDistributedLock(redis)
        await self.distributed_lock.start_heartbeat()

        self._running = True

        # 初始化
        await self.initialize()

        # 加载 KOL 账户（会获取锁）
        await self.load_kol_accounts_from_db()

        # 启动所有用户连接
        for user_id, connection in self._connections.items():
            try:
                await connection.start()
            except Exception as e:
                logger.exception(f"[{user_id}] 启动失败: {e}")

        monitor_log = f"币安监控服务已启动，监控用户数: {len(self._connections)}"
        if self._connections:
            logger.info(monitor_log)
        else:
            logger.debug(monitor_log)

    async def stop(self):
        """停止监控服务"""
        self._running = False

        # 停止所有用户连接
        for user_id, connection in self._connections.items():
            await connection.stop()

        # 停止队列
        if self._queue:
            await self._queue.stop()

        # 清理分布式锁
        if self.distributed_lock:
            await self.distributed_lock.stop_heartbeat()
            await self.distributed_lock.cleanup_all_locks()

        logger.info("币安监控服务已停止")

    async def _on_user_event(self, event: Dict):
        """用户事件回调（放入队列）"""
        if self._queue:
            try:
                await self._queue.put(event)
            except Exception as e:
                logger.exception(f"放入队列失败: {e}")

    async def _process_queue_message(self, event: Dict):
        """处理队列消息（分发到回调）"""
        for callback in self._callbacks:
            try:
                result = callback(event)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.exception(f"回调执行失败: {e}")

    async def publish_to_redis(self, channel: str, event: Dict):
        """发布事件到 Redis"""
        try:
            await redis_client.publish(channel, {**event, "_publish_time": time.time()})
        except Exception as e:
            logger.exception(f"Redis发布失败: {e}")

    def get_all_stats(self) -> Dict:
        """获取所有用户统计"""
        return {
            "running": self._running,
            "user_count": len(self._connections),
            "kol_account_count": len(self._kol_account_ids),
            "callback_count": len(self._callbacks),
            "queue_size": self._queue.qsize() if self._queue else 0,  # type: ignore[attr-defined]
            "users": {user_id: conn.get_stats() for user_id, conn in self._connections.items()},
        }

    def get_kol_account_ids(self) -> Set[int]:
        """获取当前监控中的 KOL 账户 ID 列表"""
        return self._kol_account_ids.copy()

    def get_stats(self) -> dict:
        """获取监控服务统计信息"""
        return {
            "platform": "binance",
            "running": self._running,
            "kol_accounts_count": len(self._kol_account_ids),
            "connections_count": len(self._connections),
            "callbacks_count": len(self._callbacks),
        }


# 单例模式
_monitor: Optional[BinanceUserMonitor] = None


def get_binance_monitor() -> BinanceUserMonitor:
    """获取币安监控服务单例"""
    global _monitor
    if _monitor is None:
        _monitor = BinanceUserMonitor()
    return _monitor


async def start_binance_monitor():
    """启动币安监控服务"""
    monitor = get_binance_monitor()
    await monitor.start()
    return monitor


async def stop_binance_monitor():
    """停止币安监控服务"""
    global _monitor
    if _monitor:
        await _monitor.stop()  # 调用 stop() 以清理分布式锁
        _monitor = None
