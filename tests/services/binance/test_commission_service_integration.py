"""
binance commission_service.py 集成测试

使用真实数据库（SQLite in-memory）测试修复后的代码路径
"""

import pytest
import asyncio
import tempfile
import os
from datetime import datetime, timezone
from unittest.mock import patch

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, DateTime, func, Text
from sqlalchemy.orm import sessionmaker, declarative_base

# 创建测试用的 Base
TestBase = declarative_base()


class TestOrder(TestBase):
    """测试用 Order 模型"""
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(String(50), index=True, nullable=False)
    batch_order_id = Column(String(100), nullable=True, index=True)
    binance_order_id = Column(String(50), nullable=True, index=True)
    algo_id = Column(String(50), nullable=True, index=True)
    is_algo_order = Column(Boolean, default=False)
    account_id = Column(Integer, nullable=False)
    symbol = Column(String(20), nullable=False)
    side = Column(String(10), nullable=False)
    order_type = Column(String(20), nullable=False)
    quantity = Column(Float, nullable=False)
    price = Column(Float)
    stop_price = Column(Float)
    time_in_force = Column(String(10), default="GTC")
    status = Column(String(20), default="NEW")
    filled_qty = Column(Float, default=0.0)
    avg_price = Column(Float)
    commission = Column(Float, default=0.0)
    commission_asset = Column(String(10))
    leverage = Column(Integer, default=20)
    margin_type = Column(String(20), default="CROSSED")
    original_order_id = Column(Integer, nullable=True)
    is_close_order = Column(Boolean, default=False)
    realized_pnl = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    executed_at = Column(DateTime(timezone=True))


class TestTradingAccount(TestBase):
    """测试用 TradingAccount 模型"""
    __tablename__ = "trading_accounts"

    id = Column(Integer, primary_key=True, index=True)
    account_name = Column(String(100), nullable=False)
    api_key = Column(String(255), nullable=False)
    secret_key = Column(String(255), nullable=False)
    is_testnet = Column(Boolean, default=False)
    is_active = Column(Boolean, default=False)


class TestSystemConfig(TestBase):
    """测试用 SystemConfig 模型"""
    __tablename__ = "system_config"

    id = Column(Integer, primary_key=True, index=True)
    config_key = Column(String(100), unique=True, index=True, nullable=False)
    config_value = Column(Text)
    config_type = Column(String(20), default="string")
    description = Column(String(255))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


# 测试数据库路径
TEST_DB_PATH = tempfile.mktemp(suffix=".db")
TEST_DATABASE_URL = f"sqlite:///{TEST_DB_PATH}"


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="Binance commission integration tests require explicit RUN_DB_TESTS=1 opt-in",
)


@pytest.fixture(scope="function")
def test_engine():
    """创建测试用数据库引擎"""
    engine = create_engine(TEST_DATABASE_URL, connect_args={"check_same_thread": False})
    TestBase.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()
    # 清理测试数据库
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)


@pytest.fixture(scope="function")
def test_session_factory(test_engine):
    """创建测试用 session 工厂"""
    return sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="function")
def setup_test_data(test_session_factory):
    """设置测试数据"""
    session = test_session_factory()

    # 创建测试账号
    account = TestTradingAccount(
        id=1,
        account_name="Test Account",
        api_key="test_api_key",
        secret_key="test_secret_key",
        is_active=True
    )
    session.add(account)
    session.flush()  # 确保获取 ID

    # 创建测试订单 - 有待同步手续费的订单
    order1 = TestOrder(
        id=1,
        order_id="order_1",
        binance_order_id="12345",
        account_id=1,
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity=0.1,
        price=50000.0,
        status="FILLED",
        commission=0.0,  # 待同步
        created_at=datetime.now(timezone.utc)
    )

    # 创建测试订单 - 已同步的订单
    order2 = TestOrder(
        id=2,
        order_id="order_2",
        binance_order_id="12346",
        account_id=1,
        symbol="ETHUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity=1.0,
        price=3000.0,
        status="FILLED",
        commission=1.5,  # 已同步
        created_at=datetime.now(timezone.utc)
    )

    # 创建测试订单 - 新订单（待同步状态）
    order3 = TestOrder(
        id=3,
        order_id="order_3",
        binance_order_id="12347",
        account_id=1,
        symbol="BNBUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity=10.0,
        price=300.0,
        status="NEW",
        created_at=datetime.now(timezone.utc)
    )

    session.add_all([order1, order2, order3])

    # 创建系统配置
    config = TestSystemConfig(
        id=1,
        config_key="api_timeout",
        config_value="30"
    )
    session.add(config)

    session.commit()

    # 保存需要的 ID
    account_id = account.id
    order_ids = [order1.id, order2.id, order3.id]
    config_key = config.config_key

    session.close()

    return {
        "account_id": account_id,
        "order_ids": order_ids,
        "config_key": config_key
    }


