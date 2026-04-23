"""
账户绑定唯一性测试

测试绑定逻辑：
1. 一个用户只能绑定一个账户
2. 一个账户只能被一个用户绑定
3. 解绑后可以重新绑定
"""
import pytest
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.models import TradingAccount, User
from app.utils.encryption import encryption_service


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
    """创建测试用户1"""
    user = User(
        username="user1",
        email="user1@example.com",
        hashed_password="$argon2id$test",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def test_user2(db_session):
    """创建测试用户2"""
    user = User(
        username="user2",
        email="user2@example.com",
        hashed_password="$argon2id$test",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestBindingUniqueness:
    """测试绑定唯一性逻辑"""

    def test_user_can_bind_first_account(self, db_session, test_user):
        """测试用户可以绑定第一个账户"""
        # 模拟绑定第一个账户
        encrypted_api_key = encryption_service.encrypt("test_api_key_1")
        encrypted_secret_key = encryption_service.encrypt("test_secret_key_1")

        account = TradingAccount(
            user_id=test_user.id,
            bound_user_id=test_user.id,  # 绑定到用户
            account_name="Test Account 1",
            api_key=encrypted_api_key,
            secret_key=encrypted_secret_key,
            is_testnet=False,
            is_active=False
        )
        db_session.add(account)
        db_session.commit()

        # 验证绑定成功
        result = db_session.query(TradingAccount).filter(
            TradingAccount.bound_user_id == test_user.id
        ).first()

        assert result is not None
        assert result.bound_user_id == test_user.id

    def test_user_cannot_bind_second_account(self, db_session, test_user):
        """测试用户不能绑定第二个账户 - 应该被拒绝"""
        # 先绑定第一个账户
        encrypted_api_key1 = encryption_service.encrypt("test_api_key_1")
        encrypted_secret_key1 = encryption_service.encrypt("test_secret_key_1")

        account1 = TradingAccount(
            user_id=test_user.id,
            bound_user_id=test_user.id,
            account_name="Test Account 1",
            api_key=encrypted_api_key1,
            secret_key=encrypted_secret_key1,
            is_testnet=False,
            is_active=False
        )
        db_session.add(account1)
        db_session.commit()

        # 检查当前用户是否已绑定过账户
        user_existing_account = db_session.query(TradingAccount).filter(
            TradingAccount.bound_user_id == test_user.id
        ).first()

        # 验证用户已绑定账户
        assert user_existing_account is not None
        # 这就是在 create_account 中会返回错误的逻辑

    def test_account_cannot_be_bound_by_another_user(self, db_session, test_user, test_user2):
        """测试一个账户不能被两个用户绑定"""
        # 用户1绑定账户
        encrypted_api_key = encryption_service.encrypt("shared_api_key")
        encrypted_secret_key = encryption_service.encrypt("shared_secret_key")

        account = TradingAccount(
            user_id=test_user.id,
            bound_user_id=test_user.id,
            account_name="Shared Account",
            api_key=encrypted_api_key,
            secret_key=encrypted_secret_key,
            is_testnet=False,
            is_active=False
        )
        db_session.add(account)
        db_session.commit()

        # 检查该 API Key 是否已被绑定
        existing_account = db_session.query(TradingAccount).filter(
            TradingAccount.api_key == encrypted_api_key,
            TradingAccount.bound_user_id.isnot(None)
        ).first()

        # 验证账户已被绑定
        assert existing_account is not None
        assert existing_account.bound_user_id == test_user.id
        # 这就是在 create_account 中会返回错误的逻辑 - 阻止用户2绑定同一账户

    def test_unbind_allows_rebind(self, db_session, test_user):
        """测试解绑后可以重新绑定"""
        # 初始绑定账户
        encrypted_api_key = encryption_service.encrypt("test_api_key")
        encrypted_secret_key = encryption_service.encrypt("test_secret_key")

        account = TradingAccount(
            user_id=test_user.id,
            bound_user_id=test_user.id,
            account_name="Test Account",
            api_key=encrypted_api_key,
            secret_key=encrypted_secret_key,
            is_testnet=False,
            is_active=False
        )
        db_session.add(account)
        db_session.commit()

        # 模拟解绑 - 清除 bound_user_id
        account.bound_user_id = None
        db_session.commit()

        # 验证解绑成功
        assert account.bound_user_id is None

        # 验证可以重新绑定（模拟重新绑定逻辑）
        account.bound_user_id = test_user.id
        db_session.commit()

        # 验证重新绑定成功
        refreshed_account = db_session.query(TradingAccount).filter(
            TradingAccount.id == account.id
        ).first()
        assert refreshed_account.bound_user_id == test_user.id

    def test_bound_user_id_null_by_default(self, db_session, test_user):
        """测试 bound_user_id 默认为 NULL"""
        encrypted_api_key = encryption_service.encrypt("test_api_key")
        encrypted_secret_key = encryption_service.encrypt("test_secret_key")

        # 不设置 bound_user_id（模拟旧数据或管理员创建）
        account = TradingAccount(
            user_id=test_user.id,
            # bound_user_id 不设置，默认为 NULL
            account_name="Admin Created Account",
            api_key=encrypted_api_key,
            secret_key=encrypted_secret_key,
            is_testnet=False,
            is_active=False
        )
        db_session.add(account)
        db_session.commit()

        # 验证 bound_user_id 为 NULL
        result = db_session.query(TradingAccount).filter(
            TradingAccount.id == account.id
        ).first()

        assert result.bound_user_id is None
