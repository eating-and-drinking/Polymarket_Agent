"""
邮件发送器抽象基类

定义邮件发送接口
"""
from abc import ABC, abstractmethod
from typing import Optional


class EmailSender(ABC):
    """邮件发送器抽象基类"""

    @abstractmethod
    async def send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        html: Optional[str] = None,
    ) -> bool:
        """
        发送邮件

        Args:
            to_email: 收件人邮箱
            subject: 邮件主题
            body: 邮件正文（纯文本）
            html: 邮件正文（HTML格式，可选）

        Returns:
            bool: 发送是否成功
        """
        pass

    @abstractmethod
    async def send_verification_code(
        self,
        to_email: str,
        code: str,
        code_type: str,
    ) -> bool:
        """
        发送验证码邮件

        Args:
            to_email: 收件人邮箱
            code: 验证码
            code_type: 验证码类型 (bind_api_key/bind_wallet)

        Returns:
            bool: 发送是否成功
        """
        pass
