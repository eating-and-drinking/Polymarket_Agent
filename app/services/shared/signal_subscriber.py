"""Redis 信号订阅器

订阅 follower 发布的 kol:signal:* 频道，
接收并解析交易信号，转发到 SignalRouter。
"""
import asyncio
import json
from typing import Any, Optional
from loguru import logger
from sqlalchemy import select

from app.core.redis_client import redis_client
from app.core.database import AsyncSessionLocal
from app.services.hyperliquid.copy_trade.models import KolTrade


class SignalSubscriber:
    """订阅 kol:signal:* 频道，接收 follower 发布的交易信号"""

    _instance: Optional['SignalSubscriber'] = None

    def __init__(self):
        self._pubsub: Optional[Any] = None
        self._running = False
        self._listen_task: Optional[asyncio.Task] = None
        self._signal_router = None

    @classmethod
    def get_instance(cls) -> 'SignalSubscriber':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def signal_router(self):
        if self._signal_router is None:
            from app.services.hyperliquid.copy_trade.signal_router import get_signal_router
            self._signal_router = get_signal_router()
        return self._signal_router

    async def start(self):
        """启动订阅服务 - 订阅 kol:signal:* 所有频道"""
        self._pubsub = redis_client.pubsub()
        self._running = True

        # 使用 psubscribe 订阅 pattern，匹配所有 kol:signal:* 频道
        await self._pubsub.psubscribe("kol:signal:*")
        logger.info("SignalSubscriber 已启动，订阅 kol:signal:* 模式")

        self._listen_task = asyncio.create_task(self._listen_loop())
        logger.info("SignalSubscriber 订阅成功，等待消息...")

    async def stop(self):
        """停止订阅服务"""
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
        logger.info("SignalSubscriber 已停止")

    async def _listen_loop(self):
        """监听消息循环"""
        try:
            async for msg in self._pubsub.listen():
                if not self._running:
                    break
                # psubscribe 返回的消息 type 是 "pmessage"
                if msg["type"] == "pmessage":
                    try:
                        data = json.loads(msg["data"])
                        channel = msg["channel"]  # 实际的频道名，如 "kol:signal:0x123"
                        await self._on_message(channel, data)
                    except json.JSONDecodeError:
                        logger.warning(f"无效 JSON: {msg['data'][:100]}")
                    except Exception as e:
                        logger.exception(f"处理信号异常: {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.exception(f"SignalSubscriber 监听异常: {e}")

    async def _on_message(self, channel: str, data: dict):
        """处理收到的信号消息

        Args:
            channel: 频道名，如 "kol:signal:0x123" 或 "kol:signal:2"
            data: 信号数据
        """
        try:
            platform = data.get("platform", "hyperliquid")

            # 确定 is_buyer
            side = data.get("side", "")
            # 归一化：HL 原始为 "B"/"A"，Binance 为 "BUY"/"SELL"，兼容全部格式
            is_buyer = side.upper() in ("BUY", "B")
            side_converted = "B" if is_buyer else "A"

            # 转换数值字段
            try:
                size = float(data.get("sz", 0))
                price = float(data.get("px", 0))
                value = float(data.get("value", 0))
            except (ValueError, TypeError):
                logger.warning(f"数值转换失败: sz={data.get('sz')}, px={data.get('px')}")
                return

            # wallet 字段：HL=地址, BN=kol_{id}, Gate=gate_kol_{id}
            wallet = data.get("wallet", "")

            # 创建 KolTrade
            kol_trade = KolTrade(
                wallet=wallet,
                source=platform,
                coin=data.get("coin", ""),
                side=side_converted,
                size=size,
                price=price,
                value=value,
                tid=data.get("tid", 0),
                hash=data.get("hash", ""),
                time=data.get("time", 0),
                is_buyer=is_buyer,
            )

            # 获取 config_ids
            config_ids = await self._get_config_ids(wallet, platform)
            if not config_ids:
                logger.debug(f"无跟单配置: wallet={wallet}, platform={platform}")
                return

            # 发送到 SignalRouter
            result = await self.signal_router.process_trade(kol_trade, config_ids)
            if result.get("success"):
                logger.info(
                    f"信号已处理: platform={platform}, wallet={wallet}, "
                    f"coin={kol_trade.coin}, configs={len(config_ids)}"
                )
            else:
                logger.warning(f"信号处理失败: {result.get('error')}")

        except Exception as e:
            logger.exception(f"处理信号异常: {e}")

    async def _get_config_ids(self, wallet: str, platform: str) -> set:
        """根据 wallet 和 platform 获取跟单配置 IDs

        Args:
            wallet: KOL 标识 (HL: 0x..., BN: kol_{id}, Gate: gate_kol_{id})
            platform: 平台 (hyperliquid / binance / gate)

        Returns:
            活跃的跟单配置 ID 集合
        """
        from app.models.hyperliquid_models import HLCopyConfig, CopyStatus

        async with AsyncSessionLocal() as db:
            if platform == "hyperliquid":
                # HL: wallet 是钱包地址，需要转为 HLWallet.id
                wallet_id = await self._get_wallet_id(db, wallet)
                if not wallet_id:
                    return set()
                result = await db.execute(
                    select(HLCopyConfig.id).where(
                        HLCopyConfig.wallet_id == wallet_id,
                        HLCopyConfig.status == CopyStatus.ACTIVE,
                    )
                )
                return {row[0] for row in result.fetchall()}

            elif platform == "binance":
                # BN: wallet 格式为 "kol_{id}"
                parts = wallet.split("_")
                if len(parts) < 2:
                    return set()
                try:
                    kol_account_id = int(parts[1])
                except ValueError:
                    return set()
                result = await db.execute(
                    select(HLCopyConfig.id).where(
                        HLCopyConfig.source_platform == "binance",
                        HLCopyConfig.kol_account_id == kol_account_id,
                        HLCopyConfig.status == CopyStatus.ACTIVE,
                    )
                )
                return {row[0] for row in result.fetchall()}

            elif platform == "gate":
                # Gate: wallet 格式为 "gate_kol_{id}"
                parts = wallet.split("_")
                if len(parts) < 3:
                    return set()
                try:
                    kol_account_id = int(parts[2])
                except ValueError:
                    return set()
                result = await db.execute(
                    select(HLCopyConfig.id).where(
                        HLCopyConfig.source_platform == "gate",
                        HLCopyConfig.kol_account_id == kol_account_id,
                        HLCopyConfig.status == CopyStatus.ACTIVE,
                    )
                )
                return {row[0] for row in result.fetchall()}

            return set()

    async def _get_wallet_id(self, db, address: str) -> Optional[int]:
        """根据钱包地址获取 HLWallet.id"""
        from app.models.hyperliquid_models import HLWallet
        result = await db.execute(
            select(HLWallet.id).where(HLWallet.address == address.lower())
        )
        return result.scalar_one_or_none()


def get_signal_subscriber() -> SignalSubscriber:
    """获取信号订阅器单例"""
    return SignalSubscriber.get_instance()
