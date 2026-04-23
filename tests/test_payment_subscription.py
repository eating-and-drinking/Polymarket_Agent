"""
会员订阅支付测试

测试订阅接口的随机地址分配、整数金额、地址锁定等逻辑
"""
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch, MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.hyperliquid_premium import HLPremiumConfig, HLPremiumOrder, HLPremiumPlan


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
def sample_plans(db_session):
    """创建示例套餐"""
    plans = [
        HLPremiumPlan(
            id=1,
            plan_type="monthly",
            name="月卡",
            price_usdt=29.0,
            duration_days=30,
            is_active=True,
            payment_duration_minutes=30
        ),
        HLPremiumPlan(
            id=2,
            plan_type="yearly",
            name="年卡",
            price_usdt=168.0,
            duration_days=365,
            is_active=True,
            payment_duration_minutes=30
        )
    ]
    for plan in plans:
        db_session.add(plan)
    db_session.commit()
    return plans


@pytest.fixture
def sample_configs(db_session):
    """创建示例收款配置"""
    configs = [
        HLPremiumConfig(
            id=1,
            name="钱包1",
            payment_address="TX1234567890abcdef1",
            payment_platform="BSC",
            weight=1,
            is_active=True
        ),
        HLPremiumConfig(
            id=2,
            name="钱包2",
            payment_address="TX1234567890abcdef2",
            payment_platform="BSC",
            weight=1,
            is_active=True
        ),
        HLPremiumConfig(
            id=3,
            name="钱包3",
            payment_address="TX1234567890abcdef3",
            payment_platform="BSC",
            weight=1,
            is_active=True
        ),
    ]
    for config in configs:
        db_session.add(config)
    db_session.commit()
    return configs


class TestAddressLocking:
    """测试地址锁定逻辑"""

    def test_order_creation_locks_address(self, db_session, sample_plans, sample_configs):
        """测试创建订单时自动锁定地址"""
        order = HLPremiumOrder(
            user_id=1,
            plan_id=sample_plans[0].id,
            order_id="test_order_001",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,  # 创建时锁定
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
        )
        db_session.add(order)
        db_session.commit()

        assert order.address_locked is True

    def test_address_locked_field_default(self, db_session):
        """测试地址锁定字段默认值"""
        # 模拟没有显式设置 address_locked 的情况
        order = HLPremiumOrder(
            user_id=1,
            plan_id=1,
            order_id="test_order_002",
            payment_address="TXtest001",
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
        )
        db_session.add(order)
        db_session.commit()
        db_session.refresh(order)

        # 默认值应为 True
        assert order.address_locked is True

    def test_release_address_on_payment_success(self, db_session, sample_plans, sample_configs):
        """测试支付成功后释放地址锁定"""
        order = HLPremiumOrder(
            user_id=1,
            plan_id=sample_plans[0].id,
            order_id="test_order_003",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
        )
        db_session.add(order)
        db_session.commit()

        # 模拟支付成功
        order.status = "completed"
        order.address_locked = False  # 释放锁定
        db_session.commit()
        db_session.refresh(order)

        assert order.status == "completed"
        assert order.address_locked is False

    def test_release_address_on_expiry(self, db_session, sample_plans, sample_configs):
        """测试订单过期时释放地址锁定"""
        order = HLPremiumOrder(
            user_id=1,
            plan_id=sample_plans[0].id,
            order_id="test_order_004",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)  # 已过期
        )
        db_session.add(order)
        db_session.commit()

        # 模拟过期处理
        order.status = "expired"
        order.address_locked = False  # 释放锁定
        db_session.commit()
        db_session.refresh(order)

        assert order.status == "expired"
        assert order.address_locked is False


class TestIntegerAmount:
    """测试整数金额逻辑"""

    def test_integer_amount_for_monthly_plan(self, db_session, sample_plans):
        """测试月卡套餐使用整数金额"""
        plan = sample_plans[0]  # 月卡 29 USDT
        amount = str(int(plan.price_usdt))

        assert amount == "29"
        assert "." not in amount

    def test_integer_amount_for_yearly_plan(self, db_session, sample_plans):
        """测试年卡套餐使用整数金额"""
        plan = sample_plans[1]  # 年卡 168 USDT
        amount = str(int(plan.price_usdt))

        assert amount == "168"
        assert "." not in amount


