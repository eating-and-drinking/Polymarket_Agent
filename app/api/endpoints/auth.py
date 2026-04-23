"""
认证相关API
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request, Form
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from jose import JWTError, jwt
from passlib.context import CryptContext
from app.core.database import get_db, get_async_db
from app.core.config import settings
from app.core.redis_client import redis_client
from app.models.models import User
from app.models.schemas import Token, LoginRequest, User as UserSchema, UserCreate
from app.utils.logger import setup_logger
from app.utils.rate_limiter import limiter

logger = setup_logger(__name__)

router = APIRouter()

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt

def authenticate_user(db: Session, email: str, password: str):
    user = db.query(User).filter(User.email == email).first()
    if not user:
        return False
    if not verify_password(password, user.hashed_password):
        return False
    return user


async def _ensure_session_active(user_id: int, jti: str) -> bool:
    redis_conn = redis_client.redis_client
    if not redis_conn:
        logger.error("Redis 未初始化，无法验证会话状态")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="会话服务暂不可用，请稍后重试"
        )

    session_key = f"user:session:{user_id}:{jti}"
    session_set_key = f"user:sessions:{user_id}"
    try:
        exists = await redis_conn.exists(session_key)
        if not exists:
            await redis_conn.zrem(session_set_key, jti)
        return bool(exists)
    except Exception as exc:
        logger.exception("校验Redis会话失败: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="会话服务暂不可用，请稍后重试"
        )


async def _store_session(user_id: int, jti: str, ttl_seconds: int, max_sessions: int):
    redis_conn = redis_client.redis_client
    if not redis_conn:
        logger.error("Redis 未初始化，无法写入会话状态")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="会话服务暂不可用，请稍后重试"
        )

    session_set_key = f"user:sessions:{user_id}"
    session_key = f"user:session:{user_id}:{jti}"
    now_ts = datetime.now(timezone.utc).timestamp()

    try:
        pipeline = redis_conn.pipeline()
        pipeline.set(session_key, "1", ex=ttl_seconds)
        pipeline.zadd(session_set_key, {jti: now_ts})
        pipeline.expire(session_set_key, ttl_seconds)
        await pipeline.execute()

        if max_sessions and max_sessions > 0:
            current_count = await redis_conn.zcard(session_set_key)
            if current_count > max_sessions:
                excess = current_count - max_sessions
                old_jtis = await redis_conn.zrange(session_set_key, 0, excess - 1)
                if old_jtis:
                    await redis_conn.zrem(session_set_key, *old_jtis)
                    old_keys = [f"user:session:{user_id}:{old}" for old in old_jtis]
                    await redis_conn.delete(*old_keys)
    except Exception as exc:
        logger.exception("写入Redis会话状态失败: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="会话服务暂不可用，请稍后重试"
        )


async def _revoke_session(user_id: int, jti: str):
    redis_conn = redis_client.redis_client
    if not redis_conn:
        logger.error("Redis 未初始化，无法撤销会话")
        return

    session_set_key = f"user:sessions:{user_id}"
    session_key = f"user:session:{user_id}:{jti}"
    try:
        await redis_conn.zrem(session_set_key, jti)
        await redis_conn.delete(session_key)
    except Exception as exc:
        logger.exception("撤销Redis会话失败: %s", exc)

async def get_current_user(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_async_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
        if email is None:
            raise credentials_exception
        if jti is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is None:
        raise credentials_exception

    if not await _ensure_session_active(user.id, jti):
        raise credentials_exception

    return user

async def get_current_active_user(current_user: User = Depends(get_current_user)):
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="用户已被禁用")
    
    return current_user

async def get_current_admin_user(current_user: User = Depends(get_current_active_user)):
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足"
        )
    return current_user

@router.post("/login")
@limiter.limit("5/minute")
async def login(
    request: Request, 
    form_data: OAuth2PasswordRequestForm = Depends(), 
    db: Session = Depends(get_db)
):
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="邮箱或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已禁用 请联系管理员"
        )
    
    now = datetime.now(timezone.utc)
    user.last_login = now

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    jti = uuid4().hex
    ttl_seconds = int(access_token_expires.total_seconds())

    await _store_session(
        user_id=user.id,
        jti=jti,
        ttl_seconds=ttl_seconds,
        max_sessions=settings.MAX_ACTIVE_SESSIONS_PER_USER
    )

    db.commit()

    access_token = create_access_token(
        data={"sub": user.email, "jti": jti}, expires_delta=access_token_expires
    )
    
    logger.info(f"用户登录成功: {user.username}")
    
    return {
        "access_token": access_token, 
        "token_type": "bearer"
    }


@router.get("/me", response_model=UserSchema)
async def get_current_user_info(current_user: User = Depends(get_current_active_user)):
    return current_user

@router.post("/logout")
async def logout(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        jti: str = payload.get("jti")
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    if not email or not jti:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌")

    await _revoke_session(user.id, jti)

    logger.info(f"用户登出: {user.username}")
    return {"message": "登出成功"}
