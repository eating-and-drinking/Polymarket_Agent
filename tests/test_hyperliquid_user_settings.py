"""
用户个人设置功能测试

测试仍保留的个人资料字段行为
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.core.database import Base, get_db
from app.models.hyperliquid_models import HLUser


# 测试数据库配置
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db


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
    # 使用简单的哈希，避免 argon2 依赖问题
    user = HLUser(
        username="testuser",
        email="test@example.com",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=4$test$test",  # mock hash
        is_active=True,
        avatar_url="https://example.com/avatar.jpg",
        social_links={"x": "https://x.com/testuser"}
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestHLUserModel:
    """测试 HLUser 模型"""

    def test_user_has_avatar_url_field(self, db_session):
        """测试用户模型包含 avatar_url 字段"""
        # 创建用户时设置 avatar_url
        user = HLUser(
            username="avatar_test",
            email="avatar@test.com",
            hashed_password="hashed",
            avatar_url="https://example.com/new_avatar.jpg"
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

        # 验证 avatar_url 字段
        assert user.avatar_url == "https://example.com/new_avatar.jpg"

    def test_user_avatar_url_default_none(self, db_session):
        """测试用户 avatar_url 默认值为 None"""
        user = HLUser(
            username="no_avatar",
            email="noavatar@test.com",
            hashed_password="hashed"
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

        assert user.avatar_url is None

    def test_user_can_be_created_without_hashed_password(self, db_session):
        """测试 Privy 用户可在无密码哈希时创建"""
        user = HLUser(
            username="privy_only_user",
            email="privy-only@test.com",
            hashed_password=None,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

        assert user.hashed_password is None

class TestAvatarUpdate:
    """测试头像更新"""

    def test_update_avatar_url(self, db_session, test_user):
        """测试更新头像 URL"""
        new_avatar_url = "https://example.com/new_avatar.png"

        test_user.avatar_url = new_avatar_url
        db_session.commit()
        db_session.refresh(test_user)

        assert test_user.avatar_url == new_avatar_url
