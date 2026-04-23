"""会员支付金额管理器"""
import asyncio
import time
import random
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_

from app.core.database import get_db
from app.core.redis_client import redis_client
from app.models.hyperliquid_premium import HLPremiumOrder
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

class PremiumAmountManager:
    """支付金额管理器"""
    
    def __init__(self):
        # 金额范围配置
        self.min_amount = 0.0001  # 最小金额
        self.max_amount = 0.9999  # 最大金额
        self.step = 0.0001        # 步长
        
        self.payment_duration = 30    # 支付窗口30分钟
        self.reuse_duration = 35      # 金额重用35分钟（比支付窗口多5分钟缓冲）
        
        # Redis键前缀
        self.redis_prefix = "premium_amount_lock"
        
    def _generate_amount_sequence(self) -> List[float]:
        """生成金额序列 0.0001 -> 0.9999"""
        amounts = []
        current = self.min_amount
        
        while current <= self.max_amount:
            amounts.append(round(current, 4))
            current += self.step
            
        return amounts
    
    async def _is_amount_available(self, amount: float, db: Session) -> bool:
        """检查金额是否可用（35分钟内未被使用）"""
        cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=self.reuse_duration)
        
        # 检查数据库中是否有35分钟内使用该金额的订单
        amount_pattern = f"%.{amount:.4f}"[2:]  # 提取 ".0001" 部分
        
        recent_order = db.query(HLPremiumOrder).filter(
            and_(
                HLPremiumOrder.payment_amount.like(f"%{amount_pattern}"),
                HLPremiumOrder.created_at > cutoff_time,
                or_(
                    HLPremiumOrder.status == "pending",
                    HLPremiumOrder.status == "completed"
                )
            )
        ).first()
        
        return recent_order is None
    
    async def _lock_amount_in_redis(self, amount: float, duration_minutes: int) -> bool:
        """在Redis中锁定金额 - 使用原子操作防止并发冲突"""
        key = f"{self.redis_prefix}:{amount:.4f}"
        
        try:
            result = await redis_client.set(
                key,
                datetime.now(timezone.utc).isoformat(),
                nx=True,  # NX: 仅当key不存在时设置
                ex=duration_minutes * 60  # EX: 过期时间（秒）
            )
            # result 为 True 表示设置成功，False 表示key已存在
            return result is True
        except Exception as e:
            logger.exception(f"Redis锁定金额失败 {amount}: {e}")
            return False
    
    async def allocate_payment_amount(self, base_price: float, db: Session) -> Optional[str]:
        """分配支付金额"""

        priority_amounts = [round(0.0001 + i * 0.0001, 4) for i in range(100)]
        
        logger.debug(f"优先检查金额范围 0.0001-0.0100")
        for amount in priority_amounts:
            if await self._is_amount_available(amount, db):
                if await self._lock_amount_in_redis(amount, self.reuse_duration):
                    logger.info(f"分配优先金额: {amount:.4f}")
                    return f"{amount:.4f}"
        
        logger.debug(f"优先范围已满，使用随机策略")
        
        # 生成随机金额序列，避免顺序遍历
        extended_amounts = []
        for _ in range(100):  # 只尝试100次随机
            amount = round(random.uniform(0.0011, 0.09), 4)  # 限制最大0.09，0.1位是备用
            if amount not in extended_amounts:
                extended_amounts.append(amount)
        
        for amount in extended_amounts:
            if await self._is_amount_available(amount, db):
                if await self._lock_amount_in_redis(amount, self.reuse_duration):
                    logger.info(f"分配随机金额: {amount:.4f}")
                    return f"{amount:.4f}"
        
        # 使用时间戳+随机数生成唯一金额，并加锁
        for retry in range(10):  # 最多重试10次
            timestamp_suffix = str(int(time.time() * 10000) + random.randint(0, 999))[-4:]
            fallback_amount = round(float(f"0.{timestamp_suffix}"), 4)
            
            # 兜底金额也需要加锁，防止并发冲突
            if await self._lock_amount_in_redis(fallback_amount, self.reuse_duration):
                logger.info(f"使用时间戳兜底金额: {fallback_amount:.4f}")
                return f"{fallback_amount:.4f}"
        
        # 极端情况：生成一个带毫秒的唯一金额
        unique_amount = round(0.1 + (time.time() % 0.8999), 4)
        logger.warning(f"使用极端兜底金额: {unique_amount:.4f}")
        return f"{unique_amount:.4f}"
    
    async def release_amount_lock(self, amount: str):
        """释放金额锁定（订单过期时调用）"""
        try:
            key = f"{self.redis_prefix}:{amount}"
            await redis_client.delete(key)
            logger.debug(f"释放金额锁定: {amount}")
        except Exception as e:
            logger.exception(f"释放金额锁定失败 {amount}: {e}")
    
    async def cleanup_expired_locks(self):
        """清理过期的金额锁定（定时任务）"""
        try:
            pattern = f"{self.redis_prefix}:*"
            keys = await redis_client.keys(pattern)
            
            if keys:
                logger.info(f"检查 {len(keys)} 个金额锁定")
                
        except Exception as e:
            logger.exception(f"清理过期锁定失败: {e}")
    
    def generate_payment_expires_at(self) -> datetime:
        """生成支付过期时间（30分钟）"""
        return datetime.utcnow() + timedelta(minutes=self.payment_duration)
    
    async def get_amount_usage_stats(self, db: Session) -> dict:
        """获取金额使用统计"""
        try:
            # 统计各金额范围的使用情况
            stats = {
                "priority_range_0001_001": 0,
                "extended_range_001_999": 0,
                "total_active_orders": 0,
                "available_amounts": 0
            }
            
            # 查询活跃订单
            active_orders = db.query(HLPremiumOrder).filter(
                HLPremiumOrder.status == "pending"
            ).all()
            
            stats["total_active_orders"] = len(active_orders)
            
            for order in active_orders:
                amount = float(order.payment_amount)
                if 0.0001 <= amount <= 0.001:
                    stats["priority_range_0001_001"] += 1
                elif amount > 0.001:
                    stats["extended_range_001_999"] += 1
            
            # 估算可用金额数
            total_amounts = len(self._generate_amount_sequence())
            stats["available_amounts"] = total_amounts - stats["total_active_orders"]
            
            return stats
            
        except Exception as e:
            logger.exception(f"获取金额统计失败: {e}")
            return {}

# 全局实例
amount_manager = PremiumAmountManager()
