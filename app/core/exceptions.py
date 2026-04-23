"""
自定义业务异常
用于返回友好的错误消息
"""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from app.utils.logger import setup_logger
import traceback

logger = setup_logger(__name__)

class BusinessException(HTTPException):
    """业务异常基类"""
    
    def __init__(
        self,
        status_code: int = 400,
        detail: str = "操作失败",
        error_code: str = None,
        headers: dict = None
    ):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_code = error_code or f"ERR_{status_code}"


class InsufficientBalanceException(BusinessException):
    """余额不足异常"""
    
    def __init__(self, detail: str = "账户余额不足"):
        super().__init__(status_code=400, detail=detail, error_code="INSUFFICIENT_BALANCE")


class InvalidSymbolException(BusinessException):
    """无效的交易对异常"""
    
    def __init__(self, detail: str = "交易对不存在或无效"):
        super().__init__(status_code=400, detail=detail, error_code="INVALID_SYMBOL")


class InvalidOrderException(BusinessException):
    """无效的订单异常"""
    
    def __init__(self, detail: str = "订单参数无效"):
        super().__init__(status_code=400, detail=detail, error_code="INVALID_ORDER")


class AccountNotFoundException(BusinessException):
    """账户不存在异常"""
    
    def __init__(self, detail: str = "账户不存在"):
        super().__init__(status_code=404, detail=detail, error_code="ACCOUNT_NOT_FOUND")


class PermissionDeniedException(BusinessException):
    """权限不足异常"""
    
    def __init__(self, detail: str = "权限不足"):
        super().__init__(status_code=403, detail=detail, error_code="PERMISSION_DENIED")


class ResourceNotFoundException(BusinessException):
    """资源不存在异常"""
    
    def __init__(self, detail: str = "资源不存在"):
        super().__init__(status_code=404, detail=detail, error_code="RESOURCE_NOT_FOUND")


class DuplicateResourceException(BusinessException):
    """资源重复异常"""
    
    def __init__(self, detail: str = "资源已存在"):
        super().__init__(status_code=409, detail=detail, error_code="DUPLICATE_RESOURCE")


class ExternalServiceException(BusinessException):
    """外部服务异常"""
    
    def __init__(self, detail: str = "外部服务调用失败"):
        super().__init__(status_code=502, detail=detail, error_code="EXTERNAL_SERVICE_ERROR")


async def business_exception_handler(request: Request, exc: BusinessException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error_code": exc.error_code
        }
    )


async def generic_exception_handler(request: Request, exc: Exception):
    """通用异常处理器"""
    
    logger.error(
        f"Unhandled exception: {type(exc).__name__}: {str(exc)}\n"
        f"Path: {request.url.path}\n"
        f"Method: {request.method}",
        exception=exc
    )
    
    if isinstance(exc, SQLAlchemyError):
        if isinstance(exc, IntegrityError):
            error_message = "数据已存在或违反数据完整性约束"
            error_code = "DATABASE_INTEGRITY_ERROR"
        else:
            error_message = "数据库操作失败，请稍后重试"
            error_code = "DATABASE_ERROR"
        
        status_code = 500
    elif isinstance(exc, ValueError):
        error_message = "参数值无效"
        error_code = "INVALID_VALUE"
        status_code = 400
    elif isinstance(exc, KeyError):
        error_message = "缺少必需的参数"
        error_code = "MISSING_PARAMETER"
        status_code = 400
    elif isinstance(exc, PermissionError):
        error_message = "权限不足"
        error_code = "PERMISSION_DENIED"
        status_code = 403
    else:
        error_message = "服务器内部错误，请稍后重试"
        error_code = "INTERNAL_SERVER_ERROR"
        status_code = 500
    
    if request.app.state.config.ENVIRONMENT == "development":
        return JSONResponse(
            status_code=status_code,
            content={
                "detail": error_message,
                "error_code": error_code,
                "debug_info": {
                    "exception_type": type(exc).__name__,
                    "exception_message": str(exc)
                }
            }
        )
    
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": error_message,
            "error_code": error_code
        }
    )

async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error_code": getattr(exc, 'error_code', f"HTTP_{exc.status_code}")
        }
    )


