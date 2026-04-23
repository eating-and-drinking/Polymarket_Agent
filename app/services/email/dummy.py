"""
Development/Testing Email Sender

Outputs email content to logs for development and testing environments
"""

from typing import Optional

from app.services.email.base import EmailSender
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class DummyEmailSender(EmailSender):
    """Dummy email sender - outputs to logs only"""

    async def send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        html: Optional[str] = None,
    ) -> bool:
        """Send email (log output only)"""
        logger.info("=" * 50)
        logger.info("[Dummy Email] Sending email")
        logger.info(f"To: {to_email}")
        logger.info(f"Subject: {subject}")
        logger.info(f"Body: {body}")
        if html:
            logger.info(f"HTML: {html[:200]}...")
        logger.info("=" * 50)
        return True

    async def send_verification_code(
        self,
        to_email: str,
        code: str,
        code_type: str,
    ) -> bool:
        """Send verification code (log output only)"""
        if code_type == "bind_api_key":
            code_type_name = "Bind API Key"
        elif code_type == "bind_wallet":
            code_type_name = "Bind Wallet"
        else:
            logger.warning("[Dummy Email] Unsupported verification code type: %s", code_type)
            return False

        logger.info("=" * 50)
        logger.info(f"[Dummy Email] Sending {code_type_name} verification code")
        logger.info(f"To: {to_email}")
        logger.info(f"Code: {code}")
        logger.info(f"Type: {code_type}")
        logger.info("=" * 50)
        return True
