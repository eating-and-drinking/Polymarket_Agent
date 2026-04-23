"""Redis 后台任务辅助模块

提供可靠的后台任务执行机制，确保 Redis 操作不会被垃圾回收。
"""

import logging

from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)


async def save_position_background(wallet: str, coin: str, size: float) -> None:
    """后台保存持仓到 Redis

    Args:
        wallet: KOL 钱包地址
        coin: 币种
        size: 持仓数量
    """
    try:
        cache_key = f"kol_positions:{wallet}"
        # 显式转换为字符串存储
        await redis_client.hset(cache_key, {coin: str(size)})
        await redis_client.expire(cache_key, 2592000)  # 30天过期
        logger.debug(f"后台保存持仓: wallet={wallet[:8]}..., coin={coin}, size={size}")
    except Exception as e:
        logger.exception(f"后台保存持仓失败: wallet={wallet[:8]}..., coin={coin} - {e}")
