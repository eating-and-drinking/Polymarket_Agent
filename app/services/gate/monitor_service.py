"""Gate WebSocket 监控服务

负责连接 Gate WebSocket，接收实时交易数据并转发给处理模块。
Gate API 文档: https://www.gate.com/docs/developers/futures/ws/

架构：每个 Gate 账户独立 WebSocket 连接（参考 Binance 实现）
"""
import asyncio
import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, Optional
from pydantic import BaseModel
import websockets
from websockets.asyncio.connection import Connection

# 修复 websockets 库的 bug：connection_lost 可能在 connection_made 之前被调用
_original_connection_lost = Connection.connection_lost

def _fixed_connection_lost(self, exc):
    if hasattr(self, 'recv_messages'):
        _original_connection_lost(self, exc)
    else:
        self.protocol.receive_eof()

Connection.connection_lost = _fixed_connection_lost

from app.services.gate.gate_circuit_breaker import (
    GateCircuitBreaker,
    get_gate_circuit_breaker,
)
from app.services.kol.monitor_base import BaseMonitorService
from app.services.shared.kol_distributed_lock import KolDistributedLock
from app.models.kol_models import KolAccount
from app.core.database import AsyncSessionLocal
from sqlalchemy import select
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class GateConnectionState(Enum):
    """连接状态"""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


class GateTradeEvent(BaseModel):
    """Gate 交易事件"""
    id: str
    size: float
    create_time_ms: int
    price: float
    contract: str
    is_internal: bool = False
    user_id: str = ""

    @property
    def side(self) -> str:
        return "buy" if self.size > 0 else "sell"

    @property
    def time(self) -> int:
        return self.create_time_ms


class GatePositionEvent(BaseModel):
    """Gate 持仓更新事件"""
    time: int
    contract: str
    size: float
    entry_price: float
    mark_price: float
    leverage: float
    pnl: float
    user_id: str


