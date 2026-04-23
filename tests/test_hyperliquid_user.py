"""
测试 Hyperliquid 用户社交媒体功能
"""
import pytest
from pydantic import ValidationError
from unittest.mock import MagicMock, AsyncMock, patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.core.database import Base, get_db
from app.main import app
from app.models.hyperliquid_models import HLUser
from app.models.email_verify import VerifyCodeType
from app.models.schemas import SendCodeRequest
from app.api.endpoints.hyperliquid_auth import (
    HLUserResponse,
    SocialLinksUpdate,
    UserProfileUpdate,
    BinanceAPIConfig,
    get_current_hl_user,
)


# 创建内存数据库用于测试
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    """覆盖数据库依赖"""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


# 创建测试表
Base.metadata.create_all(bind=engine)


class TestHLUserModel:
    """测试 HLUser 模型包含 social_links 字段"""

    def test_hl_user_has_social_links_column(self):
        """测试 HLUser 模型定义了 social_links 字段"""
        # 检查 HLUser 类是否有 social_links 属性
        assert hasattr(HLUser, 'social_links'), "HLUser 模型应该有 social_links 属性"

    def test_hl_user_social_links_default(self):
        """测试 social_links 字段的默认值"""
        db = TestingSessionLocal()

        # 创建测试用户
        user = HLUser(
            username="test_user",
            email="test@example.com",
            hashed_password="hashed",
            social_links={"x": "https://x.com/test"}
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        # 验证默认值
        assert user.social_links is not None
        assert user.social_links.get("x") == "https://x.com/test"

        db.close()


class TestHLUserResponse:
    """测试 HLUserResponse Pydantic 模型"""

    def test_hl_user_response_with_social_links(self):
        """测试 HLUserResponse 包含 social_links 字段"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            social_links={"x": "https://x.com/test", "telegram": "https://telegram.me/test"},
            created_at="2024-01-01T00:00:00"
        )

        assert response.social_links is not None
        assert response.social_links["x"] == "https://x.com/test"
        assert response.social_links["telegram"] == "https://telegram.me/test"

    def test_hl_user_response_social_links_optional(self):
        """测试 social_links 字段是可选的"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00"
        )

        assert response.social_links is None


class TestSocialLinksUpdate:
    """测试 SocialLinksUpdate Pydantic 模型"""

    def test_social_links_update_valid(self):
        """测试 SocialLinksUpdate 接受有效的社交链接"""
        update = SocialLinksUpdate(
            social_links={"x": "https://x.com/user", "telegram": "https://telegram.me/user"}
        )

        assert update.social_links is not None
        assert len(update.social_links) == 2

    def test_social_links_update_empty(self):
        """测试 SocialLinksUpdate 接受空对象"""
        update = SocialLinksUpdate(social_links={})

        assert update.social_links is not None
        assert len(update.social_links) == 0

    def test_social_links_update_default(self):
        """测试 SocialLinksUpdate 默认值"""
        update = SocialLinksUpdate()

        assert update.social_links is not None
        assert len(update.social_links) == 0


class TestSocialLinksDataStructure:
    """测试社交媒体数据结构"""

    def test_social_links_x_format(self):
        """测试 X (Twitter) 链接格式"""
        update = SocialLinksUpdate(
            social_links={"x": "https://x.com/username"}
        )
        assert update.social_links["x"].startswith("https://x.com/")

    def test_social_links_telegram_format(self):
        """测试 Telegram 链接格式"""
        update = SocialLinksUpdate(
            social_links={"telegram": "https://telegram.me/username"}
        )
        assert update.social_links["telegram"].startswith("https://telegram.me/")

    def test_social_links_multiple_platforms(self):
        """测试多个平台链接"""
        update = SocialLinksUpdate(
            social_links={
                "x": "https://x.com/user",
                "telegram": "https://telegram.me/user",
                "website": "https://example.com"
            }
        )
        assert len(update.social_links) == 3


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


# ==================== 验证码相关测试 ====================

class TestVerifyCodeType:
    """测试验证码类型枚举"""

    def test_verify_code_type_values(self):
        """测试验证码类型枚举值"""
        assert VerifyCodeType.BIND_API_KEY.value == "BIND_API_KEY"
        assert VerifyCodeType.BIND_WALLET.value == "BIND_WALLET"


class TestSendCodeRequest:
    """测试 SendCodeRequest Pydantic 模型"""

    def test_send_code_request_bind_api_key(self):
        """测试绑定API密钥类型验证码请求"""
        req = SendCodeRequest(type="bind_api_key")
        assert req.type == "bind_api_key"

    def test_send_code_request_bind_wallet(self):
        """测试绑定钱包类型验证码请求"""
        req = SendCodeRequest(type="bind_wallet")
        assert req.type == "bind_wallet"


