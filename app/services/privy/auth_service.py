import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import uuid4

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_db
from app.models.hyperliquid_models import HLUser
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
privy_http_bearer = HTTPBearer(auto_error=False)


class PrivyJwksService:
    """Privy JWKS 拉取与校验服务。"""

    CACHE_TTL = timedelta(hours=24)

    def __init__(self):
        self._jwks: Optional[dict[str, Any]] = None
        self._expires_at: Optional[datetime] = None
        self._lock = asyncio.Lock()

    async def verify_token(self, token: str) -> dict[str, Any]:
        """校验 Privy JWT，并返回 claims。"""
        try:
            header = jwt.get_unverified_header(token)
        except JWTError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Privy token 格式无效") from exc

        kid = header.get("kid")
        if not kid:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Privy token 缺少 kid")

        algorithm = header.get("alg", "ES256")
        signing_key = await self._get_signing_key(kid)
        try:
            return jwt.decode(token, signing_key, algorithms=[algorithm], audience=settings.PRIVY_APP_ID)
        except JWTError as exc:
            logger.warning("Privy token 校验失败，尝试刷新 JWKS: kid=%s error=%s", kid, exc)
            signing_key = await self._get_signing_key(kid, force_refresh=True)
            try:
                return jwt.decode(token, signing_key, algorithms=[algorithm], audience=settings.PRIVY_APP_ID)
            except JWTError as refresh_exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Privy token 校验失败",
                ) from refresh_exc

    async def _get_signing_key(self, kid: str, force_refresh: bool = False) -> dict[str, Any]:
        jwks = await self._get_jwks(force_refresh=force_refresh)
        for key in jwks.get("keys", []):
            if key.get("kid") == kid:
                return key

        if force_refresh:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未找到匹配的 Privy 公钥")

        refreshed_jwks = await self._get_jwks(force_refresh=True)
        for key in refreshed_jwks.get("keys", []):
            if key.get("kid") == kid:
                return key

        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未找到匹配的 Privy 公钥")

    async def _get_jwks(self, force_refresh: bool = False) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        if not force_refresh and self._jwks and self._expires_at and now < self._expires_at:
            return self._jwks

        async with self._lock:
            now = datetime.now(timezone.utc)
            if not force_refresh and self._jwks and self._expires_at and now < self._expires_at:
                return self._jwks

            self._jwks = await self._fetch_jwks()
            self._expires_at = now + self.CACHE_TTL
            return self._jwks

    async def _fetch_jwks(self) -> dict[str, Any]:
        """从 Privy 拉取最新公钥。"""
        last_error: Optional[Exception] = None
        async with httpx.AsyncClient(timeout=10.0, trust_env=True) as client:
            for attempt in range(3):
                try:
                    response = await client.get(settings.PRIVY_JWKS_URL)
                    response.raise_for_status()
                    data = response.json()
                    if not isinstance(data, dict) or not isinstance(data.get("keys"), list) or not data["keys"]:
                        logger.error("Privy JWKS 响应无效: %s", data)
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Privy 鉴权配置无效",
                        )
                    return data
                except HTTPException:
                    raise
                except httpx.HTTPError as exc:
                    last_error = exc
                    logger.warning("拉取 Privy JWKS 失败，准备重试: attempt=%s error=%s", attempt + 1, exc)
                    if attempt < 2:
                        await asyncio.sleep(0.5 * (2 ** attempt))

        logger.error("拉取 Privy JWKS 失败，已重试 3 次: %s", last_error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Privy 鉴权服务暂时不可用",
        ) from (last_error or None)


