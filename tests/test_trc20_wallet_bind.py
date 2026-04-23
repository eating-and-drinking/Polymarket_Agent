"""
TRC20 钱包绑定功能测试

测试绑定钱包 API 的逻辑
"""
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, AsyncMock, patch
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.core.database import Base
from app.models.hyperliquid_models import HLUser
from app.models.email_verify import VerifyCodeType


# 测试数据库配置
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="function")
def db_session():
    """创建测试数据库会话"""
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    yield db
    db.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def test_user(db_session):
    """创建测试用户"""
    user = HLUser(
        username="testuser",
        email="test@example.com",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=4$test$test",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def mock_current_user(test_user):
    """模拟当前用户"""
    mock_user = MagicMock()
    mock_user.id = test_user.id
    mock_user.username = test_user.username
    mock_user.email = test_user.email
    mock_user.trc20_wallet = None
    mock_user.wallet_bound_at = None
    return mock_user


class TestWalletBindValidation:
    """测试钱包绑定验证逻辑"""

    def test_valid_trc20_address_format(self):
        """测试有效的 TRC20 地址格式"""
        # 有效的 TRC20 地址：T 开头，34 位
        valid_addresses = [
            "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj",
            "TMuA6YqfCeX8EhBFYEgFsz7GNDHDBYJBJD",
            "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        ]

        for addr in valid_addresses:
            assert addr.startswith("T"), f"{addr} should start with T"
            assert len(addr) == 34, f"{addr} should be 34 characters"

    def test_invalid_trc20_address_format(self):
        """测试无效的 TRC20 地址格式"""
        invalid_addresses = [
            "0x123456789012345678901234567890123456789",  # 以太坊格式
            "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8",  # 太短
            "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj12345",  # 太长
            "abcd123456789012345678901234567890123",  # 没有 T 开头
        ]

        for addr in invalid_addresses:
            assert not (addr.startswith("T") and len(addr) == 34), f"{addr} should be invalid"


class TestVerifyCodeType:
    """测试验证码类型"""

    def test_bind_wallet_type_exists(self):
        """测试 BIND_WALLET 类型存在"""
        assert hasattr(VerifyCodeType, "BIND_WALLET")
        assert VerifyCodeType.BIND_WALLET.value == "BIND_WALLET"


class TestBindWalletRequest:
    """测试绑定钱包请求模型"""

    def test_valid_request(self):
        """测试有效请求"""
        from app.api.endpoints.hyperliquid_auth import BindWalletRequest
        from pydantic import ValidationError

        try:
            req = BindWalletRequest(
                wallet_address="TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj",
                code="123456"
            )
            assert req.wallet_address == "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj"
            assert req.code == "123456"
        except ValidationError as e:
            pytest.fail(f"Should not raise ValidationError: {e}")

    def test_invalid_address_too_short(self):
        """测试地址太短"""
        from app.api.endpoints.hyperliquid_auth import BindWalletRequest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            BindWalletRequest(
                wallet_address="TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8",
                code="123456"
            )

    def test_invalid_address_wrong_prefix(self):
        """测试地址不是 T 开头"""
        from app.api.endpoints.hyperliquid_auth import BindWalletRequest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            BindWalletRequest(
                wallet_address="0x1234567890123456789012345678901234567890",
                code="123456"
            )

    def test_invalid_code_length(self):
        """测试验证码长度不对"""
        from app.api.endpoints.hyperliquid_auth import BindWalletRequest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            BindWalletRequest(
                wallet_address="TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj",
                code="12345"
            )


class TestBindWalletResponse:
    """测试绑定钱包响应模型"""

    def test_response_model(self):
        """测试响应模型"""
        from app.api.endpoints.hyperliquid_auth import BindWalletResponse

        response = BindWalletResponse(
            success=True,
            message="钱包绑定成功",
            trc20_wallet="TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj",
            wallet_bound_at="2026-03-02T10:00:00"
        )

        assert response.success is True
        assert response.message == "钱包绑定成功"
        assert response.trc20_wallet == "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj"


class TestHLUserModel:
    """测试 HLUser 模型钱包字段"""

    def test_user_has_trc20_wallet_field(self, test_user):
        """测试用户有 trc20_wallet 字段"""
        assert hasattr(test_user, "trc20_wallet")

    def test_user_has_wallet_bound_at_field(self, test_user):
        """测试用户有 wallet_bound_at 字段"""
        assert hasattr(test_user, "wallet_bound_at")

    def test_wallet_fields_default_to_none(self, test_user):
        """测试钱包字段默认为 None"""
        assert test_user.trc20_wallet is None
        assert test_user.wallet_bound_at is None

    def test_can_set_wallet_address(self, db_session, test_user):
        """测试可以设置钱包地址"""
        test_user.trc20_wallet = "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj"
        test_user.wallet_bound_at = datetime.now(timezone.utc)
        db_session.commit()
        db_session.refresh(test_user)

        assert test_user.trc20_wallet == "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj"
        assert test_user.wallet_bound_at is not None


class TestHLUserResponse:
    """测试用户响应模型"""

    def test_response_has_wallet_fields(self):
        """测试响应包含钱包字段"""
        from app.api.endpoints.hyperliquid_auth import HLUserResponse

        response = HLUserResponse(
            id=1,
            username="test",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            trc20_wallet="TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj",
            wallet_bound_at="2026-03-02T10:00:00",
            created_at="2026-01-01T00:00:00",
        )

        assert response.trc20_wallet == "TDPBRDmZ3EKG2SmmtS2FArSQERLkJ6E8pj"
        assert response.wallet_bound_at == "2026-03-02T10:00:00"

    def test_response_wallet_fields_nullable(self):
        """测试钱包字段可为空"""
        from app.api.endpoints.hyperliquid_auth import HLUserResponse

        response = HLUserResponse(
            id=1,
            username="test",
            email="test@example.com",
            is_active=True,
            has_binance_config=False,
            created_at="2026-01-01T00:00:00",
        )

        assert response.trc20_wallet is None
        assert response.wallet_bound_at is None
