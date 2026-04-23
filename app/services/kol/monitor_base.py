"""
监控服务抽象基类

所有平台的小号监控服务都应继承此基类
"""
from abc import ABC, abstractmethod
from typing import Set, Any


class BaseMonitorService(ABC):
    """监控服务抽象基类"""

    @property
    @abstractmethod
    def platform(self) -> str:
        """平台标识 (binance, gate, okx, bybit...)"""
        pass

    @abstractmethod
    async def add_kol(
        self,
        kol_id: int,
        api_key: str,
        api_secret: str,
        is_testnet: bool,
        config: dict
    ) -> bool:
        """添加小号到监控
        
        Args:
            kol_id: 小号 ID
            api_key: API Key (已解密)
            api_secret: API Secret (已解密)
            is_testnet: 是否测试网
            config: 平台特定配置
            
        Returns:
            bool: 是否成功
        """
        pass

    @abstractmethod
    async def remove_kol(self, kol_id: int) -> bool:
        """从小号监控中移除
        
        Args:
            kol_id: 小号 ID
            
        Returns:
            bool: 是否成功
        """
        pass

    @abstractmethod
    async def start(self):
        """启动监控服务"""
        pass

    @abstractmethod
    async def stop(self):
        """停止监控服务"""
        pass

    @abstractmethod
    def get_kol_account_ids(self) -> Set[int]:
        """获取当前监控的小号 ID 集合"""
        pass

    @abstractmethod
    def get_stats(self) -> dict:
        """获取监控服务统计信息"""
        pass
