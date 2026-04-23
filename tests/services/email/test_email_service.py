"""
邮件服务测试。
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from app.core.config import settings
from app.models.email_verify import VerifyCodeType
from app.services.email import get_email_sender
from app.services.email.dummy import DummyEmailSender
from app.services.email.smtp import SMTPEmailSender
from app.services.hyperliquid.auth.email_verify_service import EmailVerifyService


class TestEmailConfig:
    """邮件配置测试"""

    def test_email_enabled(self):
        assert settings.EMAIL_ENABLED is True

    def test_smtp_host(self):
        assert settings.EMAIL_SMTP_HOST == "live.smtp.mailtrap.io"

    def test_smtp_port(self):
        assert settings.EMAIL_SMTP_PORT == 587

    def test_from_email(self):
        assert settings.EMAIL_FROM_EMAIL == "info@folus.com"


class TestEmailSenderSelection:
    def test_get_email_sender_returns_smtp_when_enabled(self):
        sender = get_email_sender()
        assert isinstance(sender, SMTPEmailSender)


class TestSMTPEmailSender:
    def test_smtp_sender_initialization(self):
        sender = SMTPEmailSender()
        assert sender.smtp_host == settings.EMAIL_SMTP_HOST
        assert sender.smtp_port == settings.EMAIL_SMTP_PORT
        assert sender.from_email == settings.EMAIL_FROM_EMAIL

    @pytest.mark.asyncio
    @patch("aiosmtplib.send", new_callable=AsyncMock)
    async def test_send_email_success(self, mock_send):
        mock_send.return_value = None
        sender = SMTPEmailSender()
        result = await sender.send_email("test@example.com", "Test", "Test body")
        assert result is True
        mock_send.assert_called_once()

    @pytest.mark.asyncio
    async def test_send_verification_code_rejects_unsupported_type(self):
        sender = SMTPEmailSender()
        result = await sender.send_verification_code("test@example.com", "123456", "register")
        assert result is False


class TestDummyEmailSender:
    def test_dummy_sender_initialization(self):
        sender = DummyEmailSender()
        assert sender is not None

    @pytest.mark.asyncio
    async def test_send_bind_api_key_code(self):
        sender = DummyEmailSender()
        result = await sender.send_verification_code("test@example.com", "123456", "bind_api_key")
        assert result is True

    @pytest.mark.asyncio
    async def test_send_bind_wallet_code(self):
        sender = DummyEmailSender()
        result = await sender.send_verification_code("test@example.com", "123456", "bind_wallet")
        assert result is True

    @pytest.mark.asyncio
    async def test_send_verification_code_rejects_unsupported_type(self):
        sender = DummyEmailSender()
        result = await sender.send_verification_code("test@example.com", "123456", "reset")
        assert result is False


class TestEmailVerifyService:
    def test_service_initialization(self):
        mock_db = Mock()
        service = EmailVerifyService(mock_db)
        assert service.db == mock_db
        assert service.CODE_LENGTH == 6

    def test_generate_code(self):
        mock_db = Mock()
        service = EmailVerifyService(mock_db)
        code = service.generate_code()
        assert len(code) == 6
        assert code.isdigit()

    @pytest.mark.asyncio
    async def test_verify_code_valid(self):
        mock_verification = MagicMock()
        mock_verification.email = "test@example.com"
        mock_verification.code = "123456"
        mock_verification.code_type = VerifyCodeType.BIND_API_KEY
        mock_verification.is_used = "false"
        mock_verification.expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

        mock_result = MagicMock()
        mock_result.first.return_value = (mock_verification,)

        async def mock_execute(*args, **kwargs):
            return mock_result

        mock_db = MagicMock()
        mock_db.execute = mock_execute
        mock_db.commit = AsyncMock()

        service = EmailVerifyService(mock_db)
        valid, error = await service.verify_code("test@example.com", "123456", VerifyCodeType.BIND_API_KEY)
        assert valid is True
        assert error == ""

    @pytest.mark.asyncio
    async def test_verify_code_wrong(self):
        mock_result = MagicMock()
        mock_result.first.return_value = None

        async def mock_execute(*args, **kwargs):
            return mock_result

        mock_db = MagicMock()
        mock_db.execute = mock_execute

        service = EmailVerifyService(mock_db)
        valid, error = await service.verify_code("test@example.com", "wrong", VerifyCodeType.BIND_WALLET)
        assert valid is False
        assert error == "验证码错误"

    @pytest.mark.asyncio
    async def test_verify_code_expired(self):
        mock_verification = MagicMock()
        mock_verification.email = "test@example.com"
        mock_verification.code = "123456"
        mock_verification.code_type = VerifyCodeType.BIND_WALLET
        mock_verification.is_used = "false"
        mock_verification.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)

        mock_result = MagicMock()
        mock_result.first.return_value = (mock_verification,)

        async def mock_execute(*args, **kwargs):
            return mock_result

        mock_db = MagicMock()
        mock_db.execute = mock_execute

        service = EmailVerifyService(mock_db)
        valid, error = await service.verify_code("test@example.com", "123456", VerifyCodeType.BIND_WALLET)
        assert valid is False
        assert error == "验证码已过期"

    @pytest.mark.asyncio
    async def test_send_code_rejects_unsupported_type(self):
        mock_db = MagicMock()
        service = EmailVerifyService(mock_db)
        success, error = await service.send_code("test@example.com", object())  # type: ignore[arg-type]
        assert success is False
        assert error == "不支持的验证码类型"


class TestVerifyCodeType:
    def test_bind_api_key_type(self):
        assert VerifyCodeType.BIND_API_KEY.value == "BIND_API_KEY"

    def test_bind_wallet_type(self):
        assert VerifyCodeType.BIND_WALLET.value == "BIND_WALLET"
