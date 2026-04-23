"""
KOL 监控统一管理器

负责管理所有平台的监控服务，提供统一的接口
"""
import logging
from typing import Dict, Optional, Set

from app.services.kol.monitor_base import BaseMonitorService
from app.services.shared.kol_distributed_lock import KolDistributedLock
from app.models.kol_models import KolAccount
from app.core.database import AsyncSessionLocal
from sqlalchemy import select
from app.utils.encryption import encryption_service

logger = logging.getLogger(__name__)


class KolMonitorManager:
    """小号监控统一管理器"""

    def __init__(self):
        self._services: Dict[str, BaseMonitorService] = {}
        self._distributed_lock: Optional[KolDistributedLock] = None

    def register_service(self, service: BaseMonitorService):
        """注册平台监控服务"""
        self._services[service.platform] = service
        logger.info(f"注册平台监控服务: {service.platform}")

    def set_distributed_lock(self, lock: KolDistributedLock):
        """设置分布式锁"""
        self._distributed_lock = lock

    async def add_kol(
        self,
        kol_id: int,
        platform: str,
        api_key_encrypted: str,
        api_secret_encrypted: str,
        is_testnet: bool,
        platform_config: dict
    ) -> bool:
        """添加小号到监控
        
        Args:
            kol_id: 小号 ID
            platform: 平台标识
            api_key_encrypted: 加密的 API Key
            api_secret_encrypted: 加密的 API Secret
            is_testnet: 是否测试网
            platform_config: 平台特定配置
            
        Returns:
            bool: 是否成功
        """
        if platform not in self._services:
            logger.error(f"不支持的平台: {platform}")
            return False

        kol_id_str = str(kol_id)

        # 获取分布式锁
        if self._distributed_lock:
            if not await self._distributed_lock.acquire(kol_id_str, platform):
                holder = await self._distributed_lock.get_lock_holder(kol_id_str, platform)
                logger.warning(f"无法获取锁，小号 {platform}:{kol_id} 已被 {holder} 监控")
                return False

        # 解密凭证
        try:
            api_key = encryption_service.decrypt_if_needed(api_key_encrypted)
            api_secret = encryption_service.decrypt_if_needed(api_secret_encrypted)
        except Exception as e:
            logger.exception(f"解密凭证失败: {e}")
            if self._distributed_lock:
                await self._distributed_lock.release(kol_id_str, platform)
            return False

        # 调用对应平台服务
        try:
            success = await self._services[platform].add_kol(
                kol_id, api_key, api_secret, is_testnet, platform_config
            )

            if not success:
                # 失败时释放锁
                if self._distributed_lock:
                    await self._distributed_lock.release(kol_id_str, platform)
                return False

            return True

        except Exception as e:
            logger.exception(f"添加小号失败: {platform}:{kol_id} - {e}")
            if self._distributed_lock:
                await self._distributed_lock.release(kol_id_str, platform)
            return False

    async def remove_kol(self, kol_id: int, platform: str) -> bool:
        """移除小号监控
        
        Args:
            kol_id: 小号 ID
            platform: 平台标识
            
        Returns:
            bool: 是否成功
        """
        if platform not in self._services:
            return False

        kol_id_str = str(kol_id)

        try:
            success = await self._services[platform].remove_kol(kol_id)

            # 无论成功与否都释放锁
            if self._distributed_lock and success:
                await self._distributed_lock.release(kol_id_str, platform)

            return success

        except Exception as e:
            logger.exception(f"移除小号失败: {platform}:{kol_id} - {e}")
            if self._distributed_lock:
                await self._distributed_lock.release(kol_id_str, platform)
            return False

    async def load_all_from_db(self):
        """从数据库加载所有活跃小号"""
        logger.info("从数据库加载所有活跃小号...")

        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(KolAccount).where(KolAccount.is_active == True)
            )
            kol_accounts = result.scalars().all()

            loaded_count = 0
            failed_count = 0

            for kol in kol_accounts:
                success = await self.add_kol(
                    kol.id,
                    kol.platform,
                    kol.api_key,
                    kol.api_secret,
                    kol.is_testnet,
                    kol.platform_config or {}
                )

                if success:
                    loaded_count += 1
                    logger.info(f"加载小号: {kol.platform}:{kol.id} - {kol.name}")
                else:
                    failed_count += 1
                    logger.warning(f"加载小号失败: {kol.platform}:{kol.id}")

            logger.info(f"小号加载完成: 成功 {loaded_count}, 失败 {failed_count}")

    def get_service(self, platform: str) -> Optional[BaseMonitorService]:
        """获取指定平台的服务"""
        return self._services.get(platform)

    def get_all_platforms(self) -> Set[str]:
        """获取所有已注册的平台"""
        return set(self._services.keys())


# 全局单例
_manager: Optional[KolMonitorManager] = None


def get_kol_monitor_manager() -> KolMonitorManager:
    """获取全局 KolMonitorManager 单例"""
    global _manager
    if _manager is None:
        _manager = KolMonitorManager()
    return _manager
