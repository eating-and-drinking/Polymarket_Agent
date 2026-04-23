"""
Hyperliquid 跟单用户认证 API
"""

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_db
from app.core.rate_limiter_integration import WeightContext
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import (
    BinanceKolAccount,
    BinancePortfolioData,
    GateKolAccount,
    GatePortfolioData,
    HLUser,
)
from app.models.schemas import (
    SendCodeRequest,
    SendCodeResponse,
)
from app.services.binance.trading_service import BinanceService
from app.services.hyperliquid.auth.email_verify_service import get_email_verify_service
from app.models.email_verify import VerifyCodeType
from app.services.shared.currency_converter import get_currency_converter
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger
from app.utils.rate_limiter import limiter

logger = setup_logger(__name__)
router = APIRouter()

hl_http_bearer = HTTPBearer(auto_error=False)

# ==================== Pydantic 模型 ====================


class HLUserResponse(BaseModel):
    """跟单用户响应"""

    id: int
    username: str
    email: str
    nickname: Optional[str] = None
    bio: Optional[str] = None
    is_active: bool
    is_premium: bool = False
    is_demo: bool = False
    has_binance_config: bool
    social_links: Optional[Dict[str, str]] = None
    avatar_url: Optional[str] = None
    preferences: Optional[Dict[str, str]] = None
    trc20_wallet: Optional[str] = None  # 绑定的 TRC20 钱包地址
    wallet_bound_at: Optional[str] = None  # 钱包绑定时间
    created_at: str
    updated_at: Optional[str] = None
    last_login_at: Optional[str] = None


class BinanceAPIConfig(BaseModel):
    """币安 API 配置"""

    api_key: str = Field(..., min_length=1)
    api_secret: str = Field(..., min_length=1)
    code: str = Field(..., min_length=6, max_length=6, description="验证码")


class SocialLinksUpdate(BaseModel):
    """社交媒体链接更新"""

    social_links: Dict[str, str] = Field(
        default_factory=dict,
        description='社交媒体链接，如 {"x": "https://x.com/username", "telegram": "https://telegram.me/username"}',
    )


class AvatarUpdate(BaseModel):
    """头像更新"""

    avatar_url: str = Field(..., max_length=500, description="头像URL")


class AvatarUploadResponse(BaseModel):
    """头像上传响应"""

    success: bool
    message: str
    avatar_url: str


class UserProfileUpdate(BaseModel):
    """用户信息更新"""

    nickname: Optional[str] = Field(None, max_length=50, description="昵称")
    bio: Optional[str] = Field(None, max_length=500, description="个人简介")
    avatar_url: Optional[str] = Field(None, max_length=500, description="头像URL")
    social_links: Optional[Dict[str, str]] = Field(default_factory=dict, description="社交媒体链接")
    preferences: Optional[Dict[str, str]] = Field(default_factory=dict, description="偏好设置: language/currency/theme")


# ==================== 工具函数 ====================


