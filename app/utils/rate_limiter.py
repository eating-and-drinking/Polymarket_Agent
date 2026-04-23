"""
速率限制工具
"""
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from fastapi import Request
from fastapi.responses import JSONResponse
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# 创建限流器
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["1000/minute"]  # 默认每分钟1000请求
)

def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded):
    """速率限制超出处理器 - 必须返回Response而不是raise异常"""
    logger.warning(f"Rate limit exceeded for {request.client.host} at {request.url.path}")
    return JSONResponse(
        status_code=429,
        content={"detail": "请求过于频繁，请稍后再试"}
    )


