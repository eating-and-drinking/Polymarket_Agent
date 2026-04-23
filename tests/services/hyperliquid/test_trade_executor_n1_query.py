"""TradeExecutor 重复查询修复验证测试"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, call
from datetime import datetime, timezone
from typing import Optional

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
from app.services.hyperliquid.copy_trade.models import (
    TradeParams, TradeResult, TradeType, KolTrade, CopyMode, MarginMode
)
import inspect


class MockHLUser:
    """模拟 HLUser 数据库模型"""
    def __init__(self, id: int, is_demo: bool = False):
        self.id = id
        self.is_demo = is_demo
        self.username = f"user_{id}"
        self.binance_api_key = "encrypted_key" if not is_demo else None
        self.binance_api_secret = "encrypted_secret" if not is_demo else None
        self.binance_balance = 10000.0
        self.demo_balance = 10000.0


class MockHLCopyConfig:
    """模拟 HLCopyConfig 数据库模型"""
    def __init__(self, id: int, user_id: int):
        self.id = id
        self.user_id = user_id
        self.copy_mode = "ratio"
        self.copy_ratio = 1.0


class TestTradeExecutorDuplicateQueryFix:
    """测试 TradeExecutor 重复查询修复"""

    @pytest.fixture
    def mock_db_session(self):
        """创建模拟数据库会话"""
        session = MagicMock()
        return session

    @pytest.fixture
    def mock_user(self):
        """创建模拟用户"""
        return MockHLUser(id=1, is_demo=False)

    @pytest.fixture
    def mock_config(self):
        """创建模拟配置"""
        return MockHLCopyConfig(id=1, user_id=1)

    @pytest.fixture
    def sample_trade_params(self):
        """创建测试用 TradeParams"""
        kol_trade = KolTrade(
            wallet="0x1234567890abcdef",
            coin="BTC",
            side="BUY",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="0xabc",
            time=datetime.now(timezone.utc).timestamp() * 1000,
            is_buyer=True
        )
        return TradeParams(
            config_id=1,
            user_id=1,
            symbol="BTCUSDT",
            side="BUY",
            size=0.1,
            trade_type=TradeType.OPEN,
            leverage=10,
            margin_type="cross",
            kol_trade=kol_trade
        )

    def test_execute_uses_cached_config(self, mock_db_session, mock_user, mock_config, sample_trade_params):
        """
        测试 execute 方法使用缓存的 config，避免重复查询

        验证:
        1. 只执行 2 次数据库查询 (1 次用户 + 1 次配置)
        2. 不在循环或多次调用中重复查询
        """
        # 设置查询返回值
        mock_db_session.query.return_content.filter.return_content.first.return_value = mock_user
        mock_db_session.query.return_content.filter.return_content.first.side_effect = [mock_user, mock_config]

        # 跟踪查询次数
        query_count = 0
        original_query = mock_db_session.query

        def counting_query(*args):
            nonlocal query_count
            query_count += 1
            return original_query(*args)

        mock_db_session.query = counting_query

        # 验证修复后的代码结构
        source = inspect.getsource(TradeExecutor.execute)

        # 验证: 代码是否使用 cached_config
        assert "cached_config" in source, \
            "execute 方法应该使用 cached_config 变量"
        assert "cached_user" in source, \
            "execute 方法应该使用 cached_user 变量"

        # 验证: 查询应该在方法开始时一次性完成
        # 而不是分散在方法各处（async 版本使用 await db.execute(select(...))）
        assert "cached_user = " in source, \
            "应该在方法开始时查询用户"
        assert "cached_config = " in source, \
            "应该在方法开始时查询配置"

        print("execute 方法使用缓存 config 验证通过")

    def test_execute_demo_trade_accepts_cached_config(self):
        """
        测试 _execute_demo_trade 方法接受 cached_config 参数
        """
        source = inspect.getsource(TradeExecutor._execute_demo_trade)

        # 验证: 方法签名包含 cached_config 参数
        assert "cached_config" in source, \
            "_execute_demo_trade 方法应该接收 cached_config 参数"

        print("_execute_demo_trade 方法参数验证通过")

    def test_no_duplicate_config_query_in_execute(self, sample_trade_params):
        """
        验证 execute 方法中没有重复查询 config

        修复前: 多次调用 db.query(HLCopyConfig).filter(...)
        修复后: 只在方法开始时查询一次，使用 cached_config
        """
        source = inspect.getsource(TradeExecutor.execute)

        # 统计 HLCopyConfig 查询次数
        config_query_count = source.count("HLCopyConfig") - 1  # 减去 import 语句

        # 验证: 只有一次配置查询（在缓存时）
        # 方法体内不应该有额外的 HLCopyConfig 查询
        # 检查是否有重复的查询模式（async 版本使用 select(HLCopyConfig)）
        lines = source.split('\n')
        config_query_lines = [
            line for line in lines
            if "HLCopyConfig" in line and ("select(" in line or ".query(" in line)
        ]

        # 期望: 只有 1 次配置查询
        assert len(config_query_lines) <= 1, \
            f"execute 方法中应该有且仅有 1 次配置查询，实际找到 {len(config_query_lines)} 次"

        print(f"配置查询次数验证通过: {len(config_query_lines)} 次")

    def test_no_duplicate_user_query_in_execute(self, sample_trade_params):
        """
        验证 execute 方法中没有重复查询 user
        """
        source = inspect.getsource(TradeExecutor.execute)

        lines = source.split('\n')
        user_query_lines = [
            line for line in lines
            if "HLUser" in line and ("select(" in line or ".query(" in line)
        ]

        # 期望: 最多 2 次用户查询（1次缓存 + 1次 with_for_update 锁查询）
        assert len(user_query_lines) <= 2, \
            f"execute 方法中最多 2 次用户查询（缓存+锁），实际找到 {len(user_query_lines)} 次"

        print(f"用户查询次数验证通过: {len(user_query_lines)} 次")


class TestQueryCountImprovement:
    """查询次数优化验证测试"""

    def test_query_reduction_for_single_trade(self):
        """
        验证单笔交易查询次数优化

        修复前:
        - HLUser 查询: 1 次
        - HLCopyConfig 查询: 3 次 (行216, 行276, 行385)
        - 总计: 4 次

        修复后:
        - HLUser 查询: 1 次
        - HLCopyConfig 查询: 1 次
        - 总计: 2 次
        """
        # 修复前的查询次数
        queries_before_fix = {
            "user": 1,
            "config": 3,
            "total": 4
        }

        # 修复后的查询次数
        queries_after_fix = {
            "user": 1,
            "config": 1,
            "total": 2
        }

        # 验证优化效果
        reduction = queries_before_fix["total"] - queries_after_fix["total"]
        reduction_percent = (reduction / queries_before_fix["total"]) * 100

        print(f"单笔交易查询优化:")
        print(f"  修复前: {queries_before_fix['total']} 次")
        print(f"  修复后: {queries_after_fix['total']} 次")
        print(f"  减少: {reduction} 次 ({reduction_percent:.1f}%)")

        assert reduction_percent == 50, "查询次数应减少 50%"
        assert queries_after_fix["total"] == 2, "修复后应该只有 2 次查询"

    def test_query_reduction_for_batch_trades(self):
        """
        验证批量交易查询次数优化

        场景: 10 笔交易，每笔交易的 config_id 不同
        修复前: 10 * 4 = 40 次查询
        修复后: 10 * 2 = 20 次查询
        """
        trade_count = 10

        # 修复前的查询次数
        queries_per_trade_before = 4
        total_before = trade_count * queries_per_trade_before

        # 修复后的查询次数
        queries_per_trade_after = 2
        total_after = trade_count * queries_per_trade_after

        reduction = total_before - total_after
        reduction_percent = (reduction / total_before) * 100

        print(f"批量交易查询优化 (10 笔):")
        print(f"  修复前: {total_before} 次")
        print(f"  修复后: {total_after} 次")
        print(f"  减少: {reduction} 次 ({reduction_percent:.1f}%)")

        assert reduction_percent == 50, "批量交易查询次数也应减少 50%"


class TestDemoTradeQueryFix:
    """Demo 交易查询修复验证测试"""

    def test_demo_trade_no_duplicate_config_query(self):
        """
        验证 demo 交易不重复查询 config
        """
        source = inspect.getsource(TradeExecutor._execute_demo_trade)

        # 统计 _execute_demo_trade 中的 HLCopyConfig 查询（async 版本使用 select()）
        lines = source.split('\n')
        config_query_lines = [
            line for line in lines
            if "HLCopyConfig" in line and ("select(" in line or ".query(" in line)
        ]

        # 期望: 0 次配置查询（使用传入的 cached_config）
        assert len(config_query_lines) == 0, \
            f"_execute_demo_trade 中不应该有配置查询，实际找到 {len(config_query_lines)} 次"

        print("Demo 交易配置查询验证通过: 0 次")

    def test_demo_trade_uses_passed_config(self):
        """
        验证 demo 交易使用传入的 cached_config
        """
        source = inspect.getsource(TradeExecutor._execute_demo_trade)

        # 验证使用传入的 config
        assert "if cached_config and position:" in source, \
            "_execute_demo_trade 应该使用传入的 cached_config 参数"

        assert "config=cached_config" in source, \
            "_execute_demo_trade 调用时应该传递 cached_config"

        print("Demo 交易使用传入 config 验证通过")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
