"""KOL 变更通知服务

为跟单配置变更时，通知 follower 服务
- kol:add: 有用户开始跟单某个 KOL
- kol:remove: 所有用户都停止跟单某个 KOL
- wallet:add: 有用户注册新钱包
- wallet:remove: 有用户注销钱包

同时维护 Redis 数据集供 follower 启动时快速加载:
- follower:kol_accounts  Hash (field=kol_id, value=JSON)
- follower:user_wallets   Set  (member=wallet_address)
"""
import asyncio
import json
import logging
import threading
from typing import Optional

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import (
    BinanceKolAccount,
    CopyStatus,
    GateKolAccount,
    HLCopyConfig,
    HLWallet,
)
from app.utils.encryption import encryption_service

logger = logging.getLogger(__name__)

# Redis 数据集 key
FOLLOWER_KOL_ACCOUNTS_KEY = "follower:kol_accounts"
FOLLOWER_USER_WALLETS_KEY = "follower:user_wallets"

_notification_loop: Optional[asyncio.AbstractEventLoop] = None
_notification_thread: Optional[threading.Thread] = None
_notification_loop_lock = threading.Lock()


def _ensure_notification_loop() -> asyncio.AbstractEventLoop:
    """为同步调用方提供可复用的后台事件循环。"""
    global _notification_loop, _notification_thread

    with _notification_loop_lock:
        if _notification_loop and _notification_loop.is_running():
            return _notification_loop

        loop_ready = threading.Event()

        def _run_loop():
            global _notification_loop

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _notification_loop = loop
            loop_ready.set()
            loop.run_forever()

        _notification_thread = threading.Thread(
            target=_run_loop,
            name="kol-notification-loop",
            daemon=True,
        )
        _notification_thread.start()

    loop_ready.wait(timeout=1)
    if not _notification_loop or not _notification_loop.is_running():
        raise RuntimeError("notification event loop start failed")

    return _notification_loop


async def _has_active_config(
    db: AsyncSession,
    kol_id: int,
    platform: str
) -> bool:
    """检查 KOL 是否还有活跃的跟单配置"""
    if platform == "hyperliquid":
        query = select(func.count(HLCopyConfig.id)).where(
            HLCopyConfig.wallet_id == kol_id,
            HLCopyConfig.source_platform == "hyperliquid",
            HLCopyConfig.status.notin_([CopyStatus.PAUSED.value, CopyStatus.STOPPED.value])
        )
    elif platform == "binance":
        query = select(func.count(HLCopyConfig.id)).where(
            HLCopyConfig.kol_account_id == kol_id,
            HLCopyConfig.source_platform == "binance",
            HLCopyConfig.status.notin_([CopyStatus.PAUSED.value, CopyStatus.STOPPED.value])
        )
    elif platform == "gate":
        query = select(func.count(HLCopyConfig.id)).where(
            HLCopyConfig.kol_account_id == kol_id,
            HLCopyConfig.source_platform == "gate",
            HLCopyConfig.status.notin_([CopyStatus.PAUSED.value, CopyStatus.STOPPED.value])
        )
    else:
        return False

    result = await db.execute(query)
    count = result.scalar()
    return count > 0


async def _get_kol_account(
    db: AsyncSession,
    kol_id: int,
    platform: str
):
    """获取 KOL 账户信息"""
    if platform == "hyperliquid":
        result = await db.execute(select(HLWallet).where(HLWallet.id == kol_id))
        return result.scalar_one_or_none()
    elif platform == "binance":
        result = await db.execute(select(BinanceKolAccount).where(BinanceKolAccount.id == kol_id))
        return result.scalar_one_or_none()
    elif platform == "gate":
        result = await db.execute(select(GateKolAccount).where(GateKolAccount.id == kol_id))
        return result.scalar_one_or_none()
    else:
        return None