class GateConnection:
    """单个 Gate 账户的连接管理"""

    def __init__(
        self,
        account_id: int,
        api_key: str,
        api_secret: str,
        is_testnet: bool,
        event_callback: Callable[[Dict], Any] = None,
    ):
        self.account_id = account_id
        self.api_key = api_key
        self.api_secret = api_secret
        self.is_testnet = is_testnet
        self.event_callback = event_callback

        self.ws_url = "wss://ws-testnet.gate.com/v4/ws/futures/usdt" if is_testnet else "wss://fx-ws.gateio.ws/v4/ws/usdt"
        self.websocket = None
        self.running = False
        self.state = GateConnectionState.DISCONNECTED
        self.error_message = None
        self.last_event_time = None
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5

    async def connect(self):
        """连接 WebSocket"""
        self.state = GateConnectionState.CONNECTING
        logger.info(f"[Gate账户{self.account_id}] 正在连接...")

        try:
            self.websocket = await websockets.connect(self.ws_url)
            logger.info(f"[Gate账户{self.account_id}] WebSocket 已连接")

            # 认证
            await self._authenticate()

            # 订阅数据
            await self._subscribe_positions()
            await self._subscribe_trades()

            self.state = GateConnectionState.CONNECTED
            self.running = True
            self.reconnect_attempts = 0

            # 启动消息循环
            asyncio.create_task(self._websocket_loop())

        except Exception as e:
            logger.exception(f"[Gate账户{self.account_id}] 连接失败: {e}")
            self.state = GateConnectionState.ERROR
            self.error_message = str(e)
            raise

    async def _authenticate(self):
        """认证账户"""
        timestamp = int(time.time() * 1000)
        sign_message = f"channel=futures.auth&event=auth&time={timestamp}"
        sign = hmac.new(
            self.api_secret.encode("utf-8"),
            sign_message.encode("utf-8"),
            hashlib.sha512
        ).hexdigest()

        await self.websocket.send(json.dumps({
            "time": timestamp,
            "channel": "futures.auth",
            "event": "auth",
            "auth": {
                "method": "api_key",
                "KEY": self.api_key,
                "SIGN": sign
            }
        }))
        logger.info(f"[Gate账户{self.account_id}] 已发送认证请求")

    async def _subscribe_trades(self):
        """订阅交易数据"""
        await self.websocket.send(json.dumps({
            "time": int(time.time() * 1000),
            "channel": "futures.trades",
            "event": "subscribe",
            "payload": [str(self.account_id)]
        }))
        logger.info(f"[Gate账户{self.account_id}] 已订阅交易数据")

    async def _subscribe_positions(self):
        """订阅持仓数据"""
        await self.websocket.send(json.dumps({
            "time": int(time.time() * 1000),
            "channel": "futures.positions",
            "event": "subscribe",
            "payload": [str(self.account_id)]
        }))
        logger.info(f"[Gate账户{self.account_id}] 已订阅持仓数据")

    async def _websocket_loop(self):
        """消息循环"""
        try:
            async for message in self.websocket:
                await self._handle_message(message)
        except websockets.exceptions.ConnectionClosed as e:
            logger.warning(f"[Gate账户{self.account_id}] 连接关闭: {e}")
            self.state = GateConnectionState.ERROR
            await self.reconnect()
        except Exception as e:
            logger.exception(f"[Gate账户{self.account_id}] 连接异常: {e}")
            self.error_message = str(e)
            self.state = GateConnectionState.ERROR
            await self.reconnect()

    async def _handle_message(self, message: str):
        """处理消息"""
        self.last_event_time = datetime.now(timezone.utc)

        try:
            data = json.loads(message)
            channel = data.get("channel", "")

            if channel == "futures.ping":
                return

            if data.get("event") in ("subscribe", "unsubscribe"):
                logger.debug(f"[Gate账户{self.account_id}] 收到订阅响应: {data}")
                return

            if self.event_callback:
                try:
                    self.event_callback(data)
                except Exception as e:
                    logger.exception(f"[Gate账户{self.account_id}] 处理事件失败: {e}")

        except Exception as e:
            logger.exception(f"[Gate账户{self.account_id}] 解析消息失败: {e}")

    async def reconnect(self):
        """重连"""
        if not self.running:
            return

        if self.reconnect_attempts >= self.max_reconnect_attempts:
            logger.error(f"[Gate账户{self.account_id}] 达到最大重连次数，停止重连")
            self.state = GateConnectionState.ERROR
            return

        self.state = GateConnectionState.RECONNECTING
        self.reconnect_attempts += 1

        delay = min(5 * (2 ** self.reconnect_attempts), 60)
        logger.info(f"[Gate账户{self.account_id}] {delay}秒后重连... (尝试 {self.reconnect_attempts}/{self.max_reconnect_attempts})")

        await asyncio.sleep(delay)

        try:
            await self.connect()
        except Exception as e:
            logger.exception(f"[Gate账户{self.account_id}] 重连失败: {e}")
            asyncio.create_task(self.reconnect())

    async def close(self):
        """关闭连接"""
        self.running = False
        if self.websocket:
            try:
                await self.websocket.close()
            except Exception as e:
                logger.warning(f"[Gate账户{self.account_id}] 关闭连接失败: {e}")
        self.state = GateConnectionState.DISCONNECTED
        logger.info(f"[Gate账户{self.account_id}] 连接已关闭")

    def get_stats(self) -> Dict:
        """获取连接状态"""
        return {
            "account_id": self.account_id,
            "state": self.state.value,
            "error_message": self.error_message,
            "last_event_time": self.last_event_time.isoformat() if self.last_event_time else None,
            "reconnect_attempts": self.reconnect_attempts,
        }


