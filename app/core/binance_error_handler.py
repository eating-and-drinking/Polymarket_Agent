"""币安API错误处理和重试机制"""
import asyncio
import json
import re
import time
from enum import Enum
from typing import Optional, Dict
from dataclasses import dataclass

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class BinanceErrorType(Enum):
    """币安错误类型分类"""
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    SERVER_BUSY = "SERVER_BUSY"
    TIMESTAMP_ERROR = "TIMESTAMP_ERROR"
    
    INVALID_PARAMS = "INVALID_PARAMS"
    INVALID_SYMBOL = "INVALID_SYMBOL"
    INVALID_QUANTITY = "INVALID_QUANTITY"
    INVALID_PRICE = "INVALID_PRICE"
    
    INSUFFICIENT_MARGIN = "INSUFFICIENT_MARGIN"
    INVALID_API_KEY = "INVALID_API_KEY"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    POSITION_NOT_EXIST = "POSITION_NOT_EXIST"
    
    ORDER_NOT_EXIST = "ORDER_NOT_EXIST"
    ORDER_FILLED = "ORDER_FILLED"
    ORDER_CANCELLED = "ORDER_CANCELLED"
    REDUCE_ONLY_REJECT = "REDUCE_ONLY_REJECT"
    
    UNKNOWN = "UNKNOWN"


@dataclass
class BinanceErrorClassification:
    """错误分类结果"""
    error_type: BinanceErrorType
    is_retryable: bool
    retry_after_seconds: float
    message: str
    original_code: Optional[int] = None
    original_message: Optional[str] = None



