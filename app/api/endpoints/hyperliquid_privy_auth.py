from datetime import timedelta
from typing import Any, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.endpoints.hyperliquid_auth import create_access_token, _store_session
from app.core.config import settings
from app.core.database import get_async_db
from app.kelly.services.wallet.worker import get_kelly_onboarding_worker_service
from app.models.hyperliquid_models import HLUser
from app.services.privy.auth_service import (
    PrivyAuthService,
    get_current_privy_claims,
)
from app.utils.logger import setup_logger

router = APIRouter()
logger = setup_logger(__name__)


class PrivyLoginRequest(BaseModel):
    """Privy 登录请求。"""

    user_id: Optional[str] = Field(default=None, description="前端 Privy user.id")
    email: Optional[EmailStr] = Field(default=None, description="前端 Privy 邮箱")
    user_payload: Optional[dict[str, Any]] = Field(default=None, description="前端 Privy user 对象")


class PrivyLoginResponse(BaseModel):
    """Privy 登录响应。"""

    access_token: str
    token_type: str
    user_id: int
    privy_did: str
    email: str
    username: str
    is_premium: bool
    is_new_user: bool


@router.post("/privy-login", response_model=PrivyLoginResponse)
async def privy_login(
    request: PrivyLoginRequest,
    payload: dict[str, Any] = Depends(get_current_privy_claims),
    db: AsyncSession = Depends(get_async_db),
):
    """校验 Privy JWT，并建立 privy_did 到 HLUser 的映射，同时返回系统业务 token。"""
    privy_did = payload["sub"]
    if request.user_id and request.user_id != privy_did:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="user_id 与 Privy token 不一致")

    service = PrivyAuthService(db)
    email = request.email or service.extract_email(token_claims=payload, frontend_user=request.user_payload)
    if not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少可用的邮箱信息")

    frontend_user = request.user_payload or {
        "id": request.user_id or privy_did,
        "email": {"address": email},
    }
    user, is_new_user = await service.sync_user(
        privy_did=privy_did,
        email=email,
        token_claims=payload,
        frontend_user=frontend_user,
    )

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    jti = uuid4().hex
    ttl_seconds = int(access_token_expires.total_seconds())
    await _store_session(user.id, jti, ttl_seconds)
    access_token = create_access_token(data={"sub": user.email, "jti": jti}, expires_delta=access_token_expires)
    _schedule_kelly_onboarding(user.id)

    return _serialize_privy_user(user=user, is_new_user=is_new_user, access_token=access_token)


def _serialize_privy_user(user: HLUser, is_new_user: bool, access_token: str) -> PrivyLoginResponse:
    return PrivyLoginResponse(
        access_token=access_token,
        token_type="bearer",
        user_id=user.id,
        privy_did=user.privy_did or "",
        email=user.email,
        username=user.username,
        is_premium=bool(user.is_premium),
        is_new_user=is_new_user,
    )


def _schedule_kelly_onboarding(user_id: int) -> None:
    """Fire-and-forget Kelly onboarding scheduling after login succeeds."""
    try:
        get_kelly_onboarding_worker_service().schedule_user(user_id)
    except Exception:
        logger.exception("Kelly onboarding scheduling failed user_id=%s", user_id)
