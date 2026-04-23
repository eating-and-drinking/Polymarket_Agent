"""
邮件服务模块

提供邮件发送功能，支持 SMTP 和开发测试模式
"""
from app.services.email.base import EmailSender
from app.services.email.smtp import SMTPEmailSender
from app.services.email.dummy import DummyEmailSender
from app.core.config import settings


def get_email_sender() -> EmailSender:
    """
    获取邮件发送器实例

    根据配置选择 SMTP 或 Dummy 模式
    """
    if settings.EMAIL_ENABLED:
        return SMTPEmailSender()
    return DummyEmailSender()


__all__ = [
    "EmailSender",
    "SMTPEmailSender",
    "DummyEmailSender",
    "get_email_sender",
]