class GateMonitorService(BaseMonitorService):
    """Gate WebSocket 监控服务

    每个账户独立 WebSocket 连接（参考 Binance 架构）
    """

    WS_URL = "wss://fx-ws.gateio.ws/v4/ws/usdt"
    WS_TESTNET_URL = "wss://ws-testnet.gate.com/v4/ws/futures/usdt"

    def __init__(self, is_testnet: bool = False):
        self.is_testnet = is_testnet
        self.ws_url = self.WS_TESTNET_URL if is_testnet else self.WS_URL

        # 每个账户独立连接
        self._connections: Dict[int, GateConnection] = {}

        # 账户凭据
        self._kol_accounts: Dict[int, Dict[str, Any]] = {}

        # 熔断器（每个账户独立）
        self._circuit_breakers: Dict[int, GateCircuitBreaker] = {}

        # 最大连接数限制
        self.max_connections = 100

        # 运行状态
        self.running = False

        # 回调函数
        self._trade_callback: Optional[Callable[[GateTradeEvent], None]] = None
        self._position_callback: Optional[Callable[[GatePositionEvent], None]] = None
        self._error_callback: Optional[Callable[[str, Exception], None]] = None

        # 统计
        self._total_messages = 0
        self._total_trades = 0

        # 分布式锁
        self.distributed_lock: Optional[KolDistributedLock] = None

    @property
    def platform(self) -> str:
        return "gate"

    def set_trade_callback(self, callback: Callable[[GateTradeEvent], None]):
        self._trade_callback = callback

    def set_position_callback(self, callback: Callable[[GatePositionEvent], None]):
        self._position_callback = callback

    def set_error_callback(self, callback: Callable[[str, Exception], None]):
        """设置错误回调"""
        self._error_callback = callback

    async def add_kol(
        self,
        kol_id: int,
        api_key: str,
        api_secret: str,
        is_testnet: bool,
        config: dict
    ) -> bool:
        """添加小号到监控"""
        if kol_id in self._kol_accounts:
            logger.warning(f"[Gate账户{kol_id}] 已存在")
            return False

        if len(self._connections) >= self.max_connections:
            logger.error(f"已达最大连接数限制: {self.max_connections}")
            return False

        # 保存凭据
        self._kol_accounts[kol_id] = {
            "api_key": api_key,
            "api_secret": api_secret,
            "is_testnet": is_testnet,
            "config": config
        }

        # 创建熔断器
        self._circuit_breakers[kol_id] = GateCircuitBreaker(
            failure_threshold=5,
            recovery_timeout=60
        )

        # 如果服务运行中，立即创建连接
        if self.running:
            try:
                await self._create_connection(kol_id)
            except Exception as e:
                logger.exception(f"[Gate账户{kol_id}] 创建连接失败: {e}")
                return False

        logger.info(f"[Gate账户{kol_id}] 已添加到监控")
        return True

    async def _create_connection(self, kol_id: int):
        """为单个账户创建独立连接"""
        creds = self._kol_accounts[kol_id]

        def event_callback(data):
            try:
                channel = data.get("channel", "")
                if channel == "futures.trades":
                    if self._trade_callback:
                        for trade_data in data.get("result", []):
                            event = GateTradeEvent(
                                id=str(trade_data.get("id", "")),
                                size=float(trade_data.get("size", 0)),
                                create_time_ms=int(trade_data.get("create_time_ms", 0)),
                                price=float(trade_data.get("price", 0)),
                                contract=trade_data.get("contract", ""),
                                is_internal=trade_data.get("is_internal", False),
                                user_id=str(kol_id)
                            )
                            self._trade_callback(event)
                            self._total_trades += 1
                elif channel == "futures.positions":
                    if self._position_callback:
                        for pos_data in data.get("result", []):
                            event = GatePositionEvent(
                                time=int(pos_data.get("time", 0)),
                                contract=pos_data.get("contract", ""),
                                size=float(pos_data.get("size", 0)),
                                entry_price=float(pos_data.get("entry_price", 0)),
                                mark_price=float(pos_data.get("mark_price", 0)),
                                leverage=float(pos_data.get("leverage", 0)),
                                pnl=float(pos_data.get("pnl", 0)),
                                user_id=str(kol_id)
                            )
                            self._position_callback(event)
            except Exception as e:
                logger.exception(f"[Gate账户{kol_id}] 处理事件失败: {e}")

        connection = GateConnection(
            account_id=kol_id,
            api_key=creds["api_key"],
            api_secret=creds["api_secret"],
            is_testnet=creds["is_testnet"],
            event_callback=event_callback,
        )

        self._connections[kol_id] = connection
        await connection.connect()

    async def remove_kol(self, kol_id: int) -> bool:
        """从小号监控中移除"""
        if kol_id not in self._kol_accounts:
            return False

        # 关闭连接
        if kol_id in self._connections:
            await self._connections[kol_id].close()
            del self._connections[kol_id]

        # 删除凭据
        del self._kol_accounts[kol_id]

        # 删除熔断器
        if kol_id in self._circuit_breakers:
            del self._circuit_breakers[kol_id]

        logger.info(f"[Gate账户{kol_id}] 已从监控移除")
        return True

    async def start(self):
        """启动监控 - 为所有账户建立连接"""
        self.running = True
        logger.debug("Gate 监控服务启动中...")

        for kol_id in list(self._kol_accounts.keys()):
            try:
                await self._create_connection(kol_id)
            except Exception as e:
                logger.exception(f"[Gate账户{kol_id}] 创建连接失败: {e}")

        monitor_log = f"Gate 监控服务已启动，监控账户数: {len(self._connections)}"
        if self._connections:
            logger.info(monitor_log)
        else:
            logger.debug(monitor_log)

    async def stop(self):
        """停止监控 - 关闭所有连接"""
        self.running = False
        logger.info("Gate 监控服务停止中...")

        for kol_id, connection in list(self._connections.items()):
            await connection.close()

        self._connections.clear()
        logger.info("Gate 监控服务已停止")

    def get_kol_account_ids(self) -> set:
        return set(self._kol_accounts.keys())

    def get_stats(self) -> dict:
        return {
            "platform": "gate",
            "is_running": self.running,
            "total_accounts": len(self._kol_accounts),
            "active_connections": len(self._connections),
            "max_connections": self.max_connections,
            "total_trades": self._total_trades,
            "connections": {
                account_id: conn.get_stats()
                for account_id, conn in self._connections.items()
            }
        }


