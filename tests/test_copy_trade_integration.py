#!/usr/bin/env python3
"""
跟单系统集成测试

测试场景：
1. Hyperliquid KOL 交易信号 -> 用户跟单
2. Binance KOL 交易信号 -> 用户跟单

交易类型：
- 开多 / 开空
- 加多 / 加空
- 平多 / 平空
- 清仓（全部平掉）

用法：
    PYTHONPATH=. python tests/test_copy_trade_integration.py
"""
import asyncio
import sys
import os
from sqlalchemy import select, text

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.services.hyperliquid.copy_trade.models import KolTrade, TradeSource
from app.services.hyperliquid.copy_trade.follow_master import FollowMaster
from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
from app.core.database import AsyncSessionLocal
from app.core.redis_client import init_redis, close_redis
from app.models.hyperliquid_models import HLCopyConfig, HLCopyPosition


class CopyTradeIntegrationHelper:
    """跟单系统集成测试辅助类"""

    def __init__(self):
        self.results = []

    async def setup(self):
        """初始化测试环境"""
        await init_redis()
        print("✅ Redis 连接成功")

    async def teardown(self):
        """清理测试环境"""
        await close_redis()
        print("✅ Redis 连接已关闭")

    async def get_user_balance(self, user_id: int) -> float:
        """获取用户余额"""
        async with AsyncSessionLocal() as db:
            from app.models.hyperliquid_models import HLUser
            user = await db.get(HLUser, user_id)
            if user:
                return user.demo_balance if user.is_demo else user.binance_balance
        return 0

    async def clear_positions(self, config_ids: list):
        """清理测试持仓（先删除 trades，再删除 positions）"""
        async with AsyncSessionLocal() as db:
            # 先删除关联的 trades
            for config_id in config_ids:
                await db.execute(
                    text("DELETE FROM hl_copy_trades WHERE position_id IN (SELECT id FROM hl_copy_positions WHERE config_id = :config_id)"),
                    {"config_id": config_id}
                )
                # 再删除 positions
                await db.execute(
                    HLCopyPosition.__table__.delete().where(
                        HLCopyPosition.config_id == config_id
                    )
                )
            await db.commit()

    async def test_open_long(self):
        """测试 1: 开多仓 (KOL 买入，用户做多)"""
        print("\n" + "="*60)
        print("测试 1: 开多仓 (KOL 买入 -> 用户做多)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="BTC",
            side="B",  # 买入
            size=0.01,
            price=50000.0,
            value=500.0,
            tid=1001,
            hash="0xtest_open_long",
            time=1700000000000,
            is_buyer=True,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 买入 BTC (做多)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "开多")

    async def test_open_short(self):
        """测试 2: 开空仓 (KOL 卖出，用户做空)"""
        print("\n" + "="*60)
        print("测试 2: 开空仓 (KOL 卖出 -> 用户做空)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="ETH",
            side="A",  # 卖出
            size=0.5,
            price=3000.0,
            value=1500.0,
            tid=1002,
            hash="0xtest_open_short",
            time=1700000001000,
            is_buyer=False,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 卖出 ETH (做空)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "开空")

    async def test_add_long(self):
        """测试 3: 加多仓 (KOL 买入，用户已有做多仓位)"""
        print("\n" + "="*60)
        print("测试 3: 加多仓 (KOL 买入 -> 用户加多)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="BTC",
            side="B",  # 买入
            size=0.02,
            price=51000.0,
            value=1020.0,
            tid=1003,
            hash="0xtest_add_long",
            time=1700000002000,
            is_buyer=True,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 买入 BTC (加多)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "加多")

    async def test_add_short(self):
        """测试 4: 加空仓 (KOL 卖出，用户已有做空仓位)"""
        print("\n" + "="*60)
        print("测试 4: 加空仓 (KOL 卖出 -> 用户加空)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="ETH",
            side="A",  # 卖出
            size=0.3,
            price=3100.0,
            value=930.0,
            tid=1004,
            hash="0xtest_add_short",
            time=1700000003000,
            is_buyer=False,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 卖出 ETH (加空)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "加空")

    async def test_close_long(self):
        """测试 5: 平多仓 (KOL 卖出，用户平多)"""
        print("\n" + "="*60)
        print("测试 5: 平多仓 (KOL 卖出 -> 用户平多)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="BTC",
            side="A",  # 卖出
            size=0.01,
            price=52000.0,
            value=520.0,
            tid=1005,
            hash="0xtest_close_long",
            time=1700000004000,
            is_buyer=False,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 卖出 BTC (平多)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "平多")

    async def test_close_short(self):
        """测试 6: 平空仓 (KOL 买入，用户平空)"""
        print("\n" + "="*60)
        print("测试 6: 平空仓 (KOL 买入 -> 用户平空)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="ETH",
            side="B",  # 买入
            size=0.5,
            price=3200.0,
            value=1600.0,
            tid=1006,
            hash="0xtest_close_short",
            time=1700000005000,
            is_buyer=True,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 买入 ETH (平空)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "平空")

    async def test_close_all_long(self):
        """测试 7: 清多仓 (KOL 卖出全部，用户清空多仓)"""
        print("\n" + "="*60)
        print("测试 7: 清多仓 (KOL 清仓 -> 用户清多)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        # 模拟大额卖出（超过当前持仓）
        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="BTC",
            side="A",  # 卖出
            size=1.0,  # 大于持仓
            price=53000.0,
            value=53000.0,
            tid=1007,
            hash="0xtest_close_all_long",
            time=1700000006000,
            is_buyer=False,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 清仓卖出 BTC (清多)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "清多")

    async def test_close_all_short(self):
        """测试 8: 清空仓 (KOL 买入全部，用户清空空仓)"""
        print("\n" + "="*60)
        print("测试 8: 清空仓 (KOL 清仓 -> 用户清空)")
        print("="*60)

        kol_wallet = "0x421183f04d68d0c2c68e27f07ccf84cd8746b9ef"

        mock_trade = KolTrade(
            wallet=kol_wallet,
            coin="ETH",
            side="B",  # 买入
            size=2.0,  # 大于持仓
            price=3300.0,
            value=6600.0,
            tid=1008,
            hash="0xtest_close_all_short",
            time=1700000007000,
            is_buyer=True,
            source=TradeSource.HYPERLIQUID.value,
        )

        print(f"\n📊 KOL 交易信号: 清仓买入 ETH (清空)")

        return await self._execute_test(mock_trade, [1,2,3,4,5], "清空")

    async def _execute_test(self, mock_trade, config_ids: list, test_name: str):
        """执行测试"""
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select

            # 查询该 KOL 的跟单配置
            result = await db.execute(
                select(HLCopyConfig).where(
                    HLCopyConfig.id.in_(config_ids)
                )
            )
            configs = result.scalars().all()

            if not configs:
                print("❌ 未找到跟单配置")
                return False

            actual_config_ids = {c.id for c in configs}
            print(f"\n📋 使用配置: {actual_config_ids}")

            # 使用 FollowMaster 加载配置
            follow_master = FollowMaster()
            await follow_master._load_active_configs()

            # 处理信号
            trade_params_list = await follow_master._signal_processor.process_signal(
                kol_trade=mock_trade,
                config_ids=actual_config_ids
            )

            if not trade_params_list:
                print("❌ 没有生成交易信号")
                return False

            print(f"📝 生成了 {len(trade_params_list)} 个交易参数")

            # 执行交易
            trade_executor = TradeExecutor()
            results = await trade_executor.execute_batch(trade_params_list)

            success_count = 0
            for result in results:
                if result.success:
                    success_count += 1
                    print(f"\n✅ {test_name}成功!")
                    print(f"   config_id: {result.config_id}")
                    print(f"   订单号: {result.order_id}")
                else:
                    print(f"\n❌ {test_name}失败: {result.error_message}")

            return success_count > 0

    async def test_binance_copy_trade(self):
        """测试 Binance 跟单"""
        print("\n" + "="*60)
        print("测试: Binance KOL 跟单")
        print("="*60)

        kol_account_id = 1
        mock_trade = KolTrade(
            wallet=f"kol_{kol_account_id}",
            coin="BTC",
            side="B",
            size=0.01,
            price=50000.0,
            value=500.0,
            tid=2001,
            hash="0xbinancetest",
            time=1700000000000,
            is_buyer=True,
            source=TradeSource.BINANCE.value,
            binance_account_id=kol_account_id
        )

        print(f"\n📊 Binance KOL 交易信号: 买入 BTC")

        from sqlalchemy import select
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HLCopyConfig).where(
                    HLCopyConfig.source_platform == "binance"
                )
            )
            configs = result.scalars().all()

            if not configs:
                print("⚠️ 未找到 Binance 跟单配置")
                return None

            config_ids = {c.id for c in configs}
            print(f"\n📋 使用配置: {config_ids}")

            follow_master = FollowMaster()
            await follow_master._load_active_configs()

            trade_params_list = await follow_master._signal_processor.process_signal(
                kol_trade=mock_trade,
                config_ids=config_ids
            )

            if not trade_params_list:
                print("❌ 没有生成交易信号")
                return False

            print(f"📝 生成了 {len(trade_params_list)} 个交易参数")

            trade_executor = TradeExecutor()
            results = await trade_executor.execute_batch(trade_params_list)

            for result in results:
                if result.success:
                    print(f"\n✅ Binance 跟单成功!")
                    print(f"   config_id: {result.config_id}")
                    return True
                else:
                    print(f"\n❌ Binance 跟单失败: {result.error_message}")
                    return False

    async def run_all_tests(self):
        """运行所有测试"""
        try:
            await self.setup()

            # 清理之前的测试持仓
            await self.clear_positions([1,2,3,4,5,6])
            print("🧹 已清理测试持仓")

            results = {}

            # 按顺序测试（先开仓，再加减仓，最后平仓）
            results["开多"] = await self.test_open_long()
            await asyncio.sleep(0.5)

            results["开空"] = await self.test_open_short()
            await asyncio.sleep(0.5)

            results["加多"] = await self.test_add_long()
            await asyncio.sleep(0.5)

            results["加空"] = await self.test_add_short()
            await asyncio.sleep(0.5)

            results["平多"] = await self.test_close_long()
            await asyncio.sleep(0.5)

            results["平空"] = await self.test_close_short()
            await asyncio.sleep(0.5)

            results["清多"] = await self.test_close_all_long()
            await asyncio.sleep(0.5)

            results["清空"] = await self.test_close_all_short()

            results["Binance"] = await self.test_binance_copy_trade()

            # 总结
            print("\n" + "="*60)
            print("测试总结")
            print("="*60)

            all_passed = True
            for name, result in results.items():
                if result is True:
                    status = "✅ 通过"
                elif result is False:
                    status = "❌ 失败"
                else:
                    status = "⚠️ 跳过"
                print(f"{name}: {status}")
                if result is False:
                    all_passed = False

            print("\n" + "="*60)
            if all_passed:
                print("🎉 全部测试通过!")
            else:
                print("⚠️ 部分测试失败")
            print("="*60)

        finally:
            await self.teardown()


async def main():
    """主函数"""
    test = TestCopyTradeIntegration()
    await test.run_all_tests()


if __name__ == "__main__":
    asyncio.run(main())
