"""用户订单状态 Redis 订阅器

消费 follower 发布的 user:order_update:* 和 user:fill:* 消息，
更新 HLOrder 状态和创建 HLTrade 成交记录。
"""
import asyncio
import json
from decimal import Decimal
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.redis_client import redis_client
from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import HLOrder, HLTrade, HLUserWallet
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# HL 订单状态 → 数据库状态映射
_STATUS_MAP: Dict[str, str] = {
    "open": "open",
    "filled": "closed",
    "canceled": "cancelled",
    "marginCanceled": "cancelled",
    "rejected": "cancelled",
    "siblingFilledCanceled": "cancelled",
    "triggered": "open",
}


class OrderUpdateSubscriber:
    """用户订单状态 Redis 订阅器

    消费 follower 发布的 user:order_update:* 和 user:fill:* 消息，
    更新 HLOrder 状态和创建 HLTrade 成交记录。
    """

    _instance: Optional['OrderUpdateSubscriber'] = None

    def __init__(self):
        self._pubsub = None
        self._running = False
        self._listen_task: Optional[asyncio.Task] = None
        # wallet_address -> user_id 内存缓存
        self._wallet_user_cache: Dict[str, int] = {}

    @classmethod
    def get_instance(cls) -> 'OrderUpdateSubscriber':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    async def start(self):
        """启动订阅"""
        self._pubsub = redis_client.pubsub()
        self._running = True

        await self._pubsub.psubscribe("user:order_update:*", "user:fill:*")
        logger.info("OrderUpdateSubscriber 已启动，订阅 user:order_update:* 和 user:fill:*")

        self._listen_task = asyncio.create_task(self._listen_loop())

    async def stop(self):
        """停止订阅"""
        self._running = False
        if self._listen_task:
            self._listen_task.cancel()
            try:
                await self._listen_task
            except asyncio.CancelledError:
                pass
        if self._pubsub:
            await self._pubsub.punsubscribe()
            await self._pubsub.aclose()
        logger.info("OrderUpdateSubscriber 已停止")

    async def _listen_loop(self):
        """消息监听循环"""
        try:
            async for msg in self._pubsub.listen():
                if not self._running:
                    break
                if msg["type"] != "pmessage":
                    continue
                try:
                    data = json.loads(msg["data"])
                    channel: str = msg["channel"]

                    # 解析频道:
                    # "user:order_update:{oid}" — orderUpdates 用 oid 作为后缀
                    # "user:fill:{wallet}" — userFills 用 wallet 地址作为后缀
                    if channel.startswith("user:order_update:"):
                        await self._handle_order_update(data)
                    elif channel.startswith("user:fill:"):
                        address = channel[len("user:fill:"):]
                        await self._handle_fill(address, data)
                except json.JSONDecodeError:
                    logger.warning(f"无效 JSON: {msg['data'][:100]}")
                except Exception as e:
                    logger.exception(f"处理订单更新消息异常: {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.exception(f"OrderUpdateSubscriber 监听异常: {e}")

    async def _handle_order_update(self, data: dict):
        """处理订单状态更新"""
        oid = data.get("oid")
        if oid is None:
            logger.warning(f"order_update 缺少 oid: {data}")
            return

        order_id_str = str(oid)
        hl_status = data.get("status", "")
        mapped_status = _STATUS_MAP.get(hl_status)
        if mapped_status is None:
            logger.warning(f"未知订单状态: {hl_status}, oid={oid}")
            return

        orig_sz = data.get("orig_sz", "0")
        sz = data.get("sz", "0")

        async with AsyncSessionLocal() as db:
            # 查找 HLOrder
            result = await db.execute(
                select(HLOrder).where(HLOrder.order_id == order_id_str)
            )
            hl_order = result.scalar_one_or_none()

            # 找不到则延迟重试一次（订单可能还未入库）
            if hl_order is None:
                await asyncio.sleep(2)
                result = await db.execute(
                    select(HLOrder).where(HLOrder.order_id == order_id_str)
                )
                hl_order = result.scalar_one_or_none()

            if hl_order is None:
                logger.debug(f"未找到订单记录，跳过: order_id={order_id_str}")
                return

            # 更新状态和成交量
            hl_order.status = mapped_status
            filled_size = Decimal(orig_sz) - Decimal(sz)
            hl_order.filled_size = float(filled_size)

            await db.commit()
            logger.debug(
                f"订单状态更新: order_id={order_id_str}, "
                f"status={mapped_status}, filled_size={filled_size}"
            )

    async def _handle_fill(self, address: str, data: dict):
        """处理成交记录"""
        # 1. 解析 user_id
        user_id = await self._resolve_user_id(address)
        if user_id is None:
            logger.warning(f"无法解析 user_id: wallet_address={address}")
            return

        # 2. 创建 HLTrade
        closed_pnl_raw = data.get("closed_pnl")
        closed_pnl = None
        if closed_pnl_raw and closed_pnl_raw != "0.0":
            closed_pnl = float(Decimal(closed_pnl_raw))

        hl_trade = HLTrade(
            trade_id=str(data["tid"]),
            order_id=str(data["oid"]),
            symbol=data["coin"],
            side=data["side"].upper(),
            size=float(Decimal(data["sz"])),
            price=float(Decimal(data["px"])),
            fee=float(Decimal(data.get("fee", "0"))),
            tx_hash=data.get("hash"),
            closed_pnl=closed_pnl,
            direction=data.get("dir"),
            user_id=user_id,
            wallet_address=address,
        )

        # 3. 插入成交记录（trade_id 有唯一约束）
        trade_inserted = False
        async with AsyncSessionLocal() as db:
            try:
                db.add(hl_trade)
                await db.commit()
                trade_inserted = True
                logger.debug(
                    f"成交记录已创建: trade_id={hl_trade.trade_id}, "
                    f"order_id={hl_trade.order_id}, coin={hl_trade.symbol}"
                )
            except IntegrityError:
                await db.rollback()
                logger.debug(f"成交记录已存在，跳过: trade_id={hl_trade.trade_id}")

        # 4. 只有 trade 真正插入成功时才更新 order fill（重复消息不重复累加）
        if trade_inserted:
            await self._update_order_fill(data)

    async def _update_order_fill(self, data: dict):
        """根据成交数据更新关联 HLOrder 的 filled_size 和 average_price"""
        order_id_str = str(data["oid"])
        fill_sz = Decimal(data["sz"])
        fill_px = Decimal(data["px"])

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HLOrder).where(HLOrder.order_id == order_id_str)
            )
            hl_order = result.scalar_one_or_none()
            if hl_order is None:
                return

            old_filled = Decimal(str(hl_order.filled_size or 0))
            old_avg = Decimal(str(hl_order.average_price)) if hl_order.average_price else None

            new_filled = old_filled + fill_sz
            if old_avg is None:
                new_avg = fill_px
            else:
                new_avg = (old_filled * old_avg + fill_sz * fill_px) / new_filled

            hl_order.filled_size = float(new_filled)
            hl_order.average_price = float(new_avg)
            await db.commit()

    async def _resolve_user_id(self, address: str) -> Optional[int]:
        """根据钱包地址解析 user_id，优先使用内存缓存"""
        cached = self._wallet_user_cache.get(address)
        if cached is not None:
            return cached

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HLUserWallet.user_id).where(
                    HLUserWallet.wallet_address == address
                )
            )
            user_id = result.scalar_one_or_none()

        if user_id is not None:
            self._wallet_user_cache[address] = user_id
        return user_id


_order_update_subscriber: Optional[OrderUpdateSubscriber] = None


def get_order_update_subscriber() -> OrderUpdateSubscriber:
    """获取订单更新订阅器单例"""
    global _order_update_subscriber
    if _order_update_subscriber is None:
        _order_update_subscriber = OrderUpdateSubscriber()
    return _order_update_subscriber
