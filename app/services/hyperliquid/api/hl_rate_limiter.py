"""Hyperliquid API 频率限制器"""
import asyncio
import time
from typing import Dict, Optional, List, Tuple, Any
from dataclasses import dataclass, field
from enum import IntEnum
from collections import deque

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class Priority(IntEnum):
    """请求优先级"""
    CRITICAL = 0  # 必须执行 (限价单确认)
    HIGH = 1      # 高优先级 (缓存 miss)
    NORMAL = 2    # 普通 (定期刷新)
    LOW = 3       # 低优先级 (校准)


# API 权重配置
WEIGHTS = {
    "clearinghouseState": 2,
    "userFills": 20,
    "userFillsByTime": 20,
    "allMids": 20,
    "openOrders": 20,
    "meta": 20,
    "metaAndAssetCtxs": 20,
    "spotMeta": 20,
    "userRole": 60,
}

# 总权重限制
TOTAL_WEIGHT_LIMIT = 1200
WINDOW_SECONDS = 60


@dataclass
class WeightRecord:
    """权重记录"""
    timestamp: float
    weight: int
    request_type: str


class HLRateLimiter:
    """
    Hyperliquid API 频率限制器
    使用滑动窗口算法，支持优先级队列
    """
    
    def __init__(
        self,
        weight_limit: int = TOTAL_WEIGHT_LIMIT,
        window_seconds: int = WINDOW_SECONDS
    ):
        self.weight_limit = weight_limit
        self.window_seconds = window_seconds
        
        # 滑动窗口记录
        self._records: deque[WeightRecord] = deque()
        self._lock = asyncio.Lock()
        
        # 统计
        self._total_requests = 0
        self._total_weight = 0
        self._rejected_requests = 0
        self._waited_requests = 0
    
    def _cleanup_old_records(self, current_time: float):
        """清理过期记录"""
        cutoff = current_time - self.window_seconds
        while self._records and self._records[0].timestamp < cutoff:
            self._records.popleft()
    
    def _get_current_weight(self) -> int:
        """获取当前窗口内的总权重"""
        current_time = time.time()
        self._cleanup_old_records(current_time)
        return sum(r.weight for r in self._records)
    
    def get_available_weight(self) -> int:
        """获取可用权重"""
        return max(0, self.weight_limit - self._get_current_weight())
    
    def get_weight_for_request(self, request_type: str, extra_items: int = 0) -> int:
        """获取请求的权重"""
        base_weight = WEIGHTS.get(request_type, 20)
        
        # userFills/userFillsByTime 额外权重
        if request_type in ("userFills", "userFillsByTime") and extra_items > 0:
            base_weight += (extra_items // 20)
        
        return base_weight

    async def acquire(
        self,
        request_type: str,
        priority: Priority = Priority.NORMAL,
        timeout: float = 30.0,
        extra_items: int = 0
    ) -> bool:
        """获取请求配额"""
        weight = self.get_weight_for_request(request_type, extra_items)
        start_time = time.time()
        
        while True:
            async with self._lock:
                current_time = time.time()
                self._cleanup_old_records(current_time)
                
                current_weight = sum(r.weight for r in self._records)
                available = self.weight_limit - current_weight
                
                # 有足够配额
                if available >= weight:
                    self._records.append(WeightRecord(
                        timestamp=current_time,
                        weight=weight,
                        request_type=request_type
                    ))
                    self._total_requests += 1
                    self._total_weight += weight
                    return True
                
                # 低优先级直接跳过
                if priority == Priority.LOW:
                    self._rejected_requests += 1
                    logger.debug(f"跳过低优先级请求: {request_type} (配额不足)")
                    return False
            
            # 检查超时
            elapsed = time.time() - start_time
            if elapsed >= timeout:
                self._rejected_requests += 1
                logger.warning(f"请求超时: {request_type} (等待 {elapsed:.1f}s)")
                return False
            
            # 计算等待时间
            wait_time = self._calculate_wait_time(weight)
            if wait_time > 0:
                self._waited_requests += 1
                logger.debug(f"等待配额: {request_type} ({wait_time:.1f}s)")
                await asyncio.sleep(min(wait_time, timeout - elapsed))
    
    def _calculate_wait_time(self, needed_weight: int) -> float:
        """计算需要等待的时间"""
        if not self._records:
            return 0
        
        current_time = time.time()
        current_weight = sum(r.weight for r in self._records)
        
        if current_weight + needed_weight <= self.weight_limit:
            return 0
        
        # 找到最早的记录，计算它过期的时间
        oldest = self._records[0]
        wait_time = (oldest.timestamp + self.window_seconds) - current_time
        return max(0, wait_time + 0.1)  # 加 0.1s 缓冲

    def record_request(self, request_type: str, extra_items: int = 0):
        """记录请求"""
        weight = self.get_weight_for_request(request_type, extra_items)
        current_time = time.time()
        
        self._cleanup_old_records(current_time)
        self._records.append(WeightRecord(
            timestamp=current_time,
            weight=weight,
            request_type=request_type
        ))
        self._total_requests += 1
        self._total_weight += weight
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        current_weight = self._get_current_weight()
        return {
            "current_weight": current_weight,
            "available_weight": self.weight_limit - current_weight,
            "weight_limit": self.weight_limit,
            "window_seconds": self.window_seconds,
            "total_requests": self._total_requests,
            "total_weight": self._total_weight,
            "rejected_requests": self._rejected_requests,
            "waited_requests": self._waited_requests,
            "utilization": current_weight / self.weight_limit if self.weight_limit > 0 else 0,
        }
    
    def reset(self):
        """重置限制器"""
        self._records.clear()
        self._total_requests = 0
        self._total_weight = 0
        self._rejected_requests = 0
        self._waited_requests = 0


# 全局单例
_hl_rate_limiter: Optional[HLRateLimiter] = None


def get_hl_rate_limiter() -> HLRateLimiter:
    """获取 HLRateLimiter 单例"""
    global _hl_rate_limiter
    if _hl_rate_limiter is None:
        _hl_rate_limiter = HLRateLimiter()
    return _hl_rate_limiter