class TestBinanceAPIConfig:
    """测试 BinanceAPIConfig Pydantic 模型"""

    def test_binance_api_config_valid(self):
        """测试有效的币安API配置"""
        config = BinanceAPIConfig(
            api_key="test_api_key",
            api_secret="test_api_secret",
            code="123456"
        )
        assert config.api_key == "test_api_key"
        assert config.api_secret == "test_api_secret"
        assert config.code == "123456"

    def test_binance_api_config_code_length(self):
        """测试验证码长度验证"""
        with pytest.raises(ValidationError):
            BinanceAPIConfig(
                api_key="test_api_key",
                api_secret="test_api_secret",
                code="123"  # 不足6位
            )

    def test_binance_api_config_code_required(self):
        """测试验证码必填"""
        with pytest.raises(ValidationError):
            BinanceAPIConfig(
                api_key="test_api_key",
                api_secret="test_api_secret"
            )


class TestUserProfileUpdate:
    """测试 UserProfileUpdate Pydantic 模型"""

    def test_user_profile_update_with_nickname(self):
        """测试更新用户昵称"""
        update = UserProfileUpdate(nickname="新昵称")
        assert update.nickname == "新昵称"

    def test_user_profile_update_with_bio(self):
        """测试更新个人简介"""
        update = UserProfileUpdate(bio="这是我的个人简介")
        assert update.bio == "这是我的个人简介"

    def test_user_profile_update_with_avatar(self):
        """测试更新头像"""
        update = UserProfileUpdate(avatar_url="https://example.com/avatar.jpg")
        assert update.avatar_url == "https://example.com/avatar.jpg"

    def test_user_profile_update_with_social_links(self):
        """测试更新社交链接"""
        update = UserProfileUpdate(
            social_links={"x": "https://x.com/user", "telegram": "https://telegram.me/user"}
        )
        assert update.social_links["x"] == "https://x.com/user"

    def test_user_profile_update_all_fields(self):
        """测试更新所有字段"""
        update = UserProfileUpdate(
            nickname="昵称",
            bio="个人简介",
            avatar_url="https://example.com/avatar.jpg",
            social_links={"x": "https://x.com/user"}
        )
        assert update.nickname == "昵称"
        assert update.bio == "个人简介"
        assert update.avatar_url == "https://example.com/avatar.jpg"
        assert update.social_links["x"] == "https://x.com/user"

    def test_user_profile_update_empty(self):
        """测试空更新"""
        update = UserProfileUpdate()
        assert update.nickname is None
        assert update.bio is None
        assert update.avatar_url is None
        assert update.social_links == {}


class TestHLUserResponseWithNickname:
    """测试 HLUserResponse 包含 nickname 和 bio 字段"""

    def test_hl_user_response_with_nickname(self):
        """测试 HLUserResponse 包含 nickname"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            nickname="用户昵称",
            bio="个人简介",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00"
        )
        assert response.nickname == "用户昵称"
        assert response.bio == "个人简介"

    def test_hl_user_response_nickname_optional(self):
        """测试 nickname 是可选的"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00"
        )
        assert response.nickname is None
        assert response.bio is None

    def test_hl_user_model_has_nickname_column(self):
        """测试 HLUser 模型有 nickname 字段"""
        assert hasattr(HLUser, 'nickname'), "HLUser 模型应该有 nickname 属性"

    def test_hl_user_model_has_bio_column(self):
        """测试 HLUser 模型有 bio 字段"""
        assert hasattr(HLUser, 'bio'), "HLUser 模型应该有 bio 属性"


class TestUserPreferences:
    """测试用户偏好设置"""

    def test_hl_user_response_with_preferences(self):
        """测试 HLUserResponse 包含 preferences"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00",
            preferences={"language": "zh", "currency": "USDT", "theme": "light"}
        )
        assert response.preferences["language"] == "zh"
        assert response.preferences["currency"] == "USDT"
        assert response.preferences["theme"] == "light"

    def test_hl_user_response_preferences_optional(self):
        """测试 preferences 是可选的"""
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00"
        )
        assert response.preferences is None

    def test_user_profile_update_with_preferences(self):
        """测试更新偏好设置"""
        update = UserProfileUpdate(
            preferences={"language": "en", "currency": "BTC", "theme": "dark"}
        )
        assert update.preferences["language"] == "en"
        assert update.preferences["currency"] == "BTC"
        assert update.preferences["theme"] == "dark"

    def test_hl_user_model_has_preferences_column(self):
        """测试 HLUser 模型有 preferences 字段"""
        assert hasattr(HLUser, 'preferences'), "HLUser 模型应该有 preferences 属性"

    def test_preferences_allowed_values(self):
        """测试偏好设置允许的值"""
        # 测试有效的 language 值
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00",
            preferences={"language": "en"}
        )
        assert response.preferences["language"] == "en"

        # 测试有效的 currency 值
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00",
            preferences={"currency": "BTC"}
        )
        assert response.preferences["currency"] == "BTC"

        # 测试有效的 theme 值
        response = HLUserResponse(
            id=1,
            username="testuser",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2024-01-01T00:00:00",
            preferences={"theme": "dark"}
        )
        assert response.preferences["theme"] == "dark"

    def test_preferences_partial_update(self):
        """测试部分更新偏好设置"""
        # 创建一个包含所有设置的 preferences
        full_preferences = {"language": "zh", "currency": "USDT", "theme": "light"}

        # 模拟部分更新：只更新 language
        updated = dict(full_preferences)
        updated["language"] = "en"

        assert updated == {"language": "en", "currency": "USDT", "theme": "light"}
