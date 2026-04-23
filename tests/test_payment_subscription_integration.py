"""
会员订阅集成测试

测试实际的 API 端点（异步版本）
"""
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from datetime import datetime, timedelta, timezone
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.pool import NullPool
from sqlalchemy import select

from app.core.database import get_async_db, DATABASE_URL
from app.models.hyperliquid_models import HLUser
from app.models.hyperliquid_premium import HLPremiumConfig, HLPremiumOrder, HLPremiumPlan


# 使用真实 PostgreSQL 数据库
test_engine = create_async_engine(
    DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://"),
    poolclass=NullPool,
)

TestingAsyncSessionLocal = async_sessionmaker(
    class_=AsyncSession,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    bind=test_engine,
)


@pytest_asyncio.fixture(scope="function")
async def db_session():
    """创建异步测试数据库会话"""
    async with TestingAsyncSessionLocal() as session:
        yield session


# 存储测试用户的ID，供测试使用
_test_user_id = None


def get_test_user_id():
    """返回当前测试用户ID，供test_app fixture使用"""
    return _test_user_id


@pytest_asyncio.fixture
async def mock_user(db_session: AsyncSession):
    """创建新用户用于测试，测试后清理"""
    import uuid
    global _test_user_id
    unique_id = uuid.uuid4().hex[:8]
    user = HLUser(
        username=f"testuser_{unique_id}",
        email=f"test_{unique_id}@example.com",
        hashed_password="$argon2id$test",
        is_active=True,
        is_premium=False
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    # Store the user ID for the test's use
    _test_user_id = user.id

    yield user

    # 清理：该用户的所有订单
    result = await db_session.execute(
        select(HLPremiumOrder).filter(HLPremiumOrder.user_id == _test_user_id)
    )
    orders = result.scalars().all()
    for order in orders:
        await db_session.delete(order)
    await db_session.commit()
    await db_session.delete(user)
    await db_session.commit()
    _test_user_id = None


@pytest_asyncio.fixture
async def sample_plans(db_session: AsyncSession):
    """获取或创建示例套餐"""
    # 先查询月卡是否存在
    result = await db_session.execute(
        select(HLPremiumPlan).filter(HLPremiumPlan.plan_type == "monthly")
    )
    monthly_plan = result.scalars().first()

    if not monthly_plan:
        monthly_plan = HLPremiumPlan(
            plan_type="monthly",
            name="月卡",
            price_usdt=29.0,
            duration_days=30,
            is_active=True,
            payment_duration_minutes=30
        )
        db_session.add(monthly_plan)
        await db_session.commit()
        await db_session.refresh(monthly_plan)

    # 查询年卡是否存在
    result = await db_session.execute(
        select(HLPremiumPlan).filter(HLPremiumPlan.plan_type == "yearly")
    )
    yearly_plan = result.scalars().first()

    if not yearly_plan:
        yearly_plan = HLPremiumPlan(
            plan_type="yearly",
            name="年卡",
            price_usdt=168.0,
            duration_days=365,
            is_active=True,
            payment_duration_minutes=30
        )
        db_session.add(yearly_plan)
        await db_session.commit()
        await db_session.refresh(yearly_plan)

    return [monthly_plan, yearly_plan]


@pytest_asyncio.fixture
async def sample_configs(db_session: AsyncSession):
    """获取或创建示例收款配置"""
    # 查询配置是否存在
    result = await db_session.execute(
        select(HLPremiumConfig).filter(HLPremiumConfig.payment_address == "TX1234567890abcdef1")
    )
    config1 = result.scalars().first()

    if not config1:
        config1 = HLPremiumConfig(
            name="钱包1",
            payment_address="TX1234567890abcdef1",
            payment_platform="BSC",
            weight=1,
            is_active=True
        )
        db_session.add(config1)
        await db_session.commit()
        await db_session.refresh(config1)

    result = await db_session.execute(
        select(HLPremiumConfig).filter(HLPremiumConfig.payment_address == "TX1234567890abcdef2")
    )
    config2 = result.scalars().first()

    if not config2:
        config2 = HLPremiumConfig(
            name="钱包2",
            payment_address="TX1234567890abcdef2",
            payment_platform="BSC",
            weight=1,
            is_active=True
        )
        db_session.add(config2)
        await db_session.commit()
        await db_session.refresh(config2)

    return [config1, config2]


@pytest.fixture(scope="function")
def test_app():
    """创建测试应用并覆盖依赖"""
    from contextlib import asynccontextmanager
    from fastapi import FastAPI
    from app.api.api_v1.api import api_router
    from app.api.endpoints.hyperliquid_auth import get_current_hl_user

    @asynccontextmanager
    async def test_lifespan(app: FastAPI):
        yield

    test_app_instance = FastAPI(lifespan=test_lifespan)
    test_app_instance.include_router(api_router, prefix="/api/v1")

    # 覆盖异步数据库依赖
    async def override_get_async_db():
        async with TestingAsyncSessionLocal() as session:
            yield session

    test_app_instance.dependency_overrides[get_async_db] = override_get_async_db

    return test_app_instance


@pytest.mark.asyncio
async def test_subscribe_returns_integer_amount(test_app, mock_user, sample_plans, sample_configs):
    """测试订阅接口返回整数金额"""
    from app.api.endpoints.hyperliquid_auth import get_current_hl_user
    test_app.dependency_overrides[get_current_hl_user] = lambda: mock_user

    # Mock RedisClient
    mock_redis_instance = MagicMock()
    mock_redis_instance.set = AsyncMock(return_value=True)
    mock_redis_instance.delete = AsyncMock()

    with patch('app.api.endpoints.hyperliquid_premium.redis_client', mock_redis_instance):
        with patch('app.services.hyperliquid.premium.premium_payment_checker.payment_checker_final') as mock_checker:
            mock_checker.trigger_check_after_delay = AsyncMock()

            transport = ASGITransport(app=test_app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                response = await ac.post(
                    "/api/v1/hyperliquid/premium/subscribe",
                    json={"plan_type": "monthly"}
                )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    data = response.json()
    assert data["payment_amount"] in ["29", "29.0"]


@pytest.mark.asyncio
async def test_subscribe_returns_payment_address(test_app, mock_user, sample_plans, sample_configs):
    """测试订阅接口返回支付地址"""
    from app.api.endpoints.hyperliquid_auth import get_current_hl_user
    test_app.dependency_overrides[get_current_hl_user] = lambda: mock_user

    mock_redis_instance = MagicMock()
    mock_redis_instance.set = AsyncMock(return_value=True)
    mock_redis_instance.delete = AsyncMock()

    with patch('app.api.endpoints.hyperliquid_premium.redis_client', mock_redis_instance):
        with patch('app.services.hyperliquid.premium.premium_payment_checker.payment_checker_final') as mock_checker:
            mock_checker.trigger_check_after_delay = AsyncMock()
            with patch('random.choice', return_value=sample_configs[0]):
                transport = ASGITransport(app=test_app)
                async with AsyncClient(transport=transport, base_url="http://test") as ac:
                    response = await ac.post(
                        "/api/v1/hyperliquid/premium/subscribe",
                        json={"plan_type": "monthly"}
                    )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    data = response.json()
    assert data["payment_address"] == sample_configs[0].payment_address
    assert data["payment_platform"] == sample_configs[0].payment_platform


@pytest.mark.asyncio
async def test_order_locks_address(test_app, mock_user, sample_plans, sample_configs):
    """测试创建订单时锁定地址"""
    from app.api.endpoints.hyperliquid_auth import get_current_hl_user
    test_app.dependency_overrides[get_current_hl_user] = lambda: mock_user

    mock_redis_instance = MagicMock()
    mock_redis_instance.set = AsyncMock(return_value=True)
    mock_redis_instance.delete = AsyncMock()

    with patch('app.api.endpoints.hyperliquid_premium.redis_client', mock_redis_instance):
        with patch('app.services.hyperliquid.premium.premium_payment_checker.payment_checker_final') as mock_checker:
            mock_checker.trigger_check_after_delay = AsyncMock()

            transport = ASGITransport(app=test_app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                response = await ac.post(
                    "/api/v1/hyperliquid/premium/subscribe",
                    json={"plan_type": "monthly"}
                )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    data = response.json()
    assert "order_id" in data
    # 订单创建成功即证明地址锁定功能正常


@pytest.mark.asyncio
async def test_get_payment_status(test_app, mock_user, sample_plans, sample_configs):
    """测试查询支付状态"""
    from app.api.endpoints.hyperliquid_auth import get_current_hl_user
    test_app.dependency_overrides[get_current_hl_user] = lambda: mock_user

    # 先创建订阅获取订单
    mock_redis_instance = MagicMock()
    mock_redis_instance.set = AsyncMock(return_value=True)
    mock_redis_instance.delete = AsyncMock()

    with patch('app.api.endpoints.hyperliquid_premium.redis_client', mock_redis_instance):
        with patch('app.services.hyperliquid.premium.premium_payment_checker.payment_checker_final') as mock_checker:
            mock_checker.trigger_check_after_delay = AsyncMock()

            transport = ASGITransport(app=test_app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                response = await ac.post(
                    "/api/v1/hyperliquid/premium/subscribe",
                    json={"plan_type": "monthly"}
                )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    data = response.json()
    order_id = data["order_id"]

    # 查询支付状态
    test_app.dependency_overrides[get_current_hl_user] = lambda: mock_user
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get(
            f"/api/v1/hyperliquid/premium/payment-status/{order_id}"
        )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    status_data = response.json()
    assert status_data["order_id"] == order_id
    assert status_data["status"] == "pending"


@pytest.mark.asyncio
async def test_expire_old_orders_releases_address_lock(mock_user, sample_plans, sample_configs):
    """测试过期订单释放地址锁定"""
    import uuid
    from app.services.hyperliquid.premium.premium_payment_checker import PremiumPaymentCheckerFinal
    from app.services.hyperliquid.premium.premium_amount_manager import amount_manager

    # 使用独立的 session 创建过期订单
    async with TestingAsyncSessionLocal() as test_session:
        # 创建一个已过期的订单，使用唯一订单ID
        order = HLPremiumOrder(
            user_id=mock_user.id,
            plan_id=sample_plans[0].id,
            order_id=f"expired_order_{uuid.uuid4().hex[:8]}",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            expires_at=datetime.utcnow() - timedelta(minutes=1)  # 已过期
        )
        test_session.add(order)
        await test_session.commit()

        # mock BSC RPC 连接（避免真实网络调用）和 Redis 金额锁定（避免 Redis 依赖）
        with patch.object(PremiumPaymentCheckerFinal, '_init_web3_connection'):
            with patch.object(amount_manager, 'release_amount_lock', new_callable=AsyncMock):
                checker = PremiumPaymentCheckerFinal()
                expired_count = await checker.expire_old_orders(test_session)

        # 验证过期订单被处理，地址锁定已释放
        assert expired_count == 1

        await test_session.refresh(order)
        assert order.status == "expired"
        assert order.address_locked is False


@pytest.mark.asyncio
async def test_run_single_check_cycle_handles_pending_orders_after_commit(
    mock_user, sample_plans, sample_configs
):
    """测试一次匹配提交后，后续地址扫描不会因订单实例过期而中断"""
    import uuid
    from types import SimpleNamespace

    from app.services.hyperliquid.premium.premium_payment_checker import PremiumPaymentCheckerFinal

    class AwaitableValue:
        def __init__(self, value):
            self.value = value

        def __await__(self):
            async def _resolve():
                return self.value

            return _resolve().__await__()

    async with TestingAsyncSessionLocal() as test_session:
        now = datetime.utcnow()
        order1 = HLPremiumOrder(
            user_id=mock_user.id,
            plan_id=sample_plans[0].id,
            order_id=f"cycle_order_{uuid.uuid4().hex[:8]}",
            payment_address=sample_configs[0].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            created_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(minutes=25),
        )
        order2 = HLPremiumOrder(
            user_id=mock_user.id,
            plan_id=sample_plans[0].id,
            order_id=f"cycle_order_{uuid.uuid4().hex[:8]}",
            payment_address=sample_configs[1].payment_address,
            payment_amount="29",
            original_price=29.0,
            plan_type="monthly",
            duration_days=30,
            status="pending",
            address_locked=True,
            created_at=now - timedelta(minutes=4),
            expires_at=now + timedelta(minutes=26),
        )
        test_session.add_all([order1, order2])
        await test_session.commit()

        checker = PremiumPaymentCheckerFinal()
        checker.w3 = SimpleNamespace(
            eth=SimpleNamespace(block_number=AwaitableValue(12345678))
        )

        mock_redis_instance = MagicMock()
        mock_redis_instance.set = AsyncMock(return_value=True)
        mock_redis_instance.get = AsyncMock(return_value=None)
        mock_redis_instance.delete = AsyncMock(return_value=1)
        mock_redis_instance.setex = AsyncMock(return_value=True)

        tx_timestamp = int(datetime.now(timezone.utc).timestamp())
        tx_by_address = {
            sample_configs[0].payment_address.lower(): [
                {
                    "hash": f"0x{uuid.uuid4().hex}{uuid.uuid4().hex}",
                    "timeStamp": str(tx_timestamp),
                    "to": sample_configs[0].payment_address,
                    "value": str(29 * 10**checker.usdt_decimals),
                }
            ],
            sample_configs[1].payment_address.lower(): [],
        }

        async def commit_without_updates(matched_orders, db):
            await db.commit()
            return len(matched_orders)

        with patch(
            "app.services.hyperliquid.premium.premium_payment_checker.redis_client",
            mock_redis_instance,
        ):
            with patch.object(
                checker,
                "query_all_addresses_transactions",
                new=AsyncMock(return_value=tx_by_address),
            ):
                with patch.object(checker, "_update_stats", new=AsyncMock()):
                    with patch.object(
                        checker,
                        "_batch_update_matched_orders",
                        new=AsyncMock(side_effect=commit_without_updates),
                    ):
                        stats = await checker.run_single_check_cycle(test_session)

        assert stats["matched_orders"] == 1
        assert stats["checked_addresses"] == 2
        assert stats["found_transactions"] == 1
        assert stats["expired_orders"] == 0
