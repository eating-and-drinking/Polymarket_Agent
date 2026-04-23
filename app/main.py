"""主应用入口"""

import asyncio
import os
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded

from app.api.api_v1.api import api_router
from app.core.config import settings
from app.core.database import init_db
from app.core.exceptions import (
    BusinessException,
    business_exception_handler,
    generic_exception_handler,
    http_exception_handler,
)
from app.core.redis_client import init_redis
from app.middleware.signature_validator import SignatureValidationMiddleware
from app.services.binance.commission_service import commission_service
from app.services.binance.monitor_service import stop_binance_monitor
from app.services.binance.trading_service import BinanceService
from app.services.hyperliquid.api.hyperliquid_api_client import close_hyperliquid_client
from app.services.hyperliquid.copy_trade import get_follow_master
from app.services.hyperliquid.funding.worker_service import get_wallet_activation_worker_service
from app.kelly.services.notification.worker import get_kelly_notification_worker_service
from app.kelly.services.wallet.worker import get_kelly_onboarding_worker_service
from app.services.privy.wallet_service import PrivyWalletService
from app.utils.logger import setup_logger
from app.utils.rate_limiter import limiter, rate_limit_exceeded_handler

# 加载环境变量
load_dotenv()

# 设置日志
logger = setup_logger(__name__)


# 全局变量保存服务实例
binance_service = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    global binance_service

    logger.info("启动服务...")

    errors = []

    # 初始化基础服务
    await init_db()
    await init_redis()

    # 重建 Follower Redis 缓存（KOL 账户 + 用户钱包）
    try:
        from app.services.shared.follower_cache import rebuild_follower_cache

        await rebuild_follower_cache()
    except Exception as e:
        logger.exception(f"重建 Follower Redis 缓存失败: {e}")
        errors.append(f"Follower 缓存重建: {str(e)}")

    # 启动业务服务
    binance_service = BinanceService()
    await binance_service.initialize()

    # 币安实时价格WebSocket服务
    try:
        from app.services.binance.price_websocket_service import get_price_ws_service

        price_ws = get_price_ws_service()
        await price_ws.start()
    except Exception as e:
        logger.exception(f"Binance实时价格服务启动失败: {e}")
        errors.append(f"实时价格服务: {str(e)}")

    try:
        await commission_service.ensure_started()
    except Exception as e:
        logger.exception(f"订单同步服务启动失败: {e}")
        errors.append(f"订单同步: {str(e)}")

    # 启动跟单手续费同步服务
    try:
        from app.services.hyperliquid.copy_trade.commission_service import get_copy_trade_commission_service

        copy_commission_service = get_copy_trade_commission_service()
        await copy_commission_service.start()
    except Exception as e:
        logger.exception(f"跟单手续费同步服务启动失败: {e}")
        errors.append(f"跟单手续费同步: {str(e)}")

    # 启动 SignalSubscriber（订阅 Redis 信号）
    try:
        from app.services.shared.signal_subscriber import get_signal_subscriber

        signal_subscriber = get_signal_subscriber()
        await signal_subscriber.start()
        logger.info("SignalSubscriber 已启动")
    except Exception as e:
        logger.exception(f"跟单服务启动失败: {e}")
        errors.append(f"跟单服务: {str(e)}")

    # 启动 OrderUpdateSubscriber（订阅用户订单状态更新）
    try:
        from app.services.hyperliquid.trading.order_update_subscriber import get_order_update_subscriber

        await get_order_update_subscriber().start()
    except Exception as e:
        logger.exception(f"OrderUpdateSubscriber 启动失败: {e}")
        errors.append(f"OrderUpdateSubscriber: {str(e)}")

    try:
        # 资金钱包激活由独立后台 Worker 周期性扫描 pending/running 任务并执行。
        await get_wallet_activation_worker_service().start()
    except Exception as e:
        logger.exception(f"启动资金钱包激活 Worker 失败: {e}")
        errors.append(f"激活任务Worker: {str(e)}")

    try:
        await get_kelly_onboarding_worker_service().start()
    except Exception as e:
        logger.exception(f"启动 Kelly onboarding Worker 失败: {e}")
        errors.append(f"Kelly onboarding Worker: {str(e)}")

    try:
        await get_kelly_notification_worker_service().start()
    except Exception as e:
        logger.exception(f"启动 Kelly notification Worker 失败: {e}")
        errors.append(f"Kelly notification Worker: {str(e)}")

    # 启动Web3 BSC支付检查服务
    try:
        from app.services.hyperliquid.premium.premium_payment_checker import run_payment_service

        asyncio.create_task(run_payment_service())
    except Exception as e:
        logger.exception(f"BSC支付检查服务启动失败: {e}")
        errors.append(f"BSC支付检查: {str(e)}")

    if errors:
        logger.warning(f"启动完成，{len(errors)} 个服务异常: {'; '.join(errors)}")
    else:
        logger.info("所有服务启动完成")

    yield

    # 关闭
    logger.info("关闭服务...")
    await commission_service.stop()

    # 停止币安实时价格WebSocket服务
    try:
        from app.services.binance.price_websocket_service import get_price_ws_service

        price_ws = get_price_ws_service()
        await price_ws.stop()
        logger.info("Binance实时价格WS服务已停止")
    except Exception as e:
        logger.exception(f"Binance停止实时价格服务失败: {e}")

    # 停止跟单手续费同步服务
    try:
        from app.services.hyperliquid.copy_trade.commission_service import get_copy_trade_commission_service

        copy_commission_service = get_copy_trade_commission_service()
        await copy_commission_service.stop()
    except Exception:
        pass

    # 停止 FollowMaster
    try:
        follow_master = get_follow_master()
        await follow_master.stop()
    except Exception:
        pass

    # 停止 SignalSubscriber
    try:
        from app.services.shared.signal_subscriber import get_signal_subscriber

        await get_signal_subscriber().stop()
    except Exception:
        pass

    # 停止 OrderUpdateSubscriber
    try:
        from app.services.hyperliquid.trading.order_update_subscriber import get_order_update_subscriber

        await get_order_update_subscriber().stop()
    except Exception:
        pass

    try:
        await close_hyperliquid_client()
    except Exception:
        pass

    try:
        await get_wallet_activation_worker_service().stop()
    except Exception as e:
        logger.exception(f"停止资金钱包激活 Worker 失败: {e}")

    try:
        await get_kelly_onboarding_worker_service().stop()
    except Exception as e:
        logger.exception(f"停止 Kelly onboarding Worker 失败: {e}")

    try:
        await get_kelly_notification_worker_service().stop()
    except Exception as e:
        logger.exception(f"停止 Kelly notification Worker 失败: {e}")

    if binance_service:
        await binance_service.close(caller="main_shutdown")

    try:
        await PrivyWalletService.close_shared_client()
    except Exception as e:
        logger.exception(f"关闭 Privy 共享 HTTP 客户端失败: {e}")

    # 停止币安 KOL 监控服务
    try:
        await stop_binance_monitor()
    except Exception as e:
        logger.exception(f"停止币安监控服务失败: {e}")


