"""
邮箱安全确认验证码服务。

当前仅支持敏感操作确认：
- 绑定 Binance API Key
- 绑定 TRC20 钱包
"""

import asyncio
import random
from datetime import datetime, timedelta, timezone
from typing import Tuple

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis_client import redis_client
from app.models.email_verify import EmailVerificationCode, VerifyCodeType
from app.services.email import get_email_sender
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


async def _send_email_background(coro, email: str, code_type: str):
    """后台发送邮件，避免请求链路阻塞。"""
    try:
        await coro
        logger.info("后台邮件发送成功: %s, type: %s", email, code_type)
    except Exception as exc:
        logger.exception("后台邮件发送失败: %s, type: %s, error: %s", email, code_type, exc)


class EmailVerifyService:
    """邮箱安全确认验证码服务。"""

    CODE_LENGTH = 6
    SECURITY_CODE_EXPIRE_MINUTES = 15
    SECURITY_CODE_COOLDOWN_SECONDS = 300

    def __init__(self, db: AsyncSession):
        self.db = db
        self.email_sender = get_email_sender()

    def generate_code(self) -> str:
        """生成 6 位数字验证码。"""
        if not settings.EMAIL_ENABLED:
            return "111111"
        return "".join(str(random.randint(0, 9)) for _ in range(self.CODE_LENGTH))

    async def check_rate_limit(self, email: str, code_type: VerifyCodeType) -> Tuple[bool, str]:
        """检查发送频率限制。"""
        redis_conn = redis_client.redis_client
        if not redis_conn:
            logger.warning("Redis未初始化，跳过频率限制检查")
            return True, ""

        key = f"email_code:{code_type.value.lower()}:{email}"
        try:
            exists = await redis_conn.exists(key)
            if exists:
                ttl = await redis_conn.ttl(key)
                if ttl > 0:
                    remaining_minutes = (ttl + 59) // 60
                    return False, f"发送过于频繁，请 {remaining_minutes} 分钟后再试"
        except Exception as exc:
            logger.exception("检查频率限制失败: %s", exc)

        return True, ""

    async def set_rate_limit(self, email: str, code_type: VerifyCodeType) -> None:
        """写入发送频率限制。"""
        redis_conn = redis_client.redis_client
        if not redis_conn:
            return

        key = f"email_code:{code_type.value.lower()}:{email}"
        try:
            await redis_conn.set(key, "1", ex=self.SECURITY_CODE_COOLDOWN_SECONDS)
        except Exception as exc:
            logger.exception("设置频率限制失败: %s", exc)

    async def send_bind_api_key_code(self, email: str, ip_address: str = "") -> Tuple[bool, str]:
        """发送绑定 API Key 的安全确认验证码。"""
        return await self._send_security_code(
            email=email,
            code_type=VerifyCodeType.BIND_API_KEY,
            template_type="bind_api_key",
            ip_address=ip_address,
        )

    async def send_bind_wallet_code(self, email: str, ip_address: str = "") -> Tuple[bool, str]:
        """发送绑定钱包的安全确认验证码。"""
        return await self._send_security_code(
            email=email,
            code_type=VerifyCodeType.BIND_WALLET,
            template_type="bind_wallet",
            ip_address=ip_address,
        )

    async def _send_security_code(
        self,
        email: str,
        code_type: VerifyCodeType,
        template_type: str,
        ip_address: str = "",
    ) -> Tuple[bool, str]:
        if not settings.EMAIL_ENABLED:
            logger.info("邮箱服务已关闭，跳过发送验证码到: %s", email)
            return True, "验证码已发送到您的邮箱"

        allowed, error_msg = await self.check_rate_limit(email, code_type)
        if not allowed:
            return False, error_msg

        code = self.generate_code()
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=self.SECURITY_CODE_EXPIRE_MINUTES)

        verification = EmailVerificationCode(
            email=email,
            code=code,
            code_type=code_type,
            expires_at=expires_at,
            ip_address=ip_address,
        )
        self.db.add(verification)
        await self.db.commit()

        asyncio.create_task(
            _send_email_background(
                self.email_sender.send_verification_code(email, code, template_type),
                email,
                template_type,
            )
        )

        await self.set_rate_limit(email, code_type)
        logger.info("安全确认验证码已发送到: %s, type: %s", email, code_type.value)
        return True, "验证码已发送到您的邮箱"

    async def verify_code(self, email: str, code: str, code_type: VerifyCodeType) -> Tuple[bool, str]:
        """验证安全确认验证码。"""
        if not settings.EMAIL_ENABLED:
            if code == "111111":
                return True, ""
            return False, "邮箱服务已关闭"

        stmt = (
            select(EmailVerificationCode)
            .where(
                and_(
                    EmailVerificationCode.email == email,
                    EmailVerificationCode.code == code,
                    EmailVerificationCode.code_type == code_type.value,
                    EmailVerificationCode.is_used == "false",
                )
            )
            .order_by(EmailVerificationCode.created_at.desc())
        )
        result = await self.db.execute(stmt)
        verification = result.first()

        if not verification:
            return False, "验证码错误"

        verification = verification[0]
        if verification.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
            return False, "验证码已过期"

        verification.is_used = "true"
        verification.used_at = datetime.now(timezone.utc)
        await self.db.commit()
        return True, ""

    async def send_code(self, email: str, code_type: VerifyCodeType, ip_address: str = "") -> Tuple[bool, str]:
        """统一发送安全确认验证码接口。"""
        if code_type == VerifyCodeType.BIND_API_KEY:
            return await self.send_bind_api_key_code(email, ip_address)
        if code_type == VerifyCodeType.BIND_WALLET:
            return await self.send_bind_wallet_code(email, ip_address)
        return False, "不支持的验证码类型"


def get_email_verify_service(db: AsyncSession) -> EmailVerifyService:
    """获取邮箱验证码服务实例。"""
    return EmailVerifyService(db)