async def notify_kol_change_async(
    kol_id: int,
    platform: str,
    action: str = "config_changed"
) -> Optional[str]:
    """通知 KOL 变更 (异步版本，自己创建 session)

    通知 Follower 服务哪个 KOL 需要监控（kol:add/kol:remove）。
    SignalSubscriber 会在收到信号后自己查找对应的跟单配置。

    Args:
        kol_id: KOL ID (HL wallet.id 或 BN account.id)
        platform: 平台 (hyperliquid / binance)
        action: 触发动作 (create/stop/pause/resume/delete)

    Returns:
        发送的事件类型 (kol:add / kol:remove) 或 None
    """
    async with AsyncSessionLocal() as db:
        try:
            has_active = await _has_active_config(db, kol_id, platform)

            if has_active:
                # 有活跃配置，发送 kol:add（通知 Follower 开始监控）
                kol_account = await _get_kol_account(db, kol_id, platform)
                if not kol_account:
                    logger.warning(f"notify_kol_change: KOL {kol_id} 不存在")
                    return None

                if platform == "hyperliquid":
                    msg = {
                        "type": "kol:add",
                        "id": kol_id,
                        "platform": platform,
                        "kol_address": kol_account.address,
                        "is_active": kol_account.is_active,
                        "is_testnet": False,
                    }
                else:
                    # Binance/Gate 需要解密 api_key
                    decrypted_api_key = None
                    decrypted_api_secret = None
                    if kol_account.api_key:
                        try:
                            decrypted_api_key = encryption_service.decrypt(kol_account.api_key)
                        except Exception:
                            pass
                    if kol_account.api_secret:
                        try:
                            decrypted_api_secret = encryption_service.decrypt(kol_account.api_secret)
                        except Exception:
                            pass

                    msg = {
                        "type": "kol:add",
                        "id": kol_id,
                        "platform": platform,
                        "api_key": decrypted_api_key,
                        "api_secret": decrypted_api_secret,
                        "is_active": kol_account.is_active,
                        "is_testnet": kol_account.is_testnet,
                    }

                # 更新 Redis 数据集
                dataset_value = {k: v for k, v in msg.items() if k != "type"}
                await redis_client.hset(
                    FOLLOWER_KOL_ACCOUNTS_KEY,
                    mapping={str(kol_id): json.dumps(dataset_value)},
                )

                await redis_client.publish("kol:add", msg)
                logger.info(f"发送 kol:add: kol_id={kol_id}, platform={platform}, action={action}")
                return "kol:add"

            else:
                # 无活跃配置，发送 kol:remove（通知 Follower 停止监控）
                msg = {
                    "type": "kol:remove",
                    "kol_id": kol_id,
                    "platform": platform,
                }

                # 更新 Redis 数据集
                await redis_client.hdel(FOLLOWER_KOL_ACCOUNTS_KEY, str(kol_id))

                await redis_client.publish("kol:remove", msg)
                logger.info(f"发送 kol:remove: kol_id={kol_id}, platform={platform}, action={action}")
                return "kol:remove"

        except Exception as e:
            logger.exception(f"notify_kol_change 失败: kol_id={kol_id}, error={e}")
            return None


def notify_kol_change(
    kol_id: int,
    platform: str,
    action: str = "config_changed"
) -> None:
    """通知 KOL 变更 (同步版本，在后台运行)

    从同步 endpoint 调用，创建 asyncio task 在后台执行
    """
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(notify_kol_change_async(kol_id, platform, action))
    except RuntimeError as e:
        try:
            loop = _ensure_notification_loop()
            asyncio.run_coroutine_threadsafe(
                notify_kol_change_async(kol_id, platform, action),
                loop,
            )
        except Exception as inner_e:
            logger.warning(f"notify_kol_change 创建任务失败: kol_id={kol_id}, error={inner_e or e}")


async def notify_wallet_event_async(
    wallet_address: str,
    event_type: str,
) -> Optional[str]:
    """通知钱包变更 (异步版本)

    通知 Follower 服务有新钱包需要监控。

    Args:
        wallet_address: 钱包地址
        event_type: "wallet:add" / "wallet:remove"

    Returns:
        发送的事件类型 或 None
    """
    try:
        addr = wallet_address.lower()
        msg = {
            "type": event_type,
            "wallet_address": addr,
        }

        # 更新 Redis 数据集
        if event_type == "wallet:add":
            await redis_client.sadd(FOLLOWER_USER_WALLETS_KEY, addr)
        elif event_type == "wallet:remove":
            await redis_client.srem(FOLLOWER_USER_WALLETS_KEY, addr)

        channel = event_type
        await redis_client.publish(channel, msg)
        logger.info(f"发送 {channel}: wallet_address={addr}")
        return event_type
    except Exception as e:
        logger.exception(f"notify_wallet_event 失败: wallet_address={wallet_address}, error={e}")
        return None


def notify_wallet_event(
    wallet_address: str,
    event_type: str = "wallet:add",
) -> None:
    """通知钱包变更 (同步版本，在后台运行)

    从同步 endpoint 调用，创建 asyncio task 在后台执行
    """
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(notify_wallet_event_async(wallet_address, event_type))
    except RuntimeError as e:
        try:
            loop = _ensure_notification_loop()
            asyncio.run_coroutine_threadsafe(
                notify_wallet_event_async(wallet_address, event_type),
                loop,
            )
        except Exception as inner_e:
            logger.warning(f"notify_wallet_event 创建任务失败: wallet_address={wallet_address}, error={inner_e or e}")
