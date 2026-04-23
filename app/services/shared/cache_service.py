"""缓存服务 - 统一管理持仓、订单等数据缓存"""
import random
from typing import Dict, Optional, Callable
from datetime import datetime, timedelta
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class CacheService:
    """缓存服务 - 提供智能缓存功能"""
    
    def __init__(self):
        self.cache_config = {
            'position': {'ttl': 30, 'key_prefix': 'cache:position'},      # 持仓缓存30秒
            'account': {'ttl': 60, 'key_prefix': 'cache:account'},        # 账户信息缓存60秒
            'commission_rate': {'ttl': 3600, 'key_prefix': 'cache:rate'}, # 手续费率缓存1小时
            'whale_portfolio': {'ttl': 300, 'key_prefix': 'cache:whale_portfolio'},  # 鲸鱼用户数据缓存5分钟
            'whale_stats': {'ttl': 3600, 'key_prefix': 'cache:whale_stats'},  # 主力总持缓存1小时
            'wallet_discover': {'ttl': 3600, 'key_prefix': 'cache:wallet_discover'},  # 发现钱包缓存1小时
        }
    
    async def get_or_fetch(
        self,
        cache_type: str,
        key: str,
        fetch_func: Callable,
        *args,
        **kwargs
    ) -> Optional[Dict]:
        """智能缓存获取"""
        try:
            config = self.cache_config.get(cache_type)
            if not config:
                logger.warning(f"未知的缓存类型: {cache_type}")
                return await fetch_func(*args, **kwargs)

            cache_key = f"{config['key_prefix']}:{key}"

            # 尝试从缓存获取
            cached_data = await redis_client.get(cache_key)
            if cached_data:
                logger.debug(f"缓存命中: {cache_key}")
                return cached_data

            # 缓存未命中，调用函数获取
            logger.debug(f"缓存未命中，获取新数据: {cache_key}")
            data = await fetch_func(*args, **kwargs)

            # 存入缓存（异步，不阻塞），添加随机延迟避免同时过期
            if data:
                # 基础 TTL 的 80%-120% 作为实际过期时间
                base_ttl = config['ttl']
                jitter_ttl = int(base_ttl * (0.8 + random.random() * 0.4))
                await redis_client.setex(cache_key, jitter_ttl, data)
                logger.debug(f"已缓存数据: {cache_key}, TTL={jitter_ttl}秒")

            return data

        except Exception as e:
            logger.warning(f"缓存操作失败: {e}，直接调用函数")
            # 缓存失败不影响业务，直接调用原函数
            return await fetch_func(*args, **kwargs)

    async def get_or_fetch_tuple(
        self,
        cache_type: str,
        key: str,
        fetch_func: Callable,
        *args,
        **kwargs
    ) -> tuple:
        """智能缓存获取 - 支持返回 tuple 类型（如钱包列表和总数）"""
        try:
            config = self.cache_config.get(cache_type)
            if not config:
                logger.warning(f"未知的缓存类型: {cache_type}")
                return await fetch_func(*args, **kwargs)

            cache_key = f"{config['key_prefix']}:{key}"

            # 尝试从缓存获取
            cached_data = await redis_client.get(cache_key)
            if cached_data:
                logger.debug(f"缓存命中: {cache_key}")
                # 缓存中存储的是 dict，需转回 tuple: (data, total)
                if isinstance(cached_data, dict) and "data" in cached_data and "total" in cached_data:
                    return cached_data["data"], cached_data["total"]
                return cached_data

            # 缓存未命中，调用函数获取
            logger.debug(f"缓存未命中，获取新数据: {cache_key}")
            data = await fetch_func(*args, **kwargs)

            # 存入缓存
            if data:
                base_ttl = config['ttl']
                jitter_ttl = int(base_ttl * (0.8 + random.random() * 0.4))
                await redis_client.setex(cache_key, jitter_ttl, data)
                logger.debug(f"已缓存数据: {cache_key}, TTL={jitter_ttl}秒")

            return data

        except Exception as e:
            logger.warning(f"缓存操作失败: {e}，直接调用函数")
            return await fetch_func(*args, **kwargs)
    
    async def invalidate(self, cache_type: str, key: str):
        """主动失效缓存"""
        try:
            config = self.cache_config.get(cache_type)
            if config:
                cache_key = f"{config['key_prefix']}:{key}"
                await redis_client.delete(cache_key)
                logger.debug(f"已清除缓存: {cache_key}")
        except Exception as e:
            logger.warning(f"清除缓存失败: {e}")
    
    async def get_position_cached(
        self,
        binance_service,
        symbol: str,
        api_key: str,
        secret_key: str
    ) -> Dict:
        """获取持仓信息"""
        # 使用 api_key 的后8位作为缓存键（避免泄露完整密钥）
        key_suffix = api_key[-8:] if len(api_key) >= 8 else api_key
        cache_key = f"{symbol}:{key_suffix}"
        
        return await self.get_or_fetch(
            cache_type='position',
            key=cache_key,
            fetch_func=binance_service.get_position_info,
            symbol=symbol,
            api_key=api_key,
            secret_key=secret_key
        )
    
    async def get_all_positions_cached(
        self,
        binance_service,
        api_key: str,
        secret_key: str
    ) -> list:
        """ 获取所有持仓"""
        key_suffix = api_key[-8:] if len(api_key) >= 8 else api_key
        cache_key = f"all:{key_suffix}"
        
        return await self.get_or_fetch(
            cache_type='position',
            key=cache_key,
            fetch_func=binance_service.get_all_positions,
            api_key=api_key,
            secret_key=secret_key
        )


# 全局实例
cache_service = CacheService()