class PrivyAuthService:
    """Privy 用户映射服务。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def sync_user(
        self,
        privy_did: str,
        email: str,
        token_claims: dict[str, Any],
        frontend_user: Optional[dict[str, Any]] = None,
    ) -> tuple[HLUser, bool]:
        """建立或更新 privy_did 与 HLUser 的映射。"""
        now = datetime.now(timezone.utc)
        payload = self._build_user_payload(token_claims=token_claims, frontend_user=frontend_user)

        user = await self._get_user_by_privy_did(privy_did)
        if user:
            await self._update_user_login_info(user=user, email=email, payload=payload, now=now)
            return user, False

        existing_email_user = await self._get_user_by_email(email)
        if existing_email_user:
            if existing_email_user.privy_did and existing_email_user.privy_did != privy_did:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该邮箱已绑定其他 Privy 账户")

            existing_email_user.privy_did = privy_did
            existing_email_user.auth_provider = "privy"
            existing_email_user.last_login_at = now
            existing_email_user.last_privy_login_at = now
            existing_email_user.privy_user_payload = payload
            await self.db.commit()
            await self.db.refresh(existing_email_user)
            return existing_email_user, False

        username = await self._generate_unique_username(email=email, privy_did=privy_did)
        user = self._build_new_privy_user(
            username=username,
            email=email,
            privy_did=privy_did,
            now=now,
            payload=payload,
        )
        self.db.add(user)
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            if not self._is_legacy_hashed_password_constraint_error(exc):
                raise

            # Compatibility fallback for deployments where the NOT NULL
            # constraint still exists before migration 008 is applied.
            logger.warning("旧 schema 仍要求 hashed_password，使用兼容占位值创建 Privy 用户")
            user = self._build_new_privy_user(
                username=username,
                email=email,
                privy_did=privy_did,
                now=now,
                payload=payload,
                hashed_password="__privy_legacy_placeholder__",
            )
            self.db.add(user)
            await self.db.commit()

        await self.db.refresh(user)
        return user, True

    async def get_user_by_privy_did(self, privy_did: str) -> Optional[HLUser]:
        """按 privy_did 查询已绑定的 HLUser。"""
        return await self._get_user_by_privy_did(privy_did)

    @staticmethod
    def extract_email(token_claims: dict[str, Any], frontend_user: Optional[dict[str, Any]] = None) -> Optional[str]:
        """从 claims 或前端 user 对象中提取邮箱。"""
        claim_email = token_claims.get("email")
        if isinstance(claim_email, str) and claim_email:
            return claim_email

        if isinstance(claim_email, dict):
            address = claim_email.get("address")
            if isinstance(address, str) and address:
                return address

        if isinstance(frontend_user, dict):
            frontend_email = frontend_user.get("email")
            if isinstance(frontend_email, str) and frontend_email:
                return frontend_email

            if isinstance(frontend_email, dict):
                address = frontend_email.get("address")
                if isinstance(address, str) and address:
                    return address

        return None

    @staticmethod
    def _build_user_payload(token_claims: dict[str, Any], frontend_user: Optional[dict[str, Any]]) -> dict[str, Any]:
        email = PrivyAuthService.extract_email(token_claims, frontend_user)
        safe_claims = {
            "sub": token_claims.get("sub"),
            "email": email,
            "iat": token_claims.get("iat"),
            "exp": token_claims.get("exp"),
            "iss": token_claims.get("iss"),
            "aud": token_claims.get("aud"),
        }
        safe_frontend_user: dict[str, Any] = {}
        if isinstance(frontend_user, dict):
            for key in ("id", "created_at"):
                value = frontend_user.get(key)
                if value is not None:
                    safe_frontend_user[key] = value
            if email:
                safe_frontend_user["email"] = email

        return {
            "token_claims": safe_claims,
            "frontend_user": safe_frontend_user,
        }

    async def _update_user_login_info(
        self,
        user: HLUser,
        email: str,
        payload: dict[str, Any],
        now: datetime,
    ) -> None:
        """回写 Privy 登录信息。"""
        if user.email != email:
            conflict_user = await self._get_user_by_email(email)
            if conflict_user and conflict_user.id != user.id:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该邮箱已被其他用户使用")
            user.email = email

        user.auth_provider = "privy"
        user.last_login_at = now
        user.last_privy_login_at = now
        user.privy_user_payload = payload
        await self.db.commit()
        await self.db.refresh(user)

    @staticmethod
    def _build_new_privy_user(
        username: str,
        email: str,
        privy_did: str,
        now: datetime,
        payload: dict[str, Any],
        hashed_password: Optional[str] = None,
    ) -> HLUser:
        return HLUser(
            username=username,
            email=email,
            hashed_password=hashed_password,
            is_active=True,
            auth_provider="privy",
            privy_did=privy_did,
            last_login_at=now,
            last_privy_login_at=now,
            privy_user_payload=payload,
        )

    @staticmethod
    def _is_legacy_hashed_password_constraint_error(exc: IntegrityError) -> bool:
        message = str(exc).lower()
        return "hashed_password" in message and (
            "not null" in message or "null value" in message or "cannot be null" in message
        )

    async def _generate_unique_username(self, email: str, privy_did: str) -> str:
        """根据邮箱生成唯一用户名。"""
        email_prefix = email.split("@", 1)[0]
        normalized_prefix = re.sub(r"[^a-zA-Z0-9_]+", "_", email_prefix).strip("_").lower() or "hluser"
        base = normalized_prefix[:20]
        suffix_seed = re.sub(r"[^a-zA-Z0-9]+", "", privy_did)[-6:].lower() or uuid4().hex[:6]
        candidate = f"{base}_{suffix_seed}"[:50]

        index = 1
        while index <= 10 and await self._get_user_by_username(candidate):
            retry_suffix = f"{suffix_seed}{index}"
            candidate = f"{base[: max(1, 49 - len(retry_suffix))]}_{retry_suffix}"[:50]
            index += 1

        if await self._get_user_by_username(candidate):
            fallback_suffix = uuid4().hex[:8]
            candidate = f"{base[: max(1, 49 - len(fallback_suffix))]}_{fallback_suffix}"[:50]

        return candidate

    async def _get_user_by_privy_did(self, privy_did: str) -> Optional[HLUser]:
        result = await self.db.execute(select(HLUser).where(HLUser.privy_did == privy_did).limit(1))
        return result.scalar_one_or_none()

    async def _get_user_by_email(self, email: str) -> Optional[HLUser]:
        result = await self.db.execute(select(HLUser).where(HLUser.email == email).limit(1))
        return result.scalar_one_or_none()

    async def _get_user_by_username(self, username: str) -> Optional[HLUser]:
        result = await self.db.execute(select(HLUser).where(HLUser.username == username).limit(1))
        return result.scalar_one_or_none()


privy_jwks_service = PrivyJwksService()


def extract_privy_token(credentials: Optional[HTTPAuthorizationCredentials]) -> str:
    """从 Authorization 头中提取 Privy token。"""
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少 Privy Authorization",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raw_value = credentials.credentials.strip()
    if not raw_value.startswith("Privy "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization 头格式必须为 Bearer Privy {token}",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = raw_value.replace("Privy ", "", 1).strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Privy token 不能为空",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


async def get_current_privy_claims(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(privy_http_bearer),
) -> dict[str, Any]:
    """获取当前 Privy JWT claims。"""
    token = extract_privy_token(credentials)
    payload = await privy_jwks_service.verify_token(token)
    if not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Privy token 缺少 sub")
    return payload


async def get_current_privy_hl_user(
    payload: dict[str, Any] = Depends(get_current_privy_claims),
    db: AsyncSession = Depends(get_async_db),
) -> HLUser:
    """根据 privy_did 获取当前 HLUser。"""
    privy_did = payload["sub"]
    user = await PrivyAuthService(db).get_user_by_privy_did(privy_did)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未找到已绑定的 Privy 用户")
    return user


async def get_current_privy_hl_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(privy_http_bearer),
    db: AsyncSession = Depends(get_async_db),
) -> Optional[HLUser]:
    """可选获取当前 Privy 对应的 HLUser。"""
    if not credentials:
        return None

    token = extract_privy_token(credentials)
    payload = await privy_jwks_service.verify_token(token)
    privy_did = payload.get("sub")
    if not privy_did:
        return None

    return await PrivyAuthService(db).get_user_by_privy_did(privy_did)