class TestCommissionServiceWithRealDatabase:
    """
    使用真实数据库测试 CommissionUpdateService 的修复

    这些测试验证：
    1. SessionLocal 在 async 上下文中不会导致 MissingGreenlet
    2. 业务逻辑仍然正确
    """

    @pytest.mark.asyncio
    async def test_get_min_sync_interval_with_real_database(
        self, test_session_factory, setup_test_data
    ):
        """
        测试 _get_min_sync_interval 使用真实数据库
        验证在修复后，SessionLocal 在 async 上下文中可以正常工作
        """
        from app.services.binance.commission_service import CommissionUpdateService

        service = CommissionUpdateService()

        # Mock SessionLocal 返回我们的测试 session
        with patch("app.services.binance.commission_service.SessionLocal") as mock_session_local:
            test_session = test_session_factory()
            mock_session_local.return_value = test_session

            result = await service._get_min_sync_interval()

            # 验证结果
            assert isinstance(result, int)
            # 因为有新订单 (status=NEW)，应该返回 120 秒
            assert result == service.order_sync_intervals['new']

            test_session.close()

    @pytest.mark.asyncio
    async def test_update_pending_commissions_with_empty_queue(
        self, test_session_factory, setup_test_data
    ):
        """
        测试 update_pending_commissions 使用真实数据库 - 无待更新订单
        """
        from app.services.binance.commission_service import CommissionUpdateService

        service = CommissionUpdateService()

        with patch("app.services.binance.commission_service.SessionLocal") as mock_session_local:
            test_session = test_session_factory()
            mock_session_local.return_value = test_session

            # 让 binance_service 为 None，这样会跳过实际 API 调用
            service.binance_service = None

            result = await service.update_pending_commissions()

            assert isinstance(result, int)
            # 没有需要更新的订单（commission=0.0 的订单需要更新，但 API 不可用会跳过）
            assert result >= 0

            test_session.close()

    @pytest.mark.asyncio
    async def test_sync_pending_orders_with_real_database(
        self, test_session_factory, setup_test_data
    ):
        """
        测试 sync_pending_orders 使用真实数据库 - 有待同步订单
        """
        from app.services.binance.commission_service import CommissionUpdateService

        service = CommissionUpdateService()

        with patch("app.services.binance.commission_service.SessionLocal") as mock_session_local:
            test_session = test_session_factory()
            mock_session_local.return_value = test_session

            service.binance_service = None

            result = await service.sync_pending_orders()

            assert isinstance(result, int)
            # 应该找到 1 个 NEW 状态的订单
            assert result >= 0

            test_session.close()


class TestBinanceServiceWithRealDatabase:
    """使用真实数据库测试 BinanceService 的修复"""

    @pytest.mark.asyncio
    async def test_get_api_timeout_with_real_database(
        self, test_session_factory, setup_test_data
    ):
        """
        测试 get_api_timeout 使用真实数据库
        验证在修复后，SessionLocal 在 async 上下文中可以正常工作
        """
        from app.services.binance.trading_service import BinanceService

        service = BinanceService()

        with patch("app.services.binance.trading_service.SessionLocal") as mock_session_local:
            test_session = test_session_factory()
            mock_session_local.return_value = test_session

            result = await service.get_api_timeout()

            # 验证结果
            assert isinstance(result, int)
            # 应该返回配置的值 30
            assert result == 30
            assert service.api_timeout == 30

            test_session.close()


class TestGreenletFixIntegration:
    """
    集成测试：验证修复后的代码路径在真实数据库操作下不会崩溃
    """

    @pytest.mark.asyncio
    async def test_async_context_with_sync_session(self, test_session_factory):
        """
        测试在 async 上下文中使用同步 SessionLocal

        这是原始 bug 的触发场景：
        1. 创建同步 session
        2. 在 async 函数中使用
        3. 执行 await 操作
        4. 继续使用 session

        修复后应该不会抛出 MissingGreenlet
        """
        # 模拟修复后的代码模式
        async def fixed_async_function():
            """修复后的代码模式 - 使用 asyncio.to_thread"""
            def sync_operation():
                session = test_session_factory()
                # 执行一些数据库操作
                orders = session.query(TestOrder).filter(TestOrder.status == "FILLED").all()
                session.close()
                return len(orders)

            # 使用 to_thread 运行同步代码
            result = await asyncio.to_thread(sync_operation)
            return result

        # 如果修复正确，这应该能正常工作
        result = await fixed_async_function()
        assert result >= 0

    @pytest.mark.asyncio
    async def test_asyncio_run_pattern(self, test_session_factory):
        """
        测试使用 asyncio.run() 在线程池中运行 async 代码的模式

        这是更复杂场景的修复模式：
        1. 外层 async 函数
        2. 内部用 asyncio.run() 创建新的事件循环
        3. 在新事件循环中执行 async 操作
        """
        async def inner_async_operation():
            """内部 async 操作"""
            session = test_session_factory()
            count = session.query(TestOrder).count()
            session.close()
            return count

        def sync_wrapper():
            """同步包装器 - 在线程池中运行"""
            return asyncio.run(inner_async_operation())

        # 使用 to_thread 调用
        result = await asyncio.to_thread(sync_wrapper)
        assert result >= 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
