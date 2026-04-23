"""Hyperliquid 定时任务"""
import asyncio
import random
from datetime import datetime, timezone

from app.core.database import get_db
from app.models.hyperliquid_models import (
    HLUser,
    HLCopyConfig,
    CopyStatus,
    CopyPauseReason,
    get_copy_pause_reason_key,
)
from app.utils.logger import setup_logger
from app.core.redis_client import redis_client

logger = setup_logger(__name__)

_sync_task_running = False


async def check_premium_expiry():
    """定时检查会员过期并暂停跟单配置（每小时）"""
    while True:
        try:
            db = next(get_db())
            now = datetime.now(timezone.utc)
            
            expired_users = db.query(HLUser).filter(
                HLUser.is_premium == True,
                HLUser.premium_expires_at < now
            ).all()
            
            for user in expired_users:
                user.is_premium = False
                configs = db.query(HLCopyConfig).filter(
                    HLCopyConfig.user_id == user.id,
                    HLCopyConfig.status == CopyStatus.ACTIVE
                ).all()
                for config in configs:
                    config.status = CopyStatus.PAUSED
                    config.stopped_at = now
                    await redis_client.set(
                        get_copy_pause_reason_key(config.id),
                        CopyPauseReason.PREMIUM_EXPIRED.value
                    )
                logger.info(f"用户 {user.username} 会员过期，已暂停 {len(configs)} 个跟单配置")
                
            if expired_users:
                db.commit()
            db.close()
        except Exception as e:
            logger.exception(f"会员过期检查失败: {e}")
        
        await asyncio.sleep(3600)


async def start_scheduled_tasks(enable_data_sync: bool = False):
    """启动定时任务"""

    # 启动会员过期检查任务
    asyncio.create_task(check_premium_expiry())
