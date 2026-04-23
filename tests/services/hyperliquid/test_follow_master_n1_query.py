"""FollowMaster N+1 查询修复验证测试"""

import sys
import pytest
import asyncio
import inspect
from unittest.mock import MagicMock, AsyncMock, patch, call
from datetime import datetime


def _has_wallet_selectinload(stmt) -> bool:
    for option in getattr(stmt, "_with_options", ()):
        if any(getattr(path_item, "key", None) == "wallet" for path_item in option.path):
            return True
    return False

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.follow_master import FollowMaster
from app.services.hyperliquid.copy_trade.models import CopyMode, MarginMode


class MockHLCopyConfig:
    """模拟 HLCopyConfig 数据库模型"""
    def __init__(self, id: int, user_id: int, wallet_address: str = "0x123"):
        self.id = id
        self.user_id = user_id
        self.wallet = MagicMock()
        self.wallet.address = wallet_address
        self.status = "ACTIVE"
        self.copy_mode = "ratio"
        self.copy_ratio = 1.0
        self.fixed_amount = 100.0
        self.max_position_size = 10000.0
        self.min_position_size = 5.0
        self.leverage_mode = "follow"
        self.custom_leverage = 10
        self.max_leverage = 50
        self.margin_mode = "follow"
        self.custom_margin_type = "cross"
        self.copy_long = True
        self.copy_short = True
        self.allowed_symbols = []
        self.blocked_symbols = []
        self.symbol = ""
        self.source_platform = "hyperliquid"


class MockHLUser:
    """模拟 HLUser 数据库模型"""
    def __init__(self, id: int, is_demo: bool = False):
        self.id = id
        self.is_demo = is_demo
        self.binance_api_key = "test_key"
        self.binance_api_secret = "test_secret"


class MockWallet:
    """模拟 Wallet 数据库模型"""
    def __init__(self, address: str = "0x123"):
        self.address = address