# 单例模式
_gate_monitor: Optional[GateMonitorService] = None


def get_gate_monitor(is_testnet: bool = False) -> GateMonitorService:
    global _gate_monitor
    if _gate_monitor is None or _gate_monitor.is_testnet != is_testnet:
        _gate_monitor = GateMonitorService(is_testnet=is_testnet)
    return _gate_monitor


async def load_gate_kol_accounts_from_db():
    """从数据库加载 Gate 小号并启动监控"""
    from app.models.kol_models import KolAccount
    from app.core.database import AsyncSessionLocal
    from sqlalchemy import select

    logger.debug("从数据库加载 Gate 小号...")
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(KolAccount).where(
                KolAccount.platform == "gate",
                KolAccount.is_active == True
            )
        )
        kol_accounts = result.scalars().all()

    monitor = get_gate_monitor()

    loaded_count = 0
    for kol in kol_accounts:
        try:
            from app.utils.encryption import encryption_service
            api_key = encryption_service.decrypt_if_needed(kol.api_key)
            api_secret = encryption_service.decrypt_if_needed(kol.api_secret)
            await monitor.add_kol(kol.id, api_key, api_secret, kol.is_testnet, kol.platform_config or {})
            loaded_count += 1
            logger.debug(f"加载 Gate 小号: {kol.id} - {kol.name}")
        except Exception as e:
            logger.exception(f"加载 Gate 小号失败: {kol.id} - {e}")

    load_log = f"Gate 小号加载完成: {loaded_count} 个"
    if loaded_count > 0:
        logger.info(load_log)
    else:
        logger.debug(load_log)
    return loaded_count


async def start_gate_monitor(is_testnet: bool = False):
    """启动 Gate 监控服务"""
    monitor = get_gate_monitor(is_testnet)

    redis = await redis_client.redis_client
    monitor.distributed_lock = KolDistributedLock(redis)
    await monitor.distributed_lock.start_heartbeat()

    await monitor.start()
    return monitor


async def stop_gate_monitor():
    """停止 Gate 监控服务"""
    global _gate_monitor
    if _gate_monitor:
        if _gate_monitor.distributed_lock:
            await _gate_monitor.distributed_lock.stop_heartbeat()
            await _gate_monitor.distributed_lock.cleanup_all_locks()

        await _gate_monitor.stop()
        _gate_monitor = None
