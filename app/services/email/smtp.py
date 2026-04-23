"""
SMTP Email Sender Implementation

使用 aiosmtplib 实现异步 SMTP 发送
"""
import aiosmtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional

from app.services.email.base import EmailSender
from app.core.config import settings
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class SMTPEmailSender(EmailSender):
    """SMTP Email Sender"""

    def __init__(self):
        self.smtp_host = settings.EMAIL_SMTP_HOST
        self.smtp_port = settings.EMAIL_SMTP_PORT
        self.smtp_user = settings.EMAIL_SMTP_USER
        self.smtp_password = settings.EMAIL_SMTP_PASSWORD
        self.from_email = settings.EMAIL_FROM_EMAIL
        self.from_name = settings.EMAIL_FROM_NAME
        self.use_tls = settings.EMAIL_USE_TLS

    async def send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        html: Optional[str] = None,
    ) -> bool:
        """Send email (异步)"""
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = f"{self.from_name} <{self.from_email}>"
            msg["To"] = to_email

            # Add plain text content
            text_part = MIMEText(body, "plain", "utf-8")
            msg.attach(text_part)

            # Add HTML content (if provided)
            if html:
                html_part = MIMEText(html, "html", "utf-8")
                msg.attach(html_part)

            # Connect to SMTP server and send (异步)
            await aiosmtplib.send(
                msg,
                hostname=self.smtp_host,
                port=self.smtp_port,
                username=self.smtp_user,
                password=self.smtp_password,
                start_tls=self.use_tls,
                timeout=30,
            )

            logger.info(f"Email sent successfully: {to_email}, subject: {subject}")
            return True

        except Exception as e:
            logger.exception(f"Failed to send email: {to_email}, error: {e}")
            return False

    async def send_verification_code(
        self,
        to_email: str,
        code: str,
        code_type: str,
    ) -> bool:
        """Send verification code email"""
        if code_type == "bind_api_key":
            subject = "[Trading Platform] Bind API Key Verification Code"
            body = f"""Hello!

You are binding a new Binance API key. Your verification code is: {code}

This code will expire in 15 minutes. Please complete the API key binding soon.

If you did not request this, please ignore this email.

---
Trading Platform Team
"""
            html = f"""
<html>
<body>
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <h2 style="color: #333;">Hello!</h2>
        <p>You are binding a new Binance API key. Your verification code is:</p>
        <div style="background: #f5f5f5; padding: 20px; text-align: center; font-size: 24px; font-weight: bold; letter-spacing: 5px; margin: 20px 0;">
            {code}
        </div>
        <p style="color: #666;">This code will expire in 15 minutes. Please complete the API key binding soon.</p>
        <p style="color: #999; font-size: 12px;">If you did not request this, please ignore this email.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
        <p style="color: #999; font-size: 12px;">--- Trading Platform Team</p>
    </div>
</body>
</html>
"""
        elif code_type == "bind_wallet":
            subject = "[Trading Platform] Bind Wallet Verification Code"
            body = f"""Hello!

You are binding or updating your wallet address. Your verification code is: {code}

This code will expire in 15 minutes. Please complete the wallet binding soon.

If you did not request this, please ignore this email.

---
Trading Platform Team
"""
            html = f"""
<html>
<body>
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <h2 style="color: #333;">Hello!</h2>
        <p>You are binding or updating your wallet address. Your verification code is:</p>
        <div style="background: #f5f5f5; padding: 20px; text-align: center; font-size: 24px; font-weight: bold; letter-spacing: 5px; margin: 20px 0;">
            {code}
        </div>
        <p style="color: #666;">This code will expire in 15 minutes. Please complete the wallet binding soon.</p>
        <p style="color: #999; font-size: 12px;">If you did not request this, please ignore this email.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
        <p style="color: #999; font-size: 12px;">--- Trading Platform Team</p>
    </div>
</body>
</html>
"""
        else:
            logger.error("Unsupported verification code type: %s", code_type)
            return False
        return await self.send_email(to_email, subject, body, html)
