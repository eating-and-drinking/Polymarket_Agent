"""用户订单 WebSocket 监控器

订阅用户钱包的 orderUpdates 和 userFills 频道，
实时追踪手动下单的订单状态和成交记录。
"""

import asyncio
import json
import random
import time
from typing import Any, Dict, List, Set

import websockets
from ..core.settings import get_settings
from .base import BaseMonitor
from ..schemas.order import OrderUpdateEvent, UserFillEvent, map_hl_side
from loguru import logger

# 常量
RECONNECT_DELAYS = [1, 2, 5, 10, 30, 60]
HEARTBEAT_INTERVAL = 30
RECEIVE_TIMEOUT = 75
SUBSCRIPTION_ACK_TIMEOUT = 15
WS_SEND_CONCURRENCY_LIMIT = 10


class UserOrderMonitor(BaseMonitor):
    """用户订单 WebSocket 监控器

    在独立 WS 连接上为每个用户钱包订阅 orderUpdates + userFills，
    将事件发布到 Redis 供 backend 消费。
    """

    def __init__(self, max_wallets: int = 350):
        super().__init__()
        self._settings = get_settings()
        self._max_wallets = max_wallets

        # 已成功订阅的钱包
        self._subscribed_wallets: Set[str] = set()
        # start() 前缓冲的钱包列表
        self._pending_wallets: List[str] = []
        # 跟踪每个钱包是否已收到 userFills snapshot
        self._snapshot_received: Dict[str, bool] = {}

        # 订阅 ACK 跟踪: (type, user) → pending/confirmed
        self._pending_sub_acks: Set[tuple] = set()
        self._confirmed_sub_acks: Set[tuple] = set()
        self._subscription_ack_event = asyncio.Event()

        # 重连控制
        self._reconnect_lock = asyncio.Lock()
        self._is_reconnecting = False
        self._reconnect_index: int = 0
        self._last_message_time: float = 0
        self._reconnect_count: int = 0

    # ==================== 生命周期 ====================

    async def start(self) -> None:
        """启动监控器"""
        if self._running:
            logger.warning("UserOrderMonitor 已在运行中")
            return

        self._running = True
        self._last_message_time = time.time()
        logger.info("启动 UserOrderMonitor...")

        # 启动接收循环，让订阅 ACK 始终由主读取循环处理
        self._receive_task = asyncio.create_task(self._receive_loop())

        # 连接并订阅缓冲的钱包
        try:
            await self._connect()
        except Exception as e:
            logger.warning(f"UserOrderMonitor 初始连接失败，将自动重连: {e}")

        # 启动心跳
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        logger.info("UserOrderMonitor 已启动")

    async def stop(self) -> None:
        """停止监控器"""
        if not self._running:
            return

        self._running = False

        for task in [self._receive_task, self._heartbeat_task, self._reconnect_task]:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

        self._subscribed_wallets.clear()
        self._snapshot_received.clear()
        logger.info("UserOrderMonitor 已停止")

    # ==================== 钱包管理 ====================

    def load_wallets(self, wallets: List[str]) -> None:
        """加载钱包列表（可在 start 前调用）"""
        normalized = [w.lower() for w in wallets]
        if self._ws and self._running:
            # 已连接，立即订阅
            asyncio.create_task(self._subscribe_all(normalized))
        else:
            # 未连接，缓冲
            self._pending_wallets = normalized
        logger.info(f"加载用户钱包: {len(normalized)} 个")

    async def subscribe_wallet(self, address: str) -> None:
        """订阅单个钱包"""
        addr = address.lower()
        if addr in self._subscribed_wallets:
            return

        if len(self._subscribed_wallets) >= self._max_wallets:
            logger.warning(f"用户钱包订阅已达上限 {self._max_wallets}，跳过: {addr[:10]}...")
            return

        if not self._ws or not self._running or self._ws.state.name != "OPEN":
            # 未连接或连接已关闭，加入缓冲
            if addr not in self._pending_wallets:
                self._pending_wallets.append(addr)
                logger.debug(f"WebSocket 未就绪，钱包加入待订阅队列: {addr[:10]}...")
            return

        try:
            if not await self._send_subscribe(addr):
                if addr not in self._pending_wallets:
                    self._pending_wallets.append(addr)
                await self._schedule_reconnect()
                return
            self._subscribed_wallets.add(addr)
            logger.debug(f"订阅用户钱包: {addr[:10]}...")
        except (websockets.exceptions.ConnectionClosed, websockets.exceptions.ConnectionClosedOK) as e:
            logger.warning(f"订阅钱包时连接已关闭: {addr[:10]}..., {e}")
            # 加入待订阅队列，等待重连后处理
            if addr not in self._pending_wallets:
                self._pending_wallets.append(addr)
            # 触发重连
            await self._schedule_reconnect()
        except Exception as e:
            logger.exception(f"订阅钱包异常: {addr[:10]}..., {e}")

    async def unsubscribe_wallet(self, address: str) -> None:
        """取消订阅单个钱包"""
        addr = address.lower()
        self._subscribed_wallets.discard(addr)
        self._snapshot_received.pop(addr, None)

        # 从缓冲中移除
        self._pending_wallets = [w for w in self._pending_wallets if w != addr]

        if self._ws and self._running and self._ws.state.name == "OPEN":
            try:
                for sub_type in ["orderUpdates", "userFills"]:
                    msg = {
                        "method": "unsubscribe",
                        "subscription": {"type": sub_type, "user": addr},
                    }
                    await self._ws.send(json.dumps(msg))
            except (websockets.exceptions.ConnectionClosed, websockets.exceptions.ConnectionClosedOK):
                logger.debug(f"取消订阅时连接已关闭: {addr[:10]}...")
            except Exception as e:
                logger.warning(f"取消订阅失败: {addr[:10]}..., {e}")

        logger.debug(f"取消订阅用户钱包: {addr[:10]}...")

    # ==================== WS 连接与订阅 ====================

    async def _connect(self) -> None:
        """建立 WebSocket 连接"""
        url = self._settings.HYPERLIQUID_WS_URL
        try:
            self._ws = await websockets.connect(url)
        except (ConnectionResetError, OSError, websockets.exceptions.InvalidMessage) as e:
            # TLS/TCP 握手失败，连接对象未完全建立，不需要关闭
            self._ws = None
            logger.warning(f"UserOrderMonitor WebSocket 连接失败: {e}")
            return
        self._last_message_time = time.time()
        logger.info(f"UserOrderMonitor 已连接: {url}")

        # 订阅缓冲的钱包
        wallets_to_subscribe = list(self._pending_wallets)
        self._pending_wallets.clear()
        if wallets_to_subscribe:
            await self._subscribe_all(wallets_to_subscribe)

    async def _subscribe_all(self, wallets: List[str]) -> None:
        """批量订阅钱包（10个/batch, 100ms 间隔）"""
        to_subscribe: List[str] = []
        for addr in wallets:
            if addr in self._subscribed_wallets:
                continue
            if len(self._subscribed_wallets) + len(to_subscribe) >= self._max_wallets:
                logger.warning(f"订阅达到上限 {self._max_wallets}，剩余 {len(wallets) - len(to_subscribe)} 个跳过")
                break
            to_subscribe.append(addr)

        if not to_subscribe:
            return

        logger.info(f"批量订阅 {len(to_subscribe)} 个用户钱包...")

        # 初始化 ACK 跟踪
        self._pending_sub_acks.clear()
        self._confirmed_sub_acks.clear()
        self._subscription_ack_event.clear()

        count = 0
        failed_wallets: List[str] = []

        for addr in to_subscribe:
            if not self._running or not self._ws or self._ws.state.name != "OPEN":
                # 连接已断开，将剩余钱包加入待订阅队列
                remaining = to_subscribe[count:]
                self._pending_wallets.extend([w for w in remaining if w not in self._pending_wallets])
                logger.warning(f"批量订阅中断，{len(remaining)} 个钱包加入待订阅队列")
                return

            try:
                if not await self._send_subscribe(addr):
                    remaining = to_subscribe[count:]
                    self._pending_wallets.extend([w for w in remaining if w not in self._pending_wallets])
                    logger.warning(f"批量订阅发送未完成，{len(remaining)} 个钱包加入待订阅队列")
                    await self._schedule_reconnect()
                    return
                self._pending_sub_acks.add(("orderUpdates", addr))
                self._pending_sub_acks.add(("userFills", addr))
            except (websockets.exceptions.ConnectionClosed, websockets.exceptions.ConnectionClosedOK) as e:
                logger.warning(f"批量订阅时连接关闭: {e}")
                # 将失败的和剩余的钱包加入待订阅队列
                remaining = to_subscribe[count:]
                self._pending_wallets.extend([w for w in remaining if w not in self._pending_wallets])
                await self._schedule_reconnect()
                return
            except Exception as e:
                logger.exception(f"订阅钱包失败 {addr[:10]}...: {e}")
                failed_wallets.append(addr)

            count += 1
            if count % WS_SEND_CONCURRENCY_LIMIT == 0:
                await asyncio.sleep(0.1)

        # 等待 ACK
        await self._wait_for_subscription_acks()

        missing_ack_wallets = {addr for _, addr in self._pending_sub_acks}
        unconfirmed_count = len(missing_ack_wallets)
        if missing_ack_wallets:
            self._pending_wallets.extend([w for w in missing_ack_wallets if w not in self._pending_wallets])
            logger.warning(f"订阅 ACK 缺失，{unconfirmed_count} 个钱包加入待订阅队列")
            self._pending_sub_acks.clear()
            await self._schedule_reconnect()

        # 标记已订阅（排除失败和 ACK 缺失的）
        succeeded = [w for w in to_subscribe if w not in failed_wallets and w not in missing_ack_wallets]
        self._subscribed_wallets.update(succeeded)

        # 失败的加入待订阅队列
        if failed_wallets:
            self._pending_wallets.extend([w for w in failed_wallets if w not in self._pending_wallets])

        logger.info(
            f"用户钱包订阅完成: 成功={len(succeeded)}, 失败={len(failed_wallets)}, 未确认={unconfirmed_count}"
        )

    async def _send_subscribe(self, address: str) -> bool:
        """为单个钱包发送 orderUpdates + userFills 订阅"""
        if not self._ws or self._ws.state.name != "OPEN":
            return False

        for sub_type in ["orderUpdates", "userFills"]:
            msg = {
                "method": "subscribe",
                "subscription": {"type": sub_type, "user": address},
            }
            await self._ws.send(json.dumps(msg))

        return True

    async def _wait_for_subscription_acks(self) -> None:
        """等待订阅确认（超时 15s），由主接收循环消费 ACK"""
        deadline = time.time() + SUBSCRIPTION_ACK_TIMEOUT
        while self._pending_sub_acks and time.time() < deadline and self._running:
            if not self._ws or self._ws.state.name != "OPEN":
                break
            remaining = deadline - time.time()
            timeout = min(max(remaining, 0.1), 1.0)
            try:
                await asyncio.wait_for(self._subscription_ack_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            self._subscription_ack_event.clear()

    def _process_ack(self, msg: dict) -> None:
        """处理订阅响应 ACK"""
        if msg.get("channel") != "subscriptionResponse":
            return
        msg_data = msg.get("data", {})
        if not isinstance(msg_data, dict):
            return
        subscription = msg_data.get("subscription", {})
        sub_type = subscription.get("type")
        user = subscription.get("user", "").lower()
        if sub_type and user:
            key = (sub_type, user)
            self._pending_sub_acks.discard(key)
            self._confirmed_sub_acks.add(key)
            self._subscription_ack_event.set()

    # ==================== 消息处理 ====================

    async def _handle_message(self, data: Any) -> None:
        """处理接收到的消息"""
        try:
            msg = json.loads(data) if isinstance(data, str) else data
            channel = msg.get("channel")
            msg_data = msg.get("data")

            if channel == "subscriptionResponse":
                self._process_ack(msg)
                return

            if channel == "pong":
                self._last_message_time = time.time()
                return

            self._last_message_time = time.time()

            if channel == "orderUpdates" and msg_data:
                # data 是数组
                updates = msg_data if isinstance(msg_data, list) else [msg_data]
                for item in updates:
                    await self._on_order_update(item)

            elif channel == "userFills" and msg_data:
                # data 是对象 {isSnapshot, user, fills}
                is_snapshot = msg_data.get("isSnapshot", False)
                user = (msg_data.get("user") or "").lower()
                fills = msg_data.get("fills", [])

                if is_snapshot:
                    self._snapshot_received[user] = True
                    logger.debug(f"收到 userFills snapshot: {user[:10]}..., {len(fills)} 条")
                    return

                for fill in fills:
                    await self._on_user_fill(user, fill)

        except json.JSONDecodeError:
            logger.warning(f"JSON 解析失败: {str(data)[:100]}")
        except Exception as e:
            logger.exception(f"处理消息异常: {e}")

    async def _on_order_update(self, item: dict) -> None:
        """处理单个订单状态更新"""
        try:
            order_data = item.get("order", {})
            status = item.get("status", "")
            status_timestamp = item.get("statusTimestamp", 0)

            coin = order_data.get("coin", "")
            oid = order_data.get("oid")
            if oid is None:
                return

            # 推断钱包地址（从已订阅的钱包中匹配，或从 order 数据获取）
            # orderUpdates 不直接包含 user 字段，但它是 per-user subscription
            # 我们需要从订阅上下文中获取，Hyperliquid 在 orderUpdates 中不总是有 user
            # 实际上 orderUpdates channel 的 data 数组关联到订阅的 user
            # 暂时从 msg 的上下文推断，或者从 item 中提取
            wallet = ""

            event = OrderUpdateEvent(
                wallet=wallet,
                oid=oid,
                coin=coin,
                side=map_hl_side(order_data.get("side", "B")),
                limit_px=str(order_data.get("limitPx", "0")),
                sz=str(order_data.get("sz", "0")),
                orig_sz=str(order_data.get("origSz", "0")),
                status=status,
                status_timestamp=int(status_timestamp),
            )

            await self._signal_publisher.publish_order_update(event)

        except Exception as e:
            logger.exception(f"处理订单更新异常: {e}")

    async def _on_user_fill(self, wallet: str, fill: dict) -> None:
        """处理单个成交记录"""
        try:
            tid = fill.get("tid")
            if tid is None:
                return

            event = UserFillEvent(
                wallet=wallet,
                tid=int(tid),
                oid=int(fill.get("oid", 0)),
                coin=fill.get("coin", ""),
                px=str(fill.get("px", "0")),
                sz=str(fill.get("sz", "0")),
                side=map_hl_side(fill.get("side", "B")),
                time=int(fill.get("time", 0)),
                dir=fill.get("dir", ""),
                closed_pnl=str(fill.get("closedPnl", "0")),
                hash=fill.get("hash", ""),
                fee=str(fill.get("fee", "0")),
            )

            await self._signal_publisher.publish_user_fill(event)

        except Exception as e:
            logger.exception(f"处理成交记录异常: {e}")

    # ==================== 心跳与重连 ====================

    async def _heartbeat_loop(self, interval: int = 30) -> None:  # noqa: ARG002
        """心跳循环（应用级 ping + 空闲检测）"""
        while self._running:
            await asyncio.sleep(HEARTBEAT_INTERVAL)

            if not self._running:
                break

            if self._ws and self._ws.state.name == "OPEN":
                idle_seconds = time.time() - self._last_message_time
                if idle_seconds >= RECEIVE_TIMEOUT:
                    logger.warning(f"UserOrderMonitor 已空闲 {idle_seconds:.1f} 秒，准备重连")
                    await self._schedule_reconnect()
                    continue

                try:
                    await self._ws.send(json.dumps({"method": "ping"}))
                except (websockets.exceptions.ConnectionClosed, websockets.exceptions.ConnectionClosedOK):
                    logger.warning("发送心跳时连接已关闭，准备重连")
                    await self._schedule_reconnect()
                except Exception as e:
                    logger.warning(f"UserOrderMonitor 发送心跳失败: {e}")
            elif not self._ws or self._ws.state.name != "OPEN":
                # 连接已断开，触发重连
                logger.warning("心跳检测到连接已断开，准备重连")
                await self._schedule_reconnect()

    async def _schedule_reconnect(self) -> None:
        """调度重连"""
        if not self._running:
            return
        self._reconnect_task = asyncio.create_task(self._reconnect())

    async def _reconnect(self) -> None:
        """重连逻辑（单次尝试 + 锁保护）"""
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
            self._reconnect_count += 1
            delay = self._get_reconnect_delay()

            logger.info(f"{delay:.1f}秒后重连 UserOrderMonitor... (第 {self._reconnect_count} 次)")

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

            if self._receive_task is None or self._receive_task.done():
                self._receive_task = asyncio.create_task(self._receive_loop())

            # 重新连接
            url = self._settings.HYPERLIQUID_WS_URL
            try:
                self._ws = await websockets.connect(url, close_timeout=5)
            except (ConnectionResetError, OSError, websockets.exceptions.InvalidMessage) as e:
                # TLS/TCP 握手失败，连接对象未完全建立，不需要关闭
                self._ws = None
                logger.warning(f"UserOrderMonitor WebSocket 连接失败: {e}")
                await self._schedule_reconnect()
                return
            self._last_message_time = time.time()

            # 检查连接是否真的成功了
            if not self._ws or self._ws.state.name != "OPEN":
                self._ws = None
                logger.warning("UserOrderMonitor 连接未建立，等待下次重连")
                await self._schedule_reconnect()
                return

            # 重新订阅所有活跃钱包
            wallets = list(self._subscribed_wallets)
            self._subscribed_wallets.clear()
            self._snapshot_received.clear()

            if wallets:
                await self._subscribe_all(wallets)

            self._reconnect_index = 0
            logger.info("UserOrderMonitor 重连成功")

            # 重连成功后，重启接收循环（旧的已退出）
            if self._receive_task is None or self._receive_task.done():
                self._receive_task = asyncio.create_task(self._receive_loop())
                logger.info("UserOrderMonitor 重启接收循环")

        except Exception as e:
            logger.exception(f"UserOrderMonitor 重连失败: {e}")
            # 重连失败，继续尝试
            await self._schedule_reconnect()
        finally:
            self._is_reconnecting = False

    def _get_reconnect_delay(self) -> float:
        """获取重连延迟（带随机抖动）"""
        base_delay = RECONNECT_DELAYS[min(self._reconnect_index, len(RECONNECT_DELAYS) - 1)]
        self._reconnect_index = min(self._reconnect_index + 1, len(RECONNECT_DELAYS) - 1)
        return base_delay * random.uniform(0.8, 1.2)