BINANCE_ERROR_MAP: Dict[int, tuple] = {
    -1000: (BinanceErrorType.UNKNOWN, True, 1.0, "未知错误"),
    -1001: (BinanceErrorType.SERVER_BUSY, True, 2.0, "服务器繁忙，请稍后重试"),
    -1003: (BinanceErrorType.RATE_LIMITED, True, 60.0, "请求过于频繁，已被限流"),
    -1015: (BinanceErrorType.RATE_LIMITED, True, 60.0, "下单频率过高"),
    -1016: (BinanceErrorType.SERVER_BUSY, True, 2.0, "服务不可用"),
    -1021: (BinanceErrorType.TIMESTAMP_ERROR, True, 0.5, "时间戳错误，需要重新同步"),
    
    -1100: (BinanceErrorType.INVALID_PARAMS, False, 0, "非法字符"),
    -1101: (BinanceErrorType.INVALID_PARAMS, False, 0, "参数过多"),
    -1102: (BinanceErrorType.INVALID_PARAMS, False, 0, "必需参数缺失"),
    -1103: (BinanceErrorType.INVALID_PARAMS, False, 0, "未知参数"),
    -1104: (BinanceErrorType.INVALID_PARAMS, False, 0, "参数不能为空"),
    -1105: (BinanceErrorType.INVALID_PARAMS, False, 0, "参数格式错误"),
    -1106: (BinanceErrorType.INVALID_PARAMS, False, 0, "参数不在允许范围内"),
    -1111: (BinanceErrorType.INVALID_QUANTITY, False, 0, "精度超过最大值"),
    -1112: (BinanceErrorType.INVALID_PARAMS, False, 0, "订单簿没有订单"),
    -1114: (BinanceErrorType.INVALID_PARAMS, False, 0, "时间参数无效"),
    -1115: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的订单类型"),
    -1116: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的买卖方向"),
    -1117: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的时间有效方式"),
    -1118: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的订单数量"),
    -1119: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的订单价格"),
    -1120: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的止损价"),
    -1121: (BinanceErrorType.INVALID_SYMBOL, False, 0, "无效的交易对"),
    -1125: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的listenKey"),
    -1127: (BinanceErrorType.INVALID_PARAMS, False, 0, "查询间隔过大"),
    -1128: (BinanceErrorType.INVALID_PARAMS, False, 0, "参数组合无效"),
    -1130: (BinanceErrorType.INVALID_PARAMS, False, 0, "数据发送间隔无效"),
    
    -2010: (BinanceErrorType.ORDER_NOT_EXIST, False, 0, "订单不存在"),
    -2011: (BinanceErrorType.ORDER_CANCELLED, False, 0, "订单已取消"),
    -2013: (BinanceErrorType.ORDER_NOT_EXIST, False, 0, "订单不存在"),
    -2014: (BinanceErrorType.INVALID_API_KEY, False, 0, "API Key格式无效"),
    -2015: (BinanceErrorType.INVALID_API_KEY, False, 0, "API Key无效或已过期"),
    -2016: (BinanceErrorType.PERMISSION_DENIED, False, 0, "交易窗口外"),
    -2018: (BinanceErrorType.INSUFFICIENT_MARGIN, False, 0, "余额不足"),
    -2019: (BinanceErrorType.INSUFFICIENT_MARGIN, False, 0, "保证金不足"),
    -2020: (BinanceErrorType.ORDER_FILLED, False, 0, "订单已成交"),
    -2021: (BinanceErrorType.REDUCE_ONLY_REJECT, False, 0, "只减仓订单被拒绝"),
    -2022: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的批量订单"),
    -2024: (BinanceErrorType.POSITION_NOT_EXIST, False, 0, "仓位不存在"),
    -2025: (BinanceErrorType.INVALID_PARAMS, False, 0, "达到最大持仓限制"),
    -2026: (BinanceErrorType.INVALID_PARAMS, False, 0, "订单已在处理中"),
    
    -4000: (BinanceErrorType.INVALID_PARAMS, False, 0, "无效的订单状态"),
    -4001: (BinanceErrorType.INVALID_PRICE, False, 0, "价格低于最小值"),
    -4002: (BinanceErrorType.INVALID_PRICE, False, 0, "价格高于最大值"),
    -4003: (BinanceErrorType.INVALID_QUANTITY, False, 0, "数量低于最小值"),
    -4004: (BinanceErrorType.INVALID_QUANTITY, False, 0, "数量高于最大值"),
    -4005: (BinanceErrorType.INVALID_PARAMS, False, 0, "止损价格无效"),
    -4006: (BinanceErrorType.INVALID_PARAMS, False, 0, "止盈价格无效"),
    -4007: (BinanceErrorType.INVALID_PARAMS, False, 0, "仓位模式无效"),
    -4008: (BinanceErrorType.INVALID_PARAMS, False, 0, "保证金类型无效"),
    -4014: (BinanceErrorType.INVALID_PARAMS, False, 0, "杠杆无效"),
    -4015: (BinanceErrorType.INVALID_PARAMS, False, 0, "杠杆超出限制"),
    -4028: (BinanceErrorType.INVALID_PARAMS, False, 0, "杠杆过高"),
    -4029: (BinanceErrorType.INVALID_PARAMS, False, 0, "杠杆过低"),
    -4046: (BinanceErrorType.REDUCE_ONLY_REJECT, False, 0, "只减仓订单被拒绝"),
    -4047: (BinanceErrorType.INVALID_PARAMS, False, 0, "仓位方向不匹配"),
    -4048: (BinanceErrorType.INVALID_PARAMS, False, 0, "仓位模式不匹配"),
    -4061: (BinanceErrorType.POSITION_NOT_EXIST, False, 0, "仓位不存在"),
    -4164: (BinanceErrorType.INVALID_QUANTITY, False, 0, "订单价值过小"),
}