# 创建FastAPI应用
app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, description="Folus", lifespan=lifespan)

# 保存config到app.state，供异常处理器使用
app.state.config = settings

# 注册异常处理器
app.add_exception_handler(BusinessException, business_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)

# 配置速率限制
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)

# 添加请求签名验证中间件

app.add_middleware(SignatureValidationMiddleware)


# 添加安全响应头中间件
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """添加安全响应头"""
    response = await call_next(request)

    # 安全头设置
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

    # 生产环境强制HTTPS
    if settings.ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    return response


# 配置CORS
# 允许所有来源访问（包括公网和局域网）
# 如果CORS_ORIGINS设置为["*"]，则允许所有来源；否则使用指定的域名列表
if settings.CORS_ORIGINS == ["*"]:
    # 允许所有来源时，不能同时设置allow_credentials=True
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,  # 使用通配符时不能为True
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    # 使用具体的域名列表，可以启用credentials
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# 配置受信任主机
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["*"])

# 配置静态文件 - 使用绝对路径，只挂载 avatars 目录更安全
uploads_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")
os.makedirs(os.path.join(uploads_dir, "avatars"), exist_ok=True)
app.mount("/uploads/avatars", StaticFiles(directory=os.path.join(uploads_dir, "avatars")), name="avatars")

# 注册API路由
app.include_router(api_router, prefix="/api/v1")


@app.get("/")
async def root():
    """根路径"""
    return {"message": "王者归来API", "version": settings.APP_VERSION, "status": "running"}


@app.get("/health")
async def health_check():
    """健康检查"""
    return {"status": "healthy", "timestamp": "2024-01-01T00:00:00Z"}


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
        timeout_graceful_shutdown=5,  # 优雅关闭超时 5 秒
    )