def create_access_token(data: dict, expires_delta: timedelta = None):
    """创建访问令牌"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


async def _ensure_session_active(user_id: int, jti: str) -> bool:
    """检查Redis中的会话是否有效"""
    redis_conn = redis_client.redis_client
    if not redis_conn:
        logger.error("Redis未初始化")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="会话服务暂不可用")

    session_key = f"hl_user:session:{user_id}:{jti}"
    try:
        exists = await redis_conn.exists(session_key)
        return bool(exists)
    except Exception as exc:
        logger.exception("校验 Redis 会话失败: %s", exc)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="会话服务暂不可用")


async def _store_session(user_id: int, jti: str, ttl_seconds: int):
    """将会话信息写入Redis（单终端登录：先清除旧会话）"""
    redis_conn = redis_client.redis_client
    if not redis_conn:
        logger.error("Redis未初始化")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="会话服务暂不可用")

    try:
        pattern = f"hl_user:session:{user_id}:*"
        cursor = 0
        while True:
            cursor, keys = await redis_conn.scan(cursor, match=pattern, count=100)
            if keys:
                await redis_conn.delete(*keys)
            if cursor == 0:
                break

        session_key = f"hl_user:session:{user_id}:{jti}"
        await redis_conn.set(session_key, "1", ex=ttl_seconds)
    except Exception as exc:
        logger.exception("写入 Redis 会话失败: %s", exc)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="会话服务暂不可用")


async def _revoke_session(user_id: int, jti: str):
    """从Redis中撤销会话"""
    redis_conn = redis_client.redis_client
    if not redis_conn:
        return

    session_key = f"hl_user:session:{user_id}:{jti}"
    try:
        await redis_conn.delete(session_key)
    except Exception as exc:
        logger.exception("撤销 Redis 会话失败: %s", exc)


def _extract_hl_bearer_token(
    credentials: Optional[HTTPAuthorizationCredentials],
    *,
    required: bool,
) -> Optional[str]:
    if credentials and credentials.scheme.lower() == "bearer" and credentials.credentials:
        return credentials.credentials

    if required:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无法验证凭据",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return None


async def get_current_hl_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(hl_http_bearer),
    db: AsyncSession = Depends(get_async_db),
):
    """获取当前跟单用户"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = _extract_hl_bearer_token(credentials, required=True)

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
        if email is None or jti is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    result = await db.execute(
        select(HLUser).filter(HLUser.email == email).execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise credentials_exception

    if not await _ensure_session_active(user.id, jti):
        raise credentials_exception

    return user


async def get_current_hl_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(hl_http_bearer),
    db: AsyncSession = Depends(get_async_db),
) -> Optional[HLUser]:
    token = _extract_hl_bearer_token(credentials, required=False)
    if not token:
        return None

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
        if email is None or jti is None:
            return None
    except JWTError:
        return None

    result = await db.execute(
        select(HLUser).filter(HLUser.email == email).execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None:
        return None

    if not await _ensure_session_active(user.id, jti):
        return None

    return user


async def calculate_unrealized_pnl(positions: list, db: AsyncSession) -> float:
    """币安WS实时价格计算未实现盈亏（"""
    if not positions:
        return 0.0

    total_unrealized_pnl = 0.0

    # 收集所有交易对
    symbols = set()
    position_map = {}
    for pos in positions:
        symbol = pos.symbol
        symbols.add(symbol)
        if symbol not in position_map:
            position_map[symbol] = []
        position_map[symbol].append(pos)

    # 获取价格（优先WebSocket，失效降级到API）
    prices = {}

    try:
        from app.services.binance.price_websocket_service import get_price_ws_service

        # 从WebSocket获取实时价格
        price_ws = get_price_ws_service()
        ws_stats = price_ws.get_stats()
        prices = price_ws.get_prices(list(symbols))

        # 降级保护：只在WebSocket完全失效时才降级
        missing_symbols = symbols - set(prices.keys())
        if missing_symbols:
            # 检查WebSocket服务状态
            ws_running = ws_stats.get("running", False)
            cached_count = ws_stats.get("cached_symbols", 0)

            # WebSocket未运行 且 缓存为空 才降级
            if not ws_running and cached_count == 0:
                logger.warning(
                    f"WebSocket服务未运行且无缓存，降级到API查询 {len(missing_symbols)}/{len(symbols)} 个币种"
                )

                from app.core.rate_limiter_integration import WeightContext

                # 限制：最多降级查询5个币种，避免API消耗过大
                limited_symbols = list(missing_symbols)[:5]
                if len(missing_symbols) > 5:
                    logger.warning(f"降级查询限制：仅查询前5个币种，跳过 {len(missing_symbols) - 5} 个")

                async with BinanceService() as binance_service:
                    for symbol in limited_symbols:
                        try:
                            # 添加限流保护
                            async with WeightContext("get_24hr_ticker", is_background=False):
                                ticker = await binance_service.get_24hr_ticker(symbol)
                                mark_price = float(ticker.get("markPrice", 0))
                                if mark_price > 0:
                                    prices[symbol] = mark_price
                        except Exception as e:
                            logger.warning(f"降级API获取{symbol}价格失败: {e}")
            else:
                # 不降级，等待WebSocket推送
                logger.debug(
                    f"WebSocket运行中(缓存{cached_count}个币种)，{len(missing_symbols)}个币种暂无价格，等待推送"
                )

    except Exception as e:
        logger.warning(f"获取标记价格失败: {e}")
        return 0.0

    # 计算未实现盈亏
    for symbol, pos_list in position_map.items():
        mark_price = prices.get(symbol)
        if not mark_price:
            continue

        for pos in pos_list:
            entry_price = float(pos.avg_entry_price or 0)
            size = float(pos.total_size or 0)

            if entry_price <= 0 or size == 0:
                continue

            # 计算盈亏
            if pos.side == "LONG":
                # 多头: (标记价格 - 入场价) × 数量
                pnl = (mark_price - entry_price) * size
            else:
                # 空头: (入场价 - 标记价格) × 数量
                pnl = (entry_price - mark_price) * size

            total_unrealized_pnl += pnl

    return total_unrealized_pnl


# ==================== API 端点 ====================


@router.get("/me", response_model=HLUserResponse)
async def get_current_user_info(current_user: HLUser = Depends(get_current_hl_user)):
    """获取当前跟单用户信息"""
    return HLUserResponse(
        id=current_user.id,
        username=current_user.username,
        email=current_user.email,
        nickname=current_user.nickname,
        bio=current_user.bio,
        is_active=current_user.is_active,
        is_premium=current_user.is_premium or False,
        is_demo=current_user.is_demo or False,
        has_binance_config=current_user.has_binance_config,
        social_links=current_user.social_links or {},
        avatar_url=current_user.avatar_url,
        preferences=current_user.preferences or {},
        trc20_wallet=current_user.trc20_wallet,
        wallet_bound_at=current_user.wallet_bound_at.isoformat() if current_user.wallet_bound_at else None,
        created_at=current_user.created_at.isoformat() if current_user.created_at else None,
        updated_at=current_user.updated_at.isoformat() if current_user.updated_at else None,
        last_login_at=current_user.last_login_at.isoformat() if current_user.last_login_at else None,
    )


@router.put("/me", response_model=HLUserResponse)
async def update_current_user_profile(
    profile_data: UserProfileUpdate,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """更新当前用户信息（昵称、简介、头像、社交链接、偏好设置）"""
    # 更新字段（只更新非空字段）
    if profile_data.nickname is not None:
        current_user.nickname = profile_data.nickname
    if profile_data.bio is not None:
        current_user.bio = profile_data.bio
    if profile_data.avatar_url is not None:
        current_user.avatar_url = profile_data.avatar_url
    if profile_data.social_links is not None:
        current_user.social_links = profile_data.social_links

    # 提前提取需要的值，避免 refresh 后访问触发懒加载
    user_id = current_user.id
    username = current_user.username
    user_email = current_user.email
    nickname = current_user.nickname
    bio = current_user.bio
    is_active = current_user.is_active
    is_premium = current_user.is_premium or False
    is_demo = current_user.is_demo or False
    has_binance_config = current_user.has_binance_config
    social_links = current_user.social_links or {}
    avatar_url = current_user.avatar_url
    preferences = current_user.preferences or {}
    trc20_wallet = current_user.trc20_wallet
    wallet_bound_at = current_user.wallet_bound_at
    created_at = current_user.created_at
    updated_at = current_user.updated_at
    last_login_at = current_user.last_login_at

    await db.commit()
    await db.refresh(current_user)

    logger.info(f"用户 {username} 更新个人资料")

    return HLUserResponse(
        id=user_id,
        username=username,
        email=user_email,
        nickname=nickname,
        bio=bio,
        is_active=is_active,
        is_premium=is_premium,
        is_demo=is_demo,
        has_binance_config=has_binance_config,
        social_links=social_links,
        avatar_url=avatar_url,
        preferences=preferences,
        trc20_wallet=trc20_wallet,
        wallet_bound_at=wallet_bound_at.isoformat() if wallet_bound_at else None,
        created_at=created_at.isoformat() if created_at else None,
        updated_at=updated_at.isoformat() if updated_at else None,
        last_login_at=last_login_at.isoformat() if last_login_at else None,
    )


async def clear_currency_related_cache(user_id: int):
    """清理用户货币相关的缓存"""

    redis_conn = redis_client.redis_client
    if not redis_conn:
        return

    try:
        # 清理资产列表缓存
        assets_cache_key = f"hl_user:wallet:assets:{user_id}"
        await redis_conn.delete(assets_cache_key)
        logger.debug(f"已清理用户 {user_id} 的资产列表缓存")
    except Exception as e:
        logger.warning(f"清理资产列表缓存失败: {e}")


@router.put("/me/preferences", response_model=HLUserResponse)
async def update_user_preferences(
    preferences: dict, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """更新用户偏好设置（语言、货币、主题）"""
    # 验证 preferences 包含允许的字段
    allowed_keys = {"language", "currency", "theme"}
    invalid_keys = set(preferences.keys()) - allowed_keys
    if invalid_keys:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无效的偏好设置字段: {invalid_keys}，允许的字段: {allowed_keys}",
        )

    # 验证字段值
    if "language" in preferences and preferences["language"] not in ["zh", "en"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的 language 值，允许的值: zh, en")
    if "currency" in preferences and preferences["currency"] not in ["CNY", "USDT", "BTC"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="无效的 currency 值，允许的值: CNY, USDT, BTC"
        )
    if "theme" in preferences and preferences["theme"] not in ["light", "dark"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的 theme 值，允许的值: light, dark")

    # 重要：在当前 session 中重新获取用户，避免 detached 对象导致的 MissingGreenlet
    # get_current_hl_user 中的用户对象属于不同的 session，可能在访问属性时触发 lazy load 失败
    user_id = current_user.id
    result = await db.execute(select(HLUser).filter(HLUser.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    # 更新偏好设置（需要创建新字典，SQLAlchemy JSON 字段通过引用检测变化）
    current_preferences = (user.preferences or {}).copy()
    old_currency = current_preferences.get("currency", "USDT")
    current_preferences.update(preferences)
    user.preferences = current_preferences

    # 如果货币设置发生变化，清理相关缓存
    new_currency = current_preferences.get("currency", "USDT")
    # 在 commit 前提取所有需要的字段，避免 sqlalchemy 过期状态
    username = user.username
    email = user.email
    nickname = user.nickname
    bio = user.bio
    is_active = user.is_active
    is_premium = user.is_premium or False
    is_demo = user.is_demo or False
    has_binance_config = user.has_binance_config
    social_links = user.social_links or {}
    avatar_url = user.avatar_url
    trc20_wallet = user.trc20_wallet
    wallet_bound_at = user.wallet_bound_at
    created_at = user.created_at
    updated_at = user.updated_at
    last_login_at = user.last_login_at

    if old_currency != new_currency:
        await clear_currency_related_cache(user_id)
        logger.info(f"用户 {username} 货币设置从 {old_currency} 切换到 {new_currency}，已清理缓存")

    await db.commit()

    logger.info(f"用户 {username} 更新偏好设置: {preferences}")

    return HLUserResponse(
        id=user_id,
        username=username,
        email=email,
        nickname=nickname,
        bio=bio,
        is_active=is_active,
        is_premium=is_premium,
        is_demo=is_demo,
        has_binance_config=has_binance_config,
        social_links=social_links,
        avatar_url=avatar_url,
        preferences=current_preferences,
        trc20_wallet=trc20_wallet,
        wallet_bound_at=wallet_bound_at.isoformat() if wallet_bound_at else None,
        created_at=created_at.isoformat() if created_at else None,
        updated_at=updated_at.isoformat() if updated_at else None,
        last_login_at=last_login_at.isoformat() if last_login_at else None,
    )


@router.put("/me/social-links")
async def update_social_links(
    social_data: SocialLinksUpdate,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """更新当前用户的社交媒体链接"""
    current_user.social_links = social_data.social_links
    await db.commit()
    db.refresh(current_user)

    logger.info(f"用户 {current_user.username} 更新社交媒体链接: {social_data.social_links}")

    return {"success": True, "message": "社交媒体链接更新成功", "social_links": current_user.social_links}


@router.post("/me/avatar", response_model=AvatarUploadResponse)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """上传用户头像"""
    # 验证文件大小
    contents = await file.read()
    if len(contents) > settings.AVATAR_MAX_SIZE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="图片大小不能超过 5MB")

    # 验证文件类型
    if file.content_type not in settings.AVATAR_ALLOWED_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持 jpg, png, webp 格式")

    # 确定文件扩展名
    ext = ".jpg"
    if file.content_type == "image/png":
        ext = ".png"
    elif file.content_type == "image/webp":
        ext = ".webp"

    # 保存文件 - 使用与 main.py 相同的方法获取根目录
    # main.py 使用: os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")
    # hyperliquid_auth.py 在 app/api/endpoints/ 下，需要用 ".." 三次才能到达项目根目录 (endpoints -> api -> app -> backend)
    root_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
    uploads_dir = os.path.join(root_dir, "uploads", "avatars")
    # 确保上传目录存在
    os.makedirs(uploads_dir, exist_ok=True)
    filename = f"{current_user.id}{ext}"
    filepath = os.path.join(uploads_dir, filename)

    with open(filepath, "wb") as f:
        f.write(contents)

    # 更新数据库
    avatar_url = f"/uploads/avatars/{filename}"
    current_user.avatar_url = avatar_url
    username = current_user.username  # 在 commit 前获取，避免 sqlalchemy 过期状态
    await db.commit()

    logger.info(f"用户 {username} 上传头像: {avatar_url}")

    return AvatarUploadResponse(success=True, message="头像更新成功", avatar_url=avatar_url)


@router.get("/me/binance-config")
async def get_binance_config(current_user: HLUser = Depends(get_current_hl_user)):
    """获取当前用户的币安API配置"""
    return {
        "success": True,
        "data": {
            "id": current_user.id,
            "username": current_user.username,
            "binance_api_key": current_user.binance_api_key or "",
            "binance_api_secret": current_user.binance_api_secret or "",
            "has_binance_config": current_user.has_binance_config,
            "created_at": current_user.created_at.isoformat() if current_user.created_at else "",
        },
    }


@router.get("/wallet-balance")
async def get_wallet_balance(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """获取用户的币安钱包余额"""

    # 提前提取所有需要的用户字段，避免 commit 后访问触发懒加载
    user_id = current_user.id
    user_username = current_user.username
    user_email = current_user.email
    user_is_demo = current_user.is_demo
    user_demo_balance = float(current_user.demo_balance or 10000.0) if current_user.is_demo else 0.0
    user_created_at = current_user.created_at.isoformat() if current_user.created_at else ""
    user_binance_api_key = current_user.binance_api_key
    user_binance_api_secret = current_user.binance_api_secret
    user_binance_balance = current_user.binance_balance
    user_balance_updated_at = current_user.balance_updated_at
    user_preferences = current_user.preferences or {}

    currency = user_preferences.get("currency", "USDT")

    # 获取汇率转换器
    converter = get_currency_converter()

    async def convert_amount(amount: float) -> float:
        """转换金额到目标货币"""
        if currency.upper() == "USDT" or amount is None:
            return amount
        return await converter.convert(amount, currency)

    def format_api_key(key: str) -> str:
        if not key or len(key) < 10:
            return key or ""
        return f"{key[:6]}...{key[-4:]}"

    def format_api_secret(secret: str) -> str:
        """脱敏 API Secret，只显示前4位和后4位"""
        if not secret or len(secret) < 10:
            return secret or ""
        return f"{secret[:4]}...{secret[-4:]}"

    def decrypt_api_key(encrypted_key: str) -> str:
        if not encrypted_key:
            return ""
        try:
            return encryption_service.decrypt(encrypted_key)
        except Exception:
            return encrypted_key

    if user_is_demo:
        from app.models.hyperliquid_models import HLCopyConfig, HLCopyPosition

        demo_balance = user_demo_balance

        margin_used = 0.0
        positions = []
        try:
            result = await db.execute(
                select(HLCopyPosition)
                .join(HLCopyConfig)
                .filter(HLCopyConfig.user_id == user_id, HLCopyPosition.status == "open")
            )
            positions = result.scalars().all()

            for pos in positions:
                entry_value = (pos.total_size or 0) * (pos.avg_entry_price or 0)
                leverage = pos.max_leverage or 1
                if leverage < 1:
                    leverage = 1
                margin_used += entry_value / leverage
        except Exception as e:
            logger.warning(f"[DEMO] 计算已用保证金失败: {e}")

        # 计算未实现盈亏
        unrealized_pnl = await calculate_unrealized_pnl(positions, db)
        total_assets = demo_balance + margin_used + unrealized_pnl

        logger.info(
            f"[DEMO] 模拟账户: 总资产={total_assets:.2f}, "
            f"可用={demo_balance:.2f}, 保证金={margin_used:.2f}, "
            f"未实现盈亏={unrealized_pnl:.2f}"
        )

        # Demo 用户模拟今日已实现盈亏
        import random

        realized_pnl_today = round(random.uniform(-50, 100), 2)

        # 转换货币
        converted_total = await convert_amount(total_assets)
        converted_unrealized = await convert_amount(unrealized_pnl)
        converted_realized = await convert_amount(realized_pnl_today)
        converted_margin = await convert_amount(margin_used)
        converted_available = await convert_amount(demo_balance)

        return {
            "success": True,
            "data": {
                "username": user_username,
                "apiKey": "DEMO_API_KEY",
                "apiKeyDisplay": "DEMO...KEY",
                "apiSecret": "DEMO_API_SECRET",
                "totalAssets": converted_total,
                "unrealizedPnl": converted_unrealized,
                "realizedPnlToday": converted_realized,
                "margin": converted_margin,
                "availableBalance": converted_available,
                "createdAt": user_created_at,
                "updateTime": int(datetime.now(timezone.utc).timestamp() * 1000),
                "isActive": True,
                "currency": currency.upper(),
            },
        }

    if not user_binance_api_key or not user_binance_api_secret:
        return {
            "success": True,
            "data": {
                "username": user_username,
                "apiKey": "",
                "apiKeyDisplay": "",
                "apiSecret": "",
                "totalAssets": 0,
                "unrealizedPnl": 0,
                "realizedPnlToday": 0,
                "margin": 0,
                "availableBalance": 0,
                "createdAt": user_created_at,
                "updateTime": 0,
                "isActive": False,
            },
        }

    decrypted_api_key = decrypt_api_key(user_binance_api_key)
    decrypted_api_secret = decrypt_api_key(user_binance_api_secret)

    balance_updated_at = user_balance_updated_at
    cached_balance = float(user_binance_balance or 0)
    now = datetime.now()
    need_api_call = False

    if not balance_updated_at:
        need_api_call = True
    else:
        last_update = balance_updated_at.replace(tzinfo=None) if balance_updated_at.tzinfo else balance_updated_at
        minutes_since = (now - last_update).total_seconds() / 60

        if cached_balance < 10 and minutes_since >= 5:
            need_api_call = True
        elif cached_balance < 100 and minutes_since >= 30:
            need_api_call = True
        elif cached_balance < 500 and minutes_since >= 60:
            need_api_call = True
        elif cached_balance < 1000 and minutes_since >= 120:
            need_api_call = True
        elif last_update.date() < now.date():
            need_api_call = True

    if not need_api_call and user_binance_balance is not None:
        from app.models.hyperliquid_models import HLCopyConfig, HLCopyPosition

        result = await db.execute(select(HLCopyConfig.id).filter(HLCopyConfig.user_id == user_id))
        config_ids = list(result.scalars().all())

        margin_used = 0.0

        if config_ids:
            result = await db.execute(
                select(HLCopyPosition).filter(HLCopyPosition.config_id.in_(config_ids), HLCopyPosition.status == "open")
            )
            positions = result.scalars().all()

            for pos in positions:
                entry_value = (pos.total_size or 0) * (pos.avg_entry_price or 0)
                leverage = pos.max_leverage or 1
                margin_used += entry_value / leverage
        else:
            positions = []

        available_balance = float(user_binance_balance or 0)

        # 计算未实现盈亏
        unrealized_pnl = await calculate_unrealized_pnl(positions, db)
        total_assets = available_balance + margin_used + unrealized_pnl

        # 从 Redis 缓存获取今日已实现盈亏（与余额缓存频率保持一致）
        realized_pnl_today = 0.0
        cache_key = get_realized_pnl_cache_key(user_id)
        redis_conn = redis_client.redis_client
        if redis_conn:
            try:
                cached_value = await redis_conn.get(cache_key)
                if cached_value is not None:
                    realized_pnl_today = float(cached_value)
            except Exception as e:
                logger.warning(f"获取今日已实现盈亏缓存失败: {e}")

        logger.debug(
            f"使用缓存余额: {available_balance:.2f} USDT, "
            f"未实现盈亏: {unrealized_pnl:.2f}, 今日已实现盈亏: {realized_pnl_today:.2f}"
        )
        # 转换货币
        converted_total = await convert_amount(total_assets)
        converted_unrealized = await convert_amount(unrealized_pnl)
        converted_realized = await convert_amount(realized_pnl_today)
        converted_margin = await convert_amount(margin_used)
        converted_available = await convert_amount(available_balance)

        return {
            "success": True,
            "data": {
                "username": user_username,
                "apiKey": format_api_key(decrypted_api_key),
                "apiKeyDisplay": format_api_key(decrypted_api_key),
                "apiSecret": format_api_secret(decrypted_api_secret),
                "totalAssets": converted_total,
                "unrealizedPnl": converted_unrealized,
                "realizedPnlToday": converted_realized,
                "margin": converted_margin,
                "availableBalance": converted_available,
                "createdAt": user_created_at,
                "updateTime": int(balance_updated_at.timestamp() * 1000) if balance_updated_at else 0,
                "isActive": True,
                "currency": currency.upper(),
            },
        }

    # API 调用路径...
    try:
        async with BinanceService() as binance_service:
            async with WeightContext("get_account_info", is_background=False):
                account_info = await binance_service.get_account_info(
                    decrypted_api_key, decrypted_api_secret
                )

            total_unrealized_profit = float(account_info.get("totalUnrealizedProfit", 0))
            total_margin_balance = float(account_info.get("totalMarginBalance", 0))
            total_initial_margin = float(account_info.get("totalInitialMargin", 0))
            available_balance = float(account_info.get("availableBalance", 0))
            update_time = account_info.get("updateTime", 0)

            # 获取今日已实现盈亏
            realized_pnl_today = await get_today_realized_pnl(current_user.id, decrypted_api_key, decrypted_api_secret)

            current_user.binance_balance = available_balance
            current_user.balance_updated_at = datetime.now()
            await db.commit()

            logger.info(
                f"刷新用户余额: {available_balance:.2f} USDT (从币安API), 今日已实现盈亏: {realized_pnl_today:.2f}"
            )

            # 转换货币
            converted_total = await convert_amount(total_margin_balance)
            converted_unrealized = await convert_amount(total_unrealized_profit)
            converted_realized = await convert_amount(realized_pnl_today)
            converted_margin = await convert_amount(total_initial_margin)
            converted_available = await convert_amount(available_balance)

            return {
                "success": True,
                "data": {
                    "username": user_username,
                    "apiKey": format_api_key(decrypted_api_key),
                    "apiKeyDisplay": format_api_key(decrypted_api_key),
                    "apiSecret": format_api_secret(decrypted_api_secret),
                    "totalAssets": converted_total,
                    "unrealizedPnl": converted_unrealized,
                    "realizedPnlToday": converted_realized,
                    "margin": converted_margin,
                    "availableBalance": converted_available,
                    "createdAt": user_created_at,
                    "updateTime": update_time,
                    "isActive": True,
                    "currency": currency.upper(),
                },
            }
    except Exception as e:
        logger.exception(f"获取币安余额失败: {e}")
        available_balance = cached_balance
        converted_total = await convert_amount(available_balance)
        converted_available = await convert_amount(available_balance)

        return {
            "success": True,
            "data": {
                "username": user_username,
                "apiKey": format_api_key(decrypted_api_key),
                "apiKeyDisplay": format_api_key(decrypted_api_key),
                "apiSecret": format_api_secret(decrypted_api_secret),
                "totalAssets": converted_total,
                "unrealizedPnl": 0,
                "realizedPnlToday": 0,
                "margin": 0,
                "availableBalance": converted_available,
                "createdAt": user_created_at,
                "updateTime": 0,
                "isActive": False,
                "currency": currency.upper(),
            },
        }


# 资产列表缓存配置
ASSETS_CACHE_TTL = 7200  # 2小时（秒）


def get_assets_cache_key(user_id: int) -> str:
    """获取用户资产列表缓存Key"""
    return f"hl_user:wallet:assets:{user_id}"


@router.get("/assets")
async def get_user_assets(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """获取用户的币安资产列表（2小时缓存）

    根据用户偏好设置返回对应币种的资产估值
    """

    # 获取用户偏好设置中的货币类型
    user_preferences = current_user.preferences or {}
    currency = user_preferences.get("currency", "USDT")
    converter = get_currency_converter()

    async def convert_value(value: float) -> float:
        if currency.upper() == "USDT" or value is None:
            return value
        return await converter.convert(value, currency)

    # Demo 用户返回空列表
    if current_user.is_demo:
        return {"success": True, "data": {"assets": [], "positions": []}, "updateTime": 0, "currency": currency.upper()}

    # 未绑定币安账户
    if not current_user.binance_api_key or not current_user.binance_api_secret:
        return {"success": True, "data": {"assets": [], "positions": []}, "updateTime": 0, "currency": currency.upper()}

    # 解密 API Key

    try:
        api_key = encryption_service.decrypt(current_user.binance_api_key)
        api_secret = encryption_service.decrypt(current_user.binance_api_secret)
    except Exception as e:
        logger.exception(f"API密钥解密失败: {e}")
        return {"success": False, "data": {"assets": [], "positions": []}, "error": "API密钥解密失败"}

    # 尝试从 Redis 缓存获取
    cache_key = get_assets_cache_key(current_user.id)
    redis_conn = redis_client.redis_client

    if redis_conn:
        try:
            cached_data = await redis_conn.get(cache_key)
            if cached_data:
                logger.debug(f"用户 {current_user.id} 资产列表命中缓存")
                # Redis 返回的是 string，需要 json.loads
                cached_data = json.loads(cached_data)
                # 转换货币（walletBalance, availableBalance, unrealizedProfit, marginBalance 都是 USDT 值）
                assets = cached_data.get("assets", [])
                for asset in assets:
                    if "walletBalance" in asset and asset["walletBalance"]:
                        asset["walletBalance"] = await convert_value(float(asset["walletBalance"]))
                    if "availableBalance" in asset and asset["availableBalance"]:
                        asset["availableBalance"] = await convert_value(float(asset["availableBalance"]))
                    if "unrealizedProfit" in asset and asset["unrealizedProfit"]:
                        asset["unrealizedProfit"] = await convert_value(float(asset["unrealizedProfit"]))
                    if "marginBalance" in asset and asset["marginBalance"]:
                        asset["marginBalance"] = await convert_value(float(asset["marginBalance"]))
                return {
                    "success": True,
                    "data": {"assets": assets, "positions": cached_data.get("positions", [])},
                    "updateTime": cached_data.get("updateTime", 0),
                    "currency": currency.upper(),
                }
        except Exception as e:
            logger.warning(f"获取资产列表缓存失败: {e}")

    # 缓存未命中，从币安 API 获取
    try:
        async with BinanceService() as binance_service:
            account_data = await binance_service.get_assets(api_key, api_secret)

            # 转换资产货币（walletBalance, availableBalance, unrealizedProfit, marginBalance 都是 USDT 值）
            assets = account_data.get("assets", [])
            for asset in assets:
                if "walletBalance" in asset and asset["walletBalance"]:
                    asset["walletBalance"] = await convert_value(float(asset["walletBalance"]))
                if "availableBalance" in asset and asset["availableBalance"]:
                    asset["availableBalance"] = await convert_value(float(asset["availableBalance"]))
                if "unrealizedProfit" in asset and asset["unrealizedProfit"]:
                    asset["unrealizedProfit"] = await convert_value(float(asset["unrealizedProfit"]))
                if "marginBalance" in asset and asset["marginBalance"]:
                    asset["marginBalance"] = await convert_value(float(asset["marginBalance"]))

            # 缓存到 Redis（2小时）
            cache_data = {
                "assets": account_data.get("assets", []),  # 缓存原始值
                "positions": account_data.get("positions", []),
                "updateTime": account_data.get("updateTime", int(datetime.now(timezone.utc).timestamp() * 1000)),
            }
            if redis_conn:
                try:
                    await redis_conn.set(cache_key, json.dumps(cache_data), ex=ASSETS_CACHE_TTL)
                    logger.debug(f"用户 {current_user.id} 资产和持仓列表已缓存，TTL={ASSETS_CACHE_TTL}秒")
                except Exception as e:
                    logger.warning(f"缓存资产和持仓列表失败: {e}")

            return {
                "success": True,
                "data": {"assets": assets, "positions": account_data.get("positions", [])},
                "updateTime": cache_data["updateTime"],
                "currency": currency.upper(),
            }
    except Exception as e:
        logger.exception(f"获取资产列表失败: {e}")
        return {
            "success": False,
            "data": {"assets": [], "positions": []},
            "error": str(e),
            "currency": currency.upper(),
        }


# 收益历史接口
INCOME_PERIODS = {
    "7d": 7 * 24 * 60 * 60 * 1000,  # 7天
    "30d": 30 * 24 * 60 * 60 * 1000,  # 30天
    "90d": 90 * 24 * 60 * 60 * 1000,  # 90天
}
INCOME_CACHE_TTL = 86400  # 1天（秒）
REALIZED_PNL_CACHE_TTL = 300  # 5分钟（与余额最小刷新间隔一致）


def get_realized_pnl_cache_key(user_id: int) -> str:
    """获取今日已实现盈亏缓存Key"""
    return f"hl_user:wallet:realized_pnl:{user_id}"


async def get_today_realized_pnl(user_id: int, api_key: str, api_secret: str, force_refresh: bool = False) -> float:
    """获取用户今日已实现盈亏（带Redis缓存）"""

    cache_key = get_realized_pnl_cache_key(user_id)
    redis_conn = redis_client.redis_client

    # 尝试从缓存获取
    if not force_refresh and redis_conn:
        try:
            cached_value = await redis_conn.get(cache_key)
            if cached_value is not None:
                logger.debug(f"从缓存获取用户 {user_id} 今日已实现盈亏: {cached_value}")
                return float(cached_value)
        except Exception as e:
            logger.warning(f"获取今日已实现盈亏缓存失败: {e}")

    # 从API获取
    try:
        async with BinanceService() as binance_service:
            # 获取今日0点到现在的时间戳
            now = datetime.now()
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            start_time = int(start_of_day.timestamp() * 1000)

            income_list = await binance_service.get_income_history(
                api_key=api_key, secret_key=api_secret, start_time=start_time, income_type="REALIZED_PNL", limit=100
            )

            # 累加今日已实现盈亏
            total_realized_pnl = 0.0
            for item in income_list:
                pnl = float(item.get("income", 0))
                total_realized_pnl += pnl

            # 存入缓存
            if redis_conn:
                try:
                    await redis_conn.set(cache_key, str(total_realized_pnl), ex=REALIZED_PNL_CACHE_TTL)
                    logger.debug(f"缓存用户 {user_id} 今日已实现盈亏: {total_realized_pnl}")
                except Exception as e:
                    logger.warning(f"缓存今日已实现盈亏失败: {e}")

            return total_realized_pnl
    except Exception as e:
        logger.exception(f"获取今日已实现盈亏失败: {e}")
        return 0.0


class IncomeHistoryPeriod(str):
    """收益历史周期"""

    pass


@router.get("/income-history")
# @limiter.limit("30/minute")  # 临时禁用以排查 anyio.WouldBlock 问题
async def get_income_history(
    request: Request,
    period: str = Query("30d", pattern="^(7d|30d|90d|all)$"),
    force_refresh: bool = Query(False),
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """获取用户收益历史（收益率曲线图数据）"""

    # Demo 用户返回模拟数据
    if current_user.is_demo:
        # 生成模拟数据
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        period_ms = INCOME_PERIODS.get(period, INCOME_PERIODS["30d"])
        start_time = now - period_ms

        # 生成随机模拟收益数据
        import random

        income_list = []
        total_pnl = 0.0
        days = period_ms // (24 * 60 * 60 * 1000)
        current_balance = 10000.0

        for i in range(min(days, 30)):
            day_time = start_time + i * (24 * 60 * 60 * 1000)
            daily_pnl = random.uniform(-50, 100)
            current_balance += daily_pnl
            total_pnl += daily_pnl
            income_list.append(
                {
                    "incomeType": "REALIZED_PNL",
                    "income": round(daily_pnl, 2),
                    "asset": "USDT",
                    "time": day_time,
                    "tradeId": i,
                    "remark": f"Demo trade {i}",
                }
            )

        # 生成盈亏曲线图数据（累计）
        pnl_chart_data = []
        running_balance = 10000.0
        initial_balance = 10000.0
        for i, income in enumerate(income_list):
            running_balance += income["income"]
            pnl_chart_data.append(
                {
                    "date": datetime.fromtimestamp(income["time"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
                    "value": round(running_balance, 2),
                }
            )

        # 生成收益率曲线数据（累计收益率 = 累计盈亏 / 初始本金）
        return_rate_chart_data = []
        running_pnl = 0.0
        for i, income in enumerate(income_list):
            running_pnl += income["income"]
            return_rate = (running_pnl / initial_balance) * 100  # 转换为百分比
            return_rate_chart_data.append(
                {
                    "date": datetime.fromtimestamp(income["time"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d"),
                    "value": round(return_rate, 2),
                }
            )

        return {
            "success": True,
            "data": {
                "period": period,
                "incomeList": income_list,
                "totalPnl": round(total_pnl, 2),
                "chartData": pnl_chart_data,
                "returnRateChartData": return_rate_chart_data,
                "initialBalance": initial_balance,
            },
        }

    # 检查币安 API 配置
    if not current_user.binance_api_key or not current_user.binance_api_secret:
        return {"success": False, "error": "请先绑定币安API"}

    # 直接传递加密的密钥，BinanceService 内部会处理解密
    api_key = current_user.binance_api_key
    api_secret = current_user.binance_api_secret

    # 构建缓存 key
    cache_key = f"hl_user:income:{current_user.id}:{period}"

    # 尝试从缓存获取
    if not force_refresh:
        try:
            redis_conn = redis_client.redis_client
            if redis_conn:
                cached = await redis_conn.get(cache_key)
                if cached:
                    logger.debug(f"从缓存获取收益历史: {cache_key}")
                    return {"success": True, "data": json.loads(cached), "cached": True}
        except Exception as e:
            logger.warning(f"获取收益历史缓存失败: {e}")

    # 计算时间范围
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    if period == "all":
        start_time = None
    else:
        period_ms = INCOME_PERIODS.get(period, INCOME_PERIODS["30d"])
        start_time = now - period_ms

    # 调用币安 API
    initial_balance = 0.0
    try:
        async with BinanceService() as binance_service:
            # 获取账户信息以计算初始本金
            async with WeightContext("get_account_info", is_background=False):
                account_info = await binance_service.get_account_info(api_key, api_secret)
                if account_info:
                    initial_balance = float(account_info.get("totalInitialMargin", 0))
                    if initial_balance == 0:
                        initial_balance = float(account_info.get("totalMarginBalance", 0))

            # 获取收益历史
            async with WeightContext("get_income_history", is_background=False):
                income_data = await binance_service.get_income_history(
                    api_key=api_key,
                    secret_key=api_secret,
                    start_time=start_time,
                    end_time=now,
                    limit=500,
                )
    except Exception as e:
        logger.exception(f"获取收益历史失败: {e}")
        return {"success": False, "error": f"获取收益历史失败: {str(e)}"}

    # 处理数据
    total_pnl = 0.0
    filtered_income = []

    for item in income_data:
        income_amount = float(item.get("income", 0))
        total_pnl += income_amount
        filtered_income.append(
            {
                "incomeType": item.get("incomeType", ""),
                "income": income_amount,
                "asset": item.get("asset", "USDT"),
                "time": item.get("time", 0),
                "tradeId": item.get("tradeId", 0),
                "remark": item.get("remark", ""),
            }
        )

    # 按时间排序
    filtered_income.sort(key=lambda x: x["time"])

    # 生成曲线图数据（按天汇总）
    daily_pnl: Dict[str, float] = {}

    for income in filtered_income:
        date_key = datetime.fromtimestamp(income["time"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        if date_key not in daily_pnl:
            daily_pnl[date_key] = 0.0
        daily_pnl[date_key] += income["income"]

    # 构建盈亏曲线数据（累计盈亏）
    pnl_chart_data = []
    running_pnl = 0.0
    for date_str in sorted(daily_pnl.keys()):
        running_pnl += daily_pnl[date_str]
        pnl_chart_data.append({"date": date_str, "value": round(running_pnl, 2)})

    # 构建收益率曲线数据（累计收益率 = 累计盈亏 / 初始本金）
    return_rate_chart_data = []
    running_pnl = 0.0
    if initial_balance > 0:
        for date_str in sorted(daily_pnl.keys()):
            running_pnl += daily_pnl[date_str]
            return_rate = (running_pnl / initial_balance) * 100  # 转换为百分比
            return_rate_chart_data.append({"date": date_str, "value": round(return_rate, 2)})

    result_data = {
        "period": period,
        "incomeList": filtered_income,
        "totalPnl": round(total_pnl, 2),
        "chartData": pnl_chart_data,
        "returnRateChartData": return_rate_chart_data,
        "initialBalance": round(initial_balance, 2),
    }

    # 存入缓存
    try:
        redis_conn = redis_client.redis_client
        if redis_conn:
            await redis_conn.set(cache_key, json.dumps(result_data), ex=INCOME_CACHE_TTL)
            logger.debug(f"收益历史已缓存: {cache_key}")
    except Exception as e:
        logger.warning(f"缓存收益历史失败: {e}")

    return {"success": True, "data": result_data, "cached": False}


@router.post("/binance-config")
async def set_binance_config(
    config: BinanceAPIConfig,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(hl_http_bearer),
    db: AsyncSession = Depends(get_async_db),
):
    """配置币安API"""

    # 从 JWT token 直接获取用户信息，避免访问 detached 的 current_user 对象
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = _extract_hl_bearer_token(credentials, required=True)
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
        if email is None or jti is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    # 在当前 session 中重新获取用户
    result = await db.execute(select(HLUser).filter(HLUser.email == email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    # 验证会话
    if not await _ensure_session_active(user.id, jti):
        raise credentials_exception

    # 在调用 email_service 之前提取所有需要的字段，避免后续 user 对象过期导致懒加载失败
    user_email = user.email
    user_is_demo = user.is_demo
    user_username = user.username

    # 验证验证码
    email_service = get_email_verify_service(db)
    valid, error = await email_service.verify_code(user_email, config.code, VerifyCodeType.BIND_API_KEY)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error or "验证码错误或已过期")

    if user_is_demo:
        user.binance_api_key = encryption_service.encrypt("DEMO_API_KEY")
        user.binance_api_secret = encryption_service.encrypt("DEMO_API_SECRET")
        user.has_binance_config = True
        await db.commit()

        logger.info(f"[DEMO] 用户 {user_username} 配置币安 API（模拟账号，跳过验证）")
        return {"success": True, "message": "模拟账号 API 配置成功", "has_binance_config": True}

    try:
        async with BinanceService() as binance_service:
            account_info = await binance_service.get_account_info(config.api_key, config.api_secret)

            if not account_info:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="API密钥无效：无法获取账户信息")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"验证币安API密钥失败: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API密钥验证失败: {str(e)}")

    user.binance_api_key = encryption_service.encrypt(config.api_key)
    user.binance_api_secret = encryption_service.encrypt(config.api_secret)
    user.has_binance_config = True

    await db.commit()

    logger.info(f"用户 {user_username} 配置币安 API（已验证有效）")

    return {"success": True, "message": "币安 API 配置成功", "has_binance_config": True}


@router.delete("/binance-config")
async def delete_binance_config(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """删除币安API配置"""
    # 重要：在当前 session 中重新获取用户，避免 detached 对象导致的 MissingGreenlet
    user_id = current_user.id
    result = await db.execute(select(HLUser).filter(HLUser.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    # 在 commit 前提取所有需要的字段，避免懒加载失败
    username = user.username

    user.binance_api_key = None
    user.binance_api_secret = None
    user.has_binance_config = False

    await db.commit()

    logger.info(f"用户 {username} 删除币安 API 配置")

    return {"success": True, "message": "币安 API 配置已删除"}


@router.post("/logout")
async def logout(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(hl_http_bearer),
    db: AsyncSession = Depends(get_async_db),
):
    """跟单用户登出"""
    token = _extract_hl_bearer_token(credentials, required=True)
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    if not email or not jti:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    result = await db.execute(select(HLUser).filter(HLUser.email == email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    await _revoke_session(user.id, jti)

    logger.info(f"跟单用户登出: {user.username}")
    return {"message": "登出成功"}


@router.post("/send-code", response_model=SendCodeResponse)
# @limiter.limit("10/minute")
async def send_code(
    request: Request,
    req: SendCodeRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """统一发送安全确认验证码接口。"""

    if not req.type:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="验证码类型不能为空")

    try:
        code_type = VerifyCodeType(req.type.upper())
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"无效的验证码类型: {req.type}")

    if code_type not in {VerifyCodeType.BIND_API_KEY, VerifyCodeType.BIND_WALLET}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"不支持的验证码类型: {req.type}")

    email_service = get_email_verify_service(db)
    success, error = await email_service.send_code(
        current_user.email,
        code_type,
        request.client.host if request.client else "",
    )

    if not success:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)

    return SendCodeResponse(success=True, message="验证码已发送到您的邮箱")


class BindWalletRequest(BaseModel):
    """绑定钱包请求"""

    wallet_address: str = Field(..., min_length=34, max_length=34, description="TRC20 钱包地址")
    code: str = Field(..., min_length=6, max_length=6, description="验证码")


class BindWalletResponse(BaseModel):
    """绑定钱包响应"""

    success: bool
    message: str
    trc20_wallet: Optional[str] = None
    wallet_bound_at: Optional[str] = None


@router.post("/wallet/bind", response_model=BindWalletResponse)
async def bind_wallet(
    request: Request,
    req: BindWalletRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """绑定或更新 TRC20 钱包地址"""

    # 验证钱包地址格式（T 开头，34位）
    if not req.wallet_address.startswith("T") or len(req.wallet_address) != 34:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="钱包地址格式错误，应为 T 开头的 34 位地址",
        )

    # 验证验证码
    email_service = get_email_verify_service(db)
    valid, error = await email_service.verify_code(current_user.email, req.code, VerifyCodeType.BIND_WALLET)

    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error or "验证码错误")

    # 更新钱包地址
    current_user.trc20_wallet = req.wallet_address
    current_user.wallet_bound_at = func.now()
    await db.commit()

    logger.info(f"用户 {current_user.username} 绑定钱包成功: {req.wallet_address[:10]}...")

    # 返回绑定时间
    bound_at = current_user.wallet_bound_at.isoformat() if current_user.wallet_bound_at else None

    return BindWalletResponse(
        success=True,
        message="钱包绑定成功",
        trc20_wallet=current_user.trc20_wallet,
        wallet_bound_at=bound_at,
    )


@router.post("/wallet/send-code", response_model=SendCodeResponse)
async def send_wallet_bind_code(
    request: Request,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """发送绑定钱包验证码"""

    email_service = get_email_verify_service(db)

    # 发送验证码
    success, message = await email_service.send_code(
        email=current_user.email,
        code_type=VerifyCodeType.BIND_WALLET,
        ip_address=request.client.host if request.client else None,
    )

    if not success:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

    logger.info(f"发送绑定钱包验证码到用户 {current_user.username}")

    return SendCodeResponse(success=True, message=message)