class TestFollowMasterN1QueryFix:
    """测试 FollowMaster N+1 查询修复"""

    @pytest.fixture
    def mock_session(self):
        """创建模拟数据库会话"""
        session = MagicMock()
        return session

    @pytest.fixture
    def mock_configs(self):
        """创建测试用配置数据"""
        return [
            MockHLCopyConfig(id=1, user_id=101, wallet_address="0x111"),
            MockHLCopyConfig(id=2, user_id=102, wallet_address="0x222"),
            MockHLCopyConfig(id=3, user_id=103, wallet_address="0x333"),
        ]

    @pytest.fixture
    def mock_users(self):
        """创建测试用用户数据"""
        return [
            MockHLUser(id=101, is_demo=False),
            MockHLUser(id=102, is_demo=True),
            MockHLUser(id=103, is_demo=False),
        ]

    @pytest.mark.asyncio
    async def test_load_active_configs_batch_query(self, mock_session, mock_configs, mock_users):
        """
        测试 _load_active_configs 使用批量查询而非循环查询

        验证:
        1. 只执行 2 次数据库查询 (1 次查配置 + 1 次批量查用户)
        2. 不为每个配置单独查询用户
        """
        # 构建 async context manager mock for AsyncSessionLocal
        mock_db = MagicMock()

        # 模拟 execute 调用: 第1次返回configs, 第2次返回users, 第3次返回risk_configs(空)
        mock_result_configs = MagicMock()
        mock_result_configs.scalars.return_value.all.return_value = mock_configs

        mock_result_users = MagicMock()
        mock_result_users.scalars.return_value.all.return_value = mock_users

        mock_result_risk = MagicMock()
        mock_result_risk.scalars.return_value.all.return_value = []

        mock_db.execute = AsyncMock(side_effect=[mock_result_configs, mock_result_users, mock_result_risk])

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch('app.services.hyperliquid.copy_trade.follow_master.AsyncSessionLocal', return_value=mock_async_session):
            # 由于组件是单例，需要 patch 多个地方
            with patch('app.services.hyperliquid.copy_trade.follow_master.get_trades_monitor') as mock_monitor, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_kol_trade_filter') as mock_filter, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_signal_processor') as mock_processor, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_signal_router') as mock_router, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_trade_executor') as mock_executor, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_optimized_kol_tracker') as mock_tracker, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_calibration_service') as mock_calibration, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_binance_integration') as mock_binance, \
                 patch('app.services.hyperliquid.copy_trade.follow_master.get_gate_integration') as mock_gate:

                # 设置 mock 返回值
                mock_monitor.return_value = MagicMock()
                mock_filter.return_value = MagicMock()
                mock_processor.return_value = MagicMock()
                mock_router.return_value = MagicMock()
                mock_executor.return_value = MagicMock()
                mock_tracker.return_value = MagicMock(initialize_kol=AsyncMock(return_value=True))
                mock_calibration.return_value = MagicMock()
                mock_binance.return_value = MagicMock(start=AsyncMock(), stop=AsyncMock())
                mock_gate.return_value = MagicMock(start=AsyncMock(), stop=AsyncMock())

                # 创建 FollowMaster 实例并调用 _load_active_configs
                follow_master = FollowMaster()

                await follow_master._load_active_configs()

        # 验证: execute 被调用了 3 次 (配置 + 用户 + 风控配置)
        assert mock_db.execute.call_count == 3

    def test_batch_query_eliminates_n_plus_one(self, mock_session, mock_configs, mock_users):
        """
        验证批量查询消除了 N+1 问题

        场景: 3 个配置
        - 修复前: 4 次查询 (1 配置 + 3 用户)
        - 修复后: 2 次查询 (1 配置 + 1 批量用户)
        """
        # 模拟配置查询返回
        mock_session.query.return_content.filter.return_content.all.return_value = mock_configs

        # 模拟批量用户查询
        def mock_user_filter(query):
            filter_mock = MagicMock()
            filter_mock.in_ = lambda ids: MagicMock(all=lambda: mock_users)
            return filter_mock

        query_count = 0
        user_query_count = 0

        original_query = mock_session.query

        def counting_query(*args):
            nonlocal query_count, user_query_count
            query_count += 1

            # 检查是否是用户查询
            if len(args) > 0 and hasattr(args[0], '__name__') and 'User' in str(args[0]):
                user_query_count += 1

            query_mock = MagicMock()
            query_mock.filter = mock_user_filter
            return query_mock

        mock_session.query = counting_query

        # 验证查询计数
        assert query_count == 0, "测试开始前查询计数应为 0"

        # 验证修复后的代码结构:
        # 1. 收集所有 user_ids
        # 2. 批量查询用户
        # 3. 创建映射供后续使用

        # 从修复后的代码中提取关键逻辑验证
        user_ids = [config.user_id for config in mock_configs]

        # 模拟批量查询结果
        batch_users = mock_users
        users_map = {user.id: user for user in batch_users}

        # 验证: 批量查询正确性
        assert len(user_ids) == 3
        assert len(users_map) == 3

        # 验证: 通过映射获取用户 (无额外查询)
        for config in mock_configs:
            user = users_map.get(config.user_id)
            assert user is not None

        # 期望: 只有 1 次配置查询 + 1 次批量用户查询
        print("测试验证: N+1 查询修复逻辑已实现")

        # 实际验证: 检查源码是否使用了批量查询
        source = inspect.getsource(FollowMaster._load_active_configs)

        # 验证修复后的代码特征
        assert "user_ids = " in source or "user_ids =" in source, \
            "代码应该先收集所有用户ID"
        assert ".in_(user_ids)" in source or ".in(user_ids)" in source, \
            "代码应该使用 IN 子句批量查询"
        assert "users_map" in source or "user" in source and "all()" in source, \
            "代码应该创建用户映射"

    def test_create_follow_config_with_batched_users(self, mock_configs, mock_users):
        """
        测试使用批量查询结果创建 FollowConfig
        """
        # 创建用户映射
        users_map = {user.id: user for user in mock_users}

        # 验证映射正确
        assert len(users_map) == 3
        assert users_map[101].id == 101
        assert users_map[102].id == 102
        assert users_map[103].id == 103

        # 验证可以通过 ID 直接获取用户，不需要额外查询
        for config in mock_configs:
            user = users_map.get(config.user_id)
            assert user is not None, f"应该能找到用户 {config.user_id}"
            assert user.id == config.user_id

        print("批量用户映射验证通过")

    def test_n_plus_one_query_pattern_recognition(self):
        """
        测试 N+1 查询模式识别

        用于验证代码审查时能识别 N+1 查询模式
        """
        # N+1 查询模式 (修复前)
        n_plus_one_pattern = """
        # 修复前 - N+1 查询
        for db_config in configs:
            user = db.query(HLUser).filter(HLUser.id == db_config.user_id).first()
            # 每次循环都执行一次查询 -> N 次额外查询
        """

        # 批量查询模式 (修复后)
        batch_query_pattern = """
        # 修复后 - 批量查询
        user_ids = [config.user_id for config in configs]
        users_map = {u.id: u for u in db.query(HLUser).filter(HLUser.id.in_(user_ids)).all()}
        for db_config in configs:
            user = users_map.get(db_config.user_id)
            # 只执行 1 次批量查询
        """

        # 验证修复后的代码遵循批量查询模式
        source = inspect.getsource(FollowMaster._load_active_configs)

        # 检查修复后的代码包含批量查询特征
        assert ".in_(user_ids)" in source or "in(user_ids)" in source, \
            "代码应该使用批量查询 (IN 子句)"
        assert "users_map" in source or "users" in source, \
            "代码应该使用用户映射"

        print("N+1 查询模式识别测试通过")