def classify_binance_error(error: Exception) -> BinanceErrorClassification:
    """分类币安API错误"""
    error_str = str(error)
    
    error_code = None
    error_msg = error_str

    try:
        json_match = re.search(r'\{[^}]+\}', error_str)
        if json_match:
            error_data = json.loads(json_match.group())
            error_code = error_data.get('code')
            error_msg = error_data.get('msg', error_str)
    except:
        pass
    
    if error_code is None:
        code_match = re.search(r'code[=:]\s*(-?\d+)', error_str)
        if code_match:
            error_code = int(code_match.group(1))
    
    if error_code and error_code in BINANCE_ERROR_MAP:
        error_type, is_retryable, retry_after, message = BINANCE_ERROR_MAP[error_code]
        return BinanceErrorClassification(
            error_type=error_type,
            is_retryable=is_retryable,
            retry_after_seconds=retry_after,
            message=message,
            original_code=error_code,
            original_message=error_msg
        )
    
    if 'timeout' in error_str.lower() or 'timed out' in error_str.lower():
        return BinanceErrorClassification(
            error_type=BinanceErrorType.NETWORK_TIMEOUT,
            is_retryable=True,
            retry_after_seconds=2.0,
            message="网络请求超时",
            original_message=error_msg
        )
    
    if 'connection' in error_str.lower() or 'connect' in error_str.lower():
        return BinanceErrorClassification(
            error_type=BinanceErrorType.NETWORK_TIMEOUT,
            is_retryable=True,
            retry_after_seconds=2.0,
            message="网络连接失败",
            original_message=error_msg
        )
    
    if 'rate' in error_str.lower() or 'limit' in error_str.lower() or '429' in error_str:
        return BinanceErrorClassification(
            error_type=BinanceErrorType.RATE_LIMITED,
            is_retryable=True,
            retry_after_seconds=60.0,
            message="API请求被限流",
            original_message=error_msg
        )
    
    if 'margin' in error_str.lower() or 'balance' in error_str.lower() or 'insufficient' in error_str.lower():
        return BinanceErrorClassification(
            error_type=BinanceErrorType.INSUFFICIENT_MARGIN,
            is_retryable=False,
            retry_after_seconds=0,
            message="保证金或余额不足",
            original_message=error_msg
        )
    
    return BinanceErrorClassification(
        error_type=BinanceErrorType.UNKNOWN,
        is_retryable=False,
        retry_after_seconds=0,
        message="未知错误",
        original_code=error_code,
        original_message=error_msg
    )


class RateLimitQueue:
    """API限流排队器"""
    
    def __init__(self):
        self._lock = asyncio.Lock()
        self._rate_limited_until: Dict[str, float] = {}  # user_id -> 限流结束时间戳
        self._global_rate_limited_until: Optional[float] = None
    
    async def wait_if_rate_limited(self, user_id: str = "global") -> float:
        """如果被限流，等待直到限流结束"""
        async with self._lock:
            now = time.time()
            waited = 0.0
            
            # 检查全局限流
            if self._global_rate_limited_until and now < self._global_rate_limited_until:
                wait_seconds = self._global_rate_limited_until - now
                logger.warning(f"⏳ 全局API限流中，等待 {wait_seconds:.1f} 秒...")
                await asyncio.sleep(wait_seconds)
                waited += wait_seconds
                self._global_rate_limited_until = None
            
            # 检查用户级限流
            if user_id in self._rate_limited_until and now < self._rate_limited_until[user_id]:
                wait_seconds = self._rate_limited_until[user_id] - now
                logger.warning(f"⏳ 用户 {user_id} API限流中，等待 {wait_seconds:.1f} 秒...")
                await asyncio.sleep(wait_seconds)
                waited += wait_seconds
                del self._rate_limited_until[user_id]
            
            return waited
    
    def set_rate_limited(self, seconds: float, user_id: str = "global", is_global: bool = False):
        """设置限流状态"""
        until = time.time() + seconds
        
        if is_global:
            self._global_rate_limited_until = until
            logger.warning(f"设置全局API限流，持续 {seconds:.1f} 秒")
        else:
            self._rate_limited_until[user_id] = until
            logger.warning(f"设置用户 {user_id} API限流，持续 {seconds:.1f} 秒")
    
    def clear_rate_limit(self, user_id: str = "global"):
        """清除限流状态"""
        if user_id in self._rate_limited_until:
            del self._rate_limited_until[user_id]


# 全局限流队列
_rate_limit_queue = RateLimitQueue()


def get_rate_limit_queue() -> RateLimitQueue:
    """获取全局限流队列"""
    return _rate_limit_queue
