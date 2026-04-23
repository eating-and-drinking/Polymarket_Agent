"""
动态批次策略模块
根据账号数量和实时配额使用情况，智能调整batch_size和sleep时间
"""
import asyncio
import math
from typing import Tuple
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class DynamicBatchStrategy:
    """动态批次策略"""
    
    def __init__(self, api_weight: int = 5, safe_weight_per_second: int = 38):
        self.api_weight = api_weight
        self.safe_weight_per_second = safe_weight_per_second
        self.base_concurrent = safe_weight_per_second // api_weight
        
        self.total_processed = 0
        self.total_waited = 0
        self.current_batch_index = 0
        
    def get_strategy(self, total_accounts: int) -> Tuple[int, float, str]:
        if total_accounts <= 30:
            return self._fast_strategy()
        elif total_accounts <= 100:
            return self._balanced_strategy()
        elif total_accounts <= 300:
            return self._stable_strategy()
        else:
            return self._conservative_strategy()
    
    def _fast_strategy(self) -> Tuple[int, float, str]:
        batch_size = self.base_concurrent + 3
        sleep_time = 0.5
        
        logger.info(f"快速策略 | batch_size={batch_size}, sleep={sleep_time}s")
        return (batch_size, sleep_time, "fast")
    
    def _balanced_strategy(self) -> Tuple[int, float, str]:
        batch_size = self.base_concurrent + 2
        sleep_time = 0.7
        
        logger.info(f"平衡策略 | batch_size={batch_size}, sleep={sleep_time}s")
        return (batch_size, sleep_time, "balanced")
    
    def _stable_strategy(self) -> Tuple[int, float, str]:
        batch_size = self.base_concurrent + 1
        sleep_time = 1.0
        
        logger.info(f"稳定策略 | batch_size={batch_size}, sleep={sleep_time}s")
        return (batch_size, sleep_time, "stable")
    
    def _conservative_strategy(self) -> Tuple[int, float, str]:
        batch_size = self.base_concurrent
        sleep_time = 1.1
        
        logger.info(f"保守策略 | batch_size={batch_size}, sleep={sleep_time}s")
        return (batch_size, sleep_time, "conservative")
    
    def adjust_on_limit(self, current_batch_size: int, current_sleep: float) -> Tuple[int, float]:
        new_batch_size = max(self.base_concurrent - 1, current_batch_size - 2)
        
        new_sleep = min(2.0, current_sleep + 0.3)
        
        self.total_waited += 1
        
        logger.warning(f"触发限流，动态调整 | batch_size: {current_batch_size}→{new_batch_size}, sleep: {current_sleep}s→{new_sleep}s")
        
        return (new_batch_size, new_sleep)
    
    def adjust_on_success(self, current_batch_size: int, current_sleep: float, strategy_name: str, success_count: int) -> Tuple[int, float]:
        if success_count >= 100 and self.total_waited == 0:
            if strategy_name == "conservative":
                new_batch_size = min(self.base_concurrent + 1, current_batch_size + 1)
                new_sleep = max(0.8, current_sleep - 0.2)
                
                logger.info(f"运行流畅100+，微量提速 | batch_size: {current_batch_size}→{new_batch_size}, sleep: {current_sleep}s→{new_sleep}s")
                return (new_batch_size, new_sleep)
            
            elif strategy_name == "stable":
                new_batch_size = min(self.base_concurrent + 2, current_batch_size + 1)
                new_sleep = max(0.7, current_sleep - 0.1)
                
                logger.info(f"运行流畅100+，微量提速 | batch_size: {current_batch_size}→{new_batch_size}, sleep: {current_sleep}s→{new_sleep}s")
                return (new_batch_size, new_sleep)
        
        return (current_batch_size, current_sleep)
    
    def get_recommended_config(self, total_accounts: int, has_waited: bool = False) -> dict:
        batch_size, sleep_time, strategy_name = self.get_strategy(total_accounts)
        
        if has_waited:
            if strategy_name == "fast":
                batch_size, sleep_time, strategy_name = self._balanced_strategy()
            elif strategy_name == "balanced":
                batch_size, sleep_time, strategy_name = self._stable_strategy()
            
            logger.info(f"检测到历史限流，降级策略 → {strategy_name}")
        
        return {
            'batch_size': batch_size,
            'sleep_time': sleep_time,
            'strategy': strategy_name,
            'base_concurrent': self.base_concurrent,
            'estimated_time': self._estimate_time(total_accounts, batch_size, sleep_time)
        }
    
    def _estimate_time(self, total_accounts: int, batch_size: int, sleep_time: float) -> float:
        num_batches = math.ceil(total_accounts / batch_size)
        batch_exec_time = 0.5
        total_time = num_batches * (batch_exec_time + sleep_time)
        return round(total_time, 1)


_strategy_cache = {}


def get_dynamic_strategy(api_weight: int = 5) -> DynamicBatchStrategy:
    if api_weight not in _strategy_cache:
        _strategy_cache[api_weight] = DynamicBatchStrategy(api_weight)
    return _strategy_cache[api_weight]
