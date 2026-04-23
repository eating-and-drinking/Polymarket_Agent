"""币安API频率限制器"""
import time
import asyncio
import uuid
from typing import Tuple, Optional, Dict
from datetime import datetime
from app.core.redis_client import redis_client
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

PRIORITY_FRONTEND = 1
PRIORITY_BACKEND = 2

class PerfectRateLimiter:
    """频率限制器"""
    
    def __init__(self):
        self._redis_client_wrapper = redis_client
        self.redis_key = "binance:weight:rolling"
        self.window_seconds = 60
        self.max_weight_per_minute = 2400
        self.max_weight_per_second = 40
        self.safe_weight_per_second = 38
        
        self.reserved_weight_for_frontend = 10
        
        self.semaphores: Dict[int, asyncio.Semaphore] = {}
        
        self.active_requests = {
            'frontend': 0,
            'backend': 0,
            'total_weight': 0
        }
        self.active_lock = asyncio.Lock()
            
    @property
    def redis_client(self):
        return self._redis_client_wrapper.redis_client
    
    def _get_optimal_concurrency(self, weight: int) -> int:
        if weight <= 0:
            return 30
        
        base_concurrency = self.safe_weight_per_second // weight
        
        return max(1, min(base_concurrency, 30))
    
    def _get_semaphore(self, weight: int) -> asyncio.Semaphore:
        if weight not in self.semaphores:
            concurrency = self._get_optimal_concurrency(weight)
            self.semaphores[weight] = asyncio.Semaphore(concurrency)
            logger.info(f"创建并发池 | weight={weight} | 并发数={concurrency}")
        
        return self.semaphores[weight]
    
    async def _get_current_weight(self) -> int:
        try:
            now = time.time()
            cutoff = now - self.window_seconds
            
            await self.redis_client.zremrangebyscore(self.redis_key, 0, cutoff)
            
            records = await self.redis_client.zrange(self.redis_key, 0, -1)
            
            total_weight = 0
            for record in records:
                try:
                    parts = record.split(':')
                    if len(parts) >= 2:
                        weight = int(parts[1])
                        total_weight += weight
                except Exception as e:
                    logger.debug(f"解析记录失败: {record}, 错误: {e}")
            
            return total_weight
            
        except Exception as e:
            logger.exception(f"获取当前weight失败: {e}")
            return 0
    
    async def _get_weight_in_last_seconds(self, seconds: int = 1) -> int:
        try:
            now = time.time()
            cutoff = now - seconds
            
            records = await self.redis_client.zrangebyscore(
                self.redis_key, 
                cutoff, 
                now
            )
            
            total_weight = 0
            for record in records:
                try:
                    parts = record.split(':')
                    if len(parts) >= 2:
                        weight = int(parts[1])
                        total_weight += weight
                except:
                    pass
            
            return total_weight
            
        except Exception as e:
            logger.exception(f"获取最近{seconds}秒weight失败: {e}")
            return 0
    
    async def _add_weight_record(self, weight: int, api_name: str, priority: int) -> bool:
        try:
            now = time.time()
            request_id = str(uuid.uuid4())[:8]
            
            priority_name = 'frontend' if priority == PRIORITY_FRONTEND else 'backend'
            record_value = f"{request_id}:{weight}:{api_name}:{priority_name}"
            
            await self.redis_client.zadd(self.redis_key, {record_value: now})
            
            await self.redis_client.expire(self.redis_key, 120)
            
            logger.debug(f"记录weight: {api_name}({priority_name}) = {weight}w")
            return True
            
        except Exception as e:
            logger.exception(f"添加weight记录失败: {e}")
            return False
    
    async def _can_execute_now(
        self, 
        weight: int, 
        priority: int
    ) -> Tuple[bool, Optional[str], float]:
        current_weight = await self._get_current_weight()
        if current_weight + weight > self.max_weight_per_minute:
            try:
                oldest = await self.redis_client.zrange(self.redis_key, 0, 0, withscores=True)
                if oldest:
                    oldest_time = oldest[0][1]
                    wait_time = oldest_time + self.window_seconds - time.time() + 0.5
                    return (False, f"60秒配额耗尽({current_weight}/{self.max_weight_per_minute})", wait_time)
            except:
                pass
            return (False, f"60秒配额耗尽", 5.0)
        
        weight_last_second = await self._get_weight_in_last_seconds(1)
        
        if priority == PRIORITY_FRONTEND:
            if weight_last_second + weight > self.max_weight_per_second:
                return (False, f"速率过快({weight_last_second}/{self.max_weight_per_second}w/s)", 1.0)
            return (True, None, 0)
        
        else:
            available_for_backend = self.max_weight_per_second - self.reserved_weight_for_frontend
            if weight_last_second + weight > available_for_backend:
                return (False, f"后台配额不足，为前端预留配额({weight_last_second}/{available_for_backend}w/s)", 1.0)
            return (True, None, 0)
    
    async def acquire_weight(
        self,
        api_name: str,
        weight: int,
        priority: int = PRIORITY_FRONTEND,
        wait_if_not_available: bool = True,
        max_wait_times: int = 3
    ) -> Tuple[bool, Optional[str], Optional[asyncio.Semaphore]]:
        if weight == 0:
            semaphore = self._get_semaphore(weight)
            await semaphore.acquire()
            logger.debug(f"weight=0，直接通过 | {api_name} (IP限流)")
            return (True, None, semaphore)
        
        retry_count = 0
        
        try:
            while retry_count <= max_wait_times:
                can_execute, error_msg, wait_time = await self._can_execute_now(weight, priority)
                
                if not can_execute:
                    if not wait_if_not_available or retry_count >= max_wait_times:
                        logger.warning(f"配额申请失败 | {api_name} | {error_msg}")
                        return (False, error_msg, None)
                    
                    wait_seconds = min(wait_time, 5.0)
                    logger.info(f"配额不足，等待{wait_seconds:.1f}秒 | {api_name} | {error_msg} | 重试:{retry_count+1}/{max_wait_times}")
                    await asyncio.sleep(wait_seconds)
                    retry_count += 1
                    continue
                
                semaphore = self._get_semaphore(weight)
                await semaphore.acquire()
                
                async with self.active_lock:
                    can_execute_again, error_msg_again, _ = await self._can_execute_now(weight, priority)
                    
                    if not can_execute_again:
                        logger.debug(f"Semaphore期间配额被占用，释放并重试 | {api_name}")
                        semaphore.release()
                    else:
                        success = await self._add_weight_record(weight, api_name, priority)
                        if not success:
                            semaphore.release()
                            return (False, "添加记录失败", None)
                        
                        break
                
                if not can_execute_again:
                    retry_count += 1
                    await asyncio.sleep(0.5)
                    continue
            
            priority_name = 'frontend' if priority == PRIORITY_FRONTEND else 'backend'
            current_weight = await self._get_current_weight()
            weight_last_sec = await self._get_weight_in_last_seconds(1)
            logger.debug(
                f"配额申请成功 | {api_name}({priority_name}) | "
                f"weight:{weight} | 60s总计:{current_weight}/{self.max_weight_per_minute} | "
                f"1s速率:{weight_last_sec}/{self.max_weight_per_second}"
            )
            
            return (True, None, semaphore)
            
        except Exception as e:
            logger.exception(f"申请配额异常: {e}")
            return (False, f"配额申请异常: {str(e)}", None)
    
    async def get_stats(self) -> dict:
        try:
            current_weight = await self._get_current_weight()
            weight_last_second = await self._get_weight_in_last_seconds(1)
            records = await self.redis_client.zrange(self.redis_key, 0, -1, withscores=True)
            
            api_distribution = {}
            priority_distribution = {'frontend': 0, 'backend': 0}
            
            for record, timestamp in records:
                try:
                    parts = record.split(':')
                    if len(parts) >= 3:
                        weight_val = int(parts[1])
                        api_name = parts[2]
                        priority_name = parts[3] if len(parts) >= 4 else 'unknown'
                        
                        api_distribution[api_name] = api_distribution.get(api_name, 0) + weight_val
                        priority_distribution[priority_name] = priority_distribution.get(priority_name, 0) + weight_val
                except:
                    pass
            
            semaphore_info = {}
            for weight, sem in self.semaphores.items():
                semaphore_info[f"weight_{weight}"] = {
                    'max_concurrency': self._get_optimal_concurrency(weight),
                    'available': sem._value
                }
            
            return {
                'current_weight_60s': current_weight,
                'current_weight_1s': weight_last_second,
                'max_weight_per_minute': self.max_weight_per_minute,
                'max_weight_per_second': self.max_weight_per_second,
                'safe_weight_per_second': self.safe_weight_per_second,
                'usage_percent_60s': round(current_weight / self.max_weight_per_minute * 100, 2),
                'usage_percent_1s': round(weight_last_second / self.max_weight_per_second * 100, 2),
                'total_requests': len(records),
                'api_distribution': api_distribution,
                'priority_distribution': priority_distribution,
                'semaphore_info': semaphore_info
            }
        except Exception as e:
            logger.exception(f"获取统计信息失败: {e}")
            return {}
    
    async def clear_all(self):
        try:
            await self.redis_client.delete(self.redis_key)
            logger.info("已清空所有限流记录")
        except Exception as e:
            logger.exception(f"清空记录失败: {e}")


rate_limiter = PerfectRateLimiter()