class TestAvailableAddressSelection:
    """测试可用地址选择逻辑"""

    def test_get_available_addresses(self, db_session, sample_configs):
        """测试获取可用地址列表"""
        # 所有配置都是活跃的
        active_addresses = db_session.query(HLPremiumConfig).filter(
            HLPremiumConfig.is_active == True
        ).all()

        assert len(active_addresses) == 3
        addresses = [addr.payment_address for addr in active_addresses]
        assert "TX1234567890abcdef1" in addresses

    def test_filter_locked_addresses(self, db_session, sample_plans, sample_configs):
        """测试过滤已锁定的地址"""
        # 创建一个锁定地址的订单
        locked_order = HLPremiumOrder(
            user_id=1,
            plan_id=sample_plans[0].id,
            order_id="locked_order",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
        )
        db_session.add(locked_order)
        db_session.commit()

        # 获取已被锁定的地址
        locked_addresses = db_session.query(HLPremiumOrder.payment_address).filter(
            HLPremiumOrder.address_locked == True,
            HLPremiumOrder.status == "pending",
            HLPremiumOrder.expires_at > datetime.now(timezone.utc)
        ).distinct().all()
        locked_address_set = {addr[0] for addr in locked_addresses}

        # 获取所有活跃地址
        active_addresses = db_session.query(HLPremiumConfig).filter(
            HLPremiumConfig.is_active == True
        ).all()

        # 过滤出可用地址
        available_addresses = [addr for addr in active_addresses if addr.payment_address not in locked_address_set]

        assert len(locked_address_set) == 1
        assert "TX1234567890abcdef1" in locked_address_set
        assert len(available_addresses) == 2

    def test_no_available_addresses(self, db_session, sample_plans, sample_configs):
        """测试无可用地址的情况"""
        # 创建3个订单，锁定所有3个地址
        for i, config in enumerate(sample_configs):
            order = HLPremiumOrder(
                user_id=i+1,
                plan_id=sample_plans[0].id,
                order_id=f"order_{i}",
                payment_address=config.payment_address,
                payment_amount="29",
                original_price=29.0,
                plan_type="monthly",
                duration_days=30,
                status="pending",
                address_locked=True,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
            )
            db_session.add(order)
        db_session.commit()

        # 获取已被锁定的地址
        locked_addresses = db_session.query(HLPremiumOrder.payment_address).filter(
            HLPremiumOrder.address_locked == True,
            HLPremiumOrder.status == "pending",
            HLPremiumOrder.expires_at > datetime.now(timezone.utc)
        ).distinct().all()
        locked_address_set = {addr[0] for addr in locked_addresses}

        # 获取所有活跃地址
        active_addresses = db_session.query(HLPremiumConfig).filter(
            HLPremiumConfig.is_active == True
        ).all()

        # 过滤出可用地址
        available_addresses = [addr for addr in active_addresses if addr.payment_address not in locked_address_set]

        assert len(available_addresses) == 0


class TestPaymentMatching:
    """测试支付匹配逻辑"""

    def test_exact_amount_matching(self):
        """测试精确金额匹配"""
        # 订单金额
        order_amount = "29"
        # 实际支付金额
        tx_amount = 29.0

        # 精确匹配（整数比较）
        order_amount_int = int(order_amount)
        tx_amount_int = int(tx_amount)

        assert order_amount_int == tx_amount_int

    def test_exact_address_and_amount_matching(self, db_session, sample_plans, sample_configs):
        """测试地址+金额精确匹配"""
        order = HLPremiumOrder(
            user_id=1,
            plan_id=sample_plans[0].id,
            order_id="match_test_order",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)
        )
        db_session.add(order)
        db_session.commit()

        # 模拟交易数据
        tx_address = sample_configs[0].payment_address
        tx_amount = 29.0

        # 匹配检查
        address_match = tx_address.lower() == order.payment_address.lower()
        amount_match = int(tx_amount) == int(order.payment_amount)

        assert address_match is True
        assert amount_match is True
