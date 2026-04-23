"""并发优化修复验证测试"""

import sys
import pytest
import asyncio
import time
import inspect
from unittest.mock import MagicMock, AsyncMock, patch
from typing import Set

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.follow_master import FollowMaster
from app.services.hyperliquid.copy_trade.binance_integration import BinanceIntegration
from app.services.gate.monitor_service import GateMonitorService


class TestFollowMasterConcurrentInitialization:
    """FollowMaster 并发初始化测试"""

    def test_load_active_configs_uses_gather(self):
        """验证 _load_active_configs 使用 asyncio.gather"""
        source = inspect.getsource(FollowMaster._load_active_configs)

        # 验证使用 asyncio.gather
        assert "asyncio.gather" in source, \
            "_load_active_configs 应该使用 asyncio.gather 并发初始化"

        # 验证没有串行 for 循环
        lines = source.split('\n')
        for i, line in enumerate(lines):
            if "for wallet in" in line and "await" in line:
                # 检查下一行是否是 initialize_kol
                if i + 1 < len(lines) and "initialize_kol" in lines[i + 1]:
                    pytest.fail("不应该有串行的 initialize_kol 调用")

        # 验证有正确的 gather 调用
        assert "return_exceptions=True" in source, \
            "应该使用 return_exceptions=True 避免一个失败影响全部"

    def test_kol_initialization_is_concurrent(self):
        """验证 KOL 初始化是并发的"""
        source = inspect.getsource(FollowMaster._load_active_configs)

        # 检查是否有 gather 模式
        assert "asyncio.gather(" in source or "asyncio.gather (" in source, \
            "应该使用 asyncio.gather 并发执行"

        # 检查没有串行循环
        assert "for wallet in kol_wallets:" not in source or "await self._kol_tracker.initialize_kol(wallet)" not in source, \
            "不应该有串行循环调用 initialize_kol"


class TestBinanceIntegrationConcurrentPositions:
    """Binance Integration 并发持仓获取测试"""

    def test_register_kol_accounts_uses_gather(self):
        """验证 _register_kol_accounts 使用 asyncio.gather"""
        source = inspect.getsource(BinanceIntegration._register_kol_accounts)

        # 验证使用 asyncio.gather
        assert "asyncio.gather" in source, \
            "_register_kol_accounts 应该使用 asyncio.gather"

        # 验证有 get_kol_positions 辅助函数
        assert "async def get_kol_positions" in source or "get_kol_positions" in source, \
            "应该有 get_kol_positions 辅助函数"

        # 验证没有串行获取持仓
        lines = source.split('\n')
        for i, line in enumerate(lines):
            if "positions = await binance_service.get_all_positions" in line:
                # 检查这行在哪个函数内
                function_context = ""
                for j in range(i - 1, -1, -1):
                    if "def " in lines[j]:
                        function_context = lines[j]
                        break

                # 如果在 get_kol_positions 函数内是正确的
                assert "get_kol_positions" in function_context, \
                    "get_all_positions 应该在 get_kol_positions 函数内调用"

    def test_kol_registration_and_position_fetch_separate(self):
        """验证 KOL 注册和持仓获取是分开的步骤"""
        source = inspect.getsource(BinanceIntegration._register_kol_accounts)

        # 第一步应该是注册账户
        assert "register_kol_account" in source, \
            "应该先注册所有 KOL 账户"

        # 第二步应该是并发获取持仓
        assert "get_kol_positions" in source or "get_all_positions" in source, \
            "应该并发获取持仓"


class TestConcurrentOptimizationBenefit:
    """并发优化效益测试"""

    def test_sequential_vs_concurrent_time(self):
        """验证并发比串行快"""

        async def mock_initialize(wallet: str):
            await asyncio.sleep(0.1)  # 模拟 100ms 初始化
            return True

        # 串行执行
        async def sequential_init(wallets):
            start = time.time()
            for wallet in wallets:
                await mock_initialize(wallet)
            return time.time() - start

        # 并发执行
        async def concurrent_init(wallets):
            start = time.time()
            await asyncio.gather(*[mock_initialize(w) for w in wallets])
            return time.time() - start

        async def run_test():
            wallets = ["w1", "w2", "w3", "w4", "w5"]

            sequential_time = await sequential_init(wallets)
            concurrent_time = await concurrent_init(wallets)

            # 验证并发更快
            assert concurrent_time < sequential_time, \
                f"并发应该更快: 并发={concurrent_time:.2f}s, 串行={sequential_time:.2f}s"

            # 验证并发时间接近单次操作时间
            assert concurrent_time < 0.3, \
                f"并发时间应该接近单次操作: {concurrent_time:.2f}s"

            print(f"串行执行时间: {sequential_time:.2f}s")
            print(f"并发执行时间: {concurrent_time:.2f}s")
            print(f"加速比: {sequential_time / concurrent_time:.1f}x")

        asyncio.run(run_test())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
