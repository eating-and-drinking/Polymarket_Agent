"""Redis Pub/Sub 发布器"""

from datetime import datetime
from typing import Optional

from ..core.redis import publish
from ..schemas.kol import KolTradeEvent
from ..schemas.order import OrderUpdateEvent, UserFillEvent
from loguru import logger


class SignalPublisher:
    """交易信号发布器

    负责将 KOL 交易信号发布到 Redis Pub/Sub
    """

    def __init__(self) -> None:
        self._enabled = True

    @property
    def enabled(self) -> bool:
        return self._enabled

    def disable(self) -> None:
        """禁用发布器"""
        self._enabled = False
        logger.info("SignalPublisher 已禁用")

    def enable(self) -> None:
        """启用发布器"""
        self._enabled = True
        logger.info("SignalPublisher 已启用")

    async def publish_trade_signal(self, event: KolTradeEvent) -> None:
        """发布交易信号

        Args:
            event: KOL 交易事件
        """
        if not self._enabled:
            logger.debug(f"SignalPublisher 已禁用，跳过发布 kol_id={event.kol_id}")
            return

        # 频道用 kol_id 或 wallet
        channel_key = event.kol_id if event.kol_id else event.wallet
        channel = f"kol:signal:{channel_key}"

        message = {
            "type": "trade_signal",
            "platform": event.platform,
            "kol_id": event.kol_id,
            "wallet": event.wallet,
            "coin": event.coin,
            "side": event.side,
            "sz": event.sz,
            "px": event.px,
            "value": event.value,
            "tid": event.tid,
            "hash": event.hash,
            "time": event.time,
        }

        await publish(channel, message)
        logger.debug(
            f"发布交易信号: platform={event.platform}, "
            f"kol_id={event.kol_id}, wallet={event.wallet}, "
            f"{event.side} {event.sz} {event.coin} @ {event.px}"
        )

    async def publish_trade_status(
        self,
        kol_id: int,
        trade_id: str,
        status: str,
        order_id: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """发布交易状态更新

        Args:
            kol_id: KOL ID
            trade_id: 交易 ID
            status: 状态 (filled, failed, cancelled)
            order_id: 交易所订单 ID
            error: 错误信息
        """
        if not self._enabled:
            return

        channel = f"kol:trade:status:{trade_id}"

        message = {
            "type": "trade_status",
            "kol_id": kol_id,
            "trade_id": trade_id,
            "status": status,
            "order_id": order_id,
            "error": error,
            "timestamp": datetime.now().timestamp(),
        }

        await publish(channel, message)
        logger.debug(f"发布交易状态: trade_id={trade_id}, status={status}")

    async def publish_order_update(self, event: OrderUpdateEvent) -> None:
        """发布订单状态更新

        注意: orderUpdates WS 消息不包含 wallet 地址，使用 oid 作为频道后缀。
        Backend 通过 oid 查找 HLOrder 获取 wallet。

        Args:
            event: 订单状态更新事件
        """
        if not self._enabled:
            return

        channel = f"user:order_update:{event.oid}"
        message = event.model_dump()
        await publish(channel, message)
        logger.debug(f"发布订单更新: oid={event.oid}, coin={event.coin}, status={event.status}")

    async def publish_user_fill(self, event: UserFillEvent) -> None:
        """发布用户成交

        Args:
            event: 用户成交事件
        """
        if not self._enabled:
            return

        channel = f"user:fill:{event.wallet}"
        message = event.model_dump()
        await publish(channel, message)
        logger.debug(
            f"发布成交: wallet={event.wallet[:10]}..., tid={event.tid}, "
            f"{event.side} {event.sz} {event.coin} @ {event.px}"
        )


# 全局实例
_signal_publisher: Optional[SignalPublisher] = None


def get_signal_publisher() -> SignalPublisher:
    """获取信号发布器单例"""
    global _signal_publisher
    if _signal_publisher is None:
        _signal_publisher = SignalPublisher()
    return _signal_publisher