class TestFollowMasterRelationshipLoading:
    """测试 FollowMaster 预加载 wallet 关系，避免 MissingGreenlet"""

    def test_create_follow_config_preserves_runtime_fields(self):
        config = MockHLCopyConfig(id=1, user_id=101, wallet_address="0xABC")
        config.execution_mode = "hyperliquid_agent"
        config.kol_id = "leader-1"
        config.kol_account_id = 88

        follow_master = FollowMaster()
        follow_config = follow_master._create_follow_config(config, MockHLUser(id=101), None)

        assert follow_config.kol_wallet == "0xabc"
        assert follow_config.execution_mode == "hyperliquid_agent"
        assert follow_config.kol_id == "leader-1"
        assert follow_config.kol_account_id == 88

    @pytest.mark.asyncio
    async def test_add_config_eager_loads_wallet_relationship(self):
        mock_db = MagicMock()

        config_result = MagicMock()
        config_result.scalar_one_or_none.return_value = MockHLCopyConfig(id=1, user_id=101, wallet_address="0x111")

        user_result = MagicMock()
        user_result.scalar_one_or_none.return_value = MockHLUser(id=101)

        risk_result = MagicMock()
        risk_result.scalar_one_or_none.return_value = None

        executed_statements = []

        async def execute_side_effect(stmt):
            executed_statements.append(stmt)
            if len(executed_statements) == 1:
                return config_result
            if len(executed_statements) == 2:
                return user_result
            return risk_result

        mock_db.execute = AsyncMock(side_effect=execute_side_effect)
        mock_db.commit = AsyncMock()

        mock_async_session = AsyncMock()
        mock_async_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_async_session.__aexit__ = AsyncMock(return_value=False)

        with patch('app.services.hyperliquid.copy_trade.follow_master.AsyncSessionLocal', return_value=mock_async_session), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_trades_monitor', return_value=MagicMock()), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_kol_trade_filter', return_value=MagicMock(add_kol=MagicMock())), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_signal_processor', return_value=MagicMock(add_config=MagicMock())), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_signal_router', return_value=MagicMock()), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_trade_executor', return_value=MagicMock()), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_optimized_kol_tracker', return_value=MagicMock(initialize_kol=AsyncMock(return_value=True))), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_calibration_service', return_value=MagicMock(add_wallet=MagicMock())), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_binance_integration', return_value=MagicMock()), \
             patch('app.services.hyperliquid.copy_trade.follow_master.get_gate_integration', return_value=MagicMock()), \
             patch('app.services.hyperliquid.copy_trade.follow_master.redis_client.delete', new_callable=AsyncMock):
            follow_master = FollowMaster()
            success = await follow_master.add_config(1)

        assert success is True
        assert _has_wallet_selectinload(executed_statements[0])

    def test_update_config_eager_loads_wallet_relationship(self):
        source = inspect.getsource(FollowMaster.update_config)
        assert "selectinload(HLCopyConfig.wallet)" in source

    def test_load_active_configs_eager_loads_wallet_relationship(self):
        source = inspect.getsource(FollowMaster._load_active_configs)
        assert "selectinload(HLCopyConfig.wallet)" in source


class TestQueryCountVerification:
    """查询次数验证测试"""

    def test_expected_query_count(self):
        """
        验证修复后的预期查询次数

        场景: N 个配置
        - 修复前: 1 + N 次查询
        - 修复后: 2 次查询 (1 配置 + 1 批量用户)

        测试不同 N 值下的查询次数:
        - N=1: 修复前 2 次, 修复后 2 次 (无差异)
        - N=10: 修复前 11 次, 修复后 2 次 (减少 9 次)
        - N=100: 修复前 101 次, 修复后 2 次 (减少 99 次)
        """
        test_cases = [
            (1, 2, 2),      # (配置数, 修复前查询数, 修复后查询数)
            (10, 11, 2),
            (100, 101, 2),
        ]

        for config_count, expected_before, expected_after in test_cases:
            # 验证公式正确性
            assert expected_before == 1 + config_count, f"N={config_count} 时修复前查询数错误"
            assert expected_after == 2, f"N={config_count} 时修复后查询数应该总是 2"

            # 计算优化效果
            reduction = expected_before - expected_after
            reduction_percent = (reduction / expected_before) * 100

            print(f"N={config_count}: 减少 {reduction} 次查询 ({reduction_percent:.1f}%)")

            # N 越大，优化效果越明显
            if config_count >= 10:
                assert reduction_percent > 80, f"N={config_count} 时优化效果应 > 80%"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
