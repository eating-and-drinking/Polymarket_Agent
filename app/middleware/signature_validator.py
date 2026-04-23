"""
请求签名验证中间件
防止请求篡改和重放攻击
"""
import hmac
import hashlib
import time
import json
from fastapi import Request, HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from app.core.redis_client import redis_client
from app.core.config import settings
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

class SignatureValidationMiddleware(BaseHTTPMiddleware):
    """请求签名验证中间件"""
    
    def __init__(self, app, secret_key: str = None):
        super().__init__(app)
        self.secret_key = secret_key or settings.SECRET_KEY
        
        self.skip_paths = [
            "/docs",
            "/redoc",
            "/openapi.json",
            "/health",
            "/api/v1/auth/login",
            "/api/v1/auth/register",
            "/",
        ]
        
        self.signed_methods = ["POST", "PUT", "DELETE", "PATCH"]
    
    async def dispatch(self, request: Request, call_next):
        
        if self._should_skip(request):
            return await call_next(request)
        
        if request.method not in self.signed_methods:
            return await call_next(request)
        
        try:
            await self._validate_signature(request)
        except HTTPException as e:
            logger.warning(f"签名验证失败: {e.detail} - {request.client.host}")
            raise e
        except Exception as e:
            logger.exception(f"签名验证异常: {str(e)}")
            raise HTTPException(status_code=500, detail="服务器内部错误")
        
        response = await call_next(request)
        return response
    
    def _should_skip(self, request: Request) -> bool:
        path = request.url.path
        
        for skip_path in self.skip_paths:
            if path.startswith(skip_path):
                return True
        
        return False
    
    async def _validate_signature(self, request: Request):
        
        timestamp = request.headers.get('x-timestamp')
        nonce = request.headers.get('x-nonce')
        signature = request.headers.get('x-signature')
        
        if not all([timestamp, nonce, signature]):
            logger.warning(f"请求缺少签名头: {request.url.path}")
            return
        
        try:
            request_time = int(timestamp)
            current_time = int(time.time() * 1000)
            time_diff = abs(current_time - request_time)
            
            if time_diff > 300000:
                raise HTTPException(
                    status_code=403,
                    detail="请求已过期"
                )
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="无效的时间戳"
            )
        
        if redis_client.redis_client:
            nonce_key = f"nonce:{nonce}"
            
            if await redis_client.exists(nonce_key):
                raise HTTPException(
                    status_code=403,
                    detail="重复的请求"
                )
            
            await redis_client.setex(nonce_key, 300, "1")
        
        body = await request.body()
        body_str = body.decode('utf-8') if body else ''
        
        if body_str:
            try:
                body_json = json.loads(body_str)
                body_str = json.dumps(body_json, sort_keys=True, separators=(',', ':'))
            except json.JSONDecodeError:
                pass
        
        method = request.method.upper()
        url = str(request.url.path)
        message = f"{timestamp}|{nonce}|{method}|{url}|{body_str}"
        
        expected_signature = hmac.new(
            self.secret_key.encode('utf-8'),
            message.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
        # 验证签名（防止时序攻击）
        if not hmac.compare_digest(signature, expected_signature):
            logger.warning(f"签名不匹配 - Method: {method}, URL: {url}")
            raise HTTPException(
                status_code=403,
                detail="签名验证失败"
            )
        
        logger.debug(f"签名验证成功: {method} {url}")

