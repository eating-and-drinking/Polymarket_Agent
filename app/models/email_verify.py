"""
安全确认验证码数据模型。
"""
from sqlalchemy import Column, Integer, String, DateTime, Enum as SQLEnum
from sqlalchemy.sql import func
from app.core.database import Base
import enum


class VerifyCodeType(str, enum.Enum):
    """验证码类型"""
    BIND_API_KEY = "BIND_API_KEY"  # 绑定API密钥验证码
    BIND_WALLET = "BIND_WALLET"  # 绑定钱包验证码


class EmailVerificationCode(Base):
    """邮箱验证码表"""
    __tablename__ = "email_verification_codes"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(100), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    code_type = Column(SQLEnum(VerifyCodeType), nullable=False)

    # 过期时间
    expires_at = Column(DateTime(timezone=True), nullable=False)

    # 使用状态
    used_at = Column(DateTime(timezone=True))  # 使用时间
    is_used = Column(String(10), default="false")  # 是否已使用

    ip_address = Column(String(50))  # 请求IP
    created_at = Column(DateTime(timezone=True), server_default=func.now())
