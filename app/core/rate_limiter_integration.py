"""限流器集成"""
from fastapi import HTTPException
from app.core.rate_limiter import rate_limiter, PRIORITY_FRONTEND, PRIORITY_BACKEND
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

API_WEIGHTS = {
    'get_account_info': 5,
    'get_balance': 5,
    'get_account_trades': 5,
    
    'get_all_positions': 5,
    'get_position_info': 1,
    'change_leverage': 1,
    'change_margin_type': 1,
    
    'place_order': 0,
    'place_batch_orders': 0,
    'cancel_order': 1,
    'get_order': 1,
    'get_open_orders': 1,
    'cancel_all_orders': 1,
    'close_position': 0,
    'get_algo_order': 1,
    'get_all_algo_orders': 1,
    
    'get_ticker_price': 1,
    'get_24hr_ticker': 1,
    'get_exchange_info': 10,
    'get_depth': 2,
    'get_klines': 1,
}

class WeightContext:
    """权重管理上下文管理器"""
    
    def __init__(
        self, 
        api_name: str,
        is_background: bool = False,
        allow_wait: bool = None,
        max_wait_times: int = 3
    ):
        self.api_name = api_name
        self.weight = API_WEIGHTS.get(api_name, 1)
        self.priority = PRIORITY_BACKEND if is_background else PRIORITY_FRONTEND
        
        if allow_wait is None:
            self.allow_wait = not is_background
        else:
            self.allow_wait = allow_wait
        
        self.max_wait_times = max_wait_times
        self.semaphore = None
    
    async def __aenter__(self):
        success, error_msg, semaphore = await rate_limiter.acquire_weight(
            api_name=self.api_name,
            weight=self.weight,
            priority=self.priority,
            wait_if_not_available=self.allow_wait,
            max_wait_times=self.max_wait_times
        )
        
        if not success:
            logger.error(f"API权重申请失败: {self.api_name} | {error_msg}")
            raise HTTPException(
                status_code=429,
                detail=f"API请求过于频繁: {error_msg}"
            )
        
        self.semaphore = semaphore
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.semaphore is not None:
            self.semaphore.release()
            logger.debug(f"释放Semaphore | {self.api_name}")

async def get_limiter_stats():
    return await rate_limiter.get_stats()

async def clear_limiter():
    await rate_limiter.clear_all()
