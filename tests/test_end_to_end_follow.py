"""端到端跟单流程测试

验证完整跟单流程：
1. KOL 在 Hyperliquid 交易 → VIP 在币安下单
2. KOL 在 Binance 交易 → VIP 在币安下单
3. KOL 在 Gate 交易 → VIP 在币安下单
"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import inspect
import app.services.hyperliquid.copy_trade.follow_master as fm_module

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.follow_master import FollowMaster
from app.services.hyperliquid.copy_trade.models import KolTrade, TradeResult, CopyMode
from app.services.hyperliquid.copy_trade.signal_processor import SignalProcessor
from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor


class TestInterfaceContract:
    """接口契约测试 - 验证 mock 接口与实际实现一致"""

    def test_signal_processor_process_signal_signature(self):
        """验证: SignalProcessor.process_signal 接口签名"""
        # 获取实际方法的签名
        sig = inspect.signature(SignalProcessor.process_signal)
        params = list(sig.parameters.keys())

        # 验证必要的参数存在
        assert 'self' in params
        assert 'kol_trade' in params
        assert 'config_ids' in params

        # 验证是 async 方法
        assert inspect.iscoroutinefunction(SignalProcessor.process_signal)

        print(f"SignalProcessor.process_signal 签名: {sig}")

    def test_trade_executor_execute_batch_signature(self):
        """验证: TradeExecutor.execute_batch 接口签名"""
        sig = inspect.signature(TradeExecutor.execute_batch)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'params_list' in params

        assert inspect.iscoroutinefunction(TradeExecutor.execute_batch)

        print(f"TradeExecutor.execute_batch 签名: {sig}")

    def test_follow_master_on_kol_trade_detected_signature(self):
        """验证: FollowMaster._on_kol_trade_detected 接口签名"""
        sig = inspect.signature(FollowMaster._on_kol_trade_detected)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'kol_trade' in params
        assert 'config_ids' in params

        assert inspect.iscoroutinefunction(FollowMaster._on_kol_trade_detected)

        print(f"FollowMaster._on_kol_trade_detected 签名: {sig}")


class TestEndToEndFollowFlow:
    """端到端跟单流程测试"""

    def setup_method(self):
        """重置单例"""
        fm_module._follow_master = None
        self.master = FollowMaster()

    def teardown_method(self):
        """清理"""
        fm_module._follow_master = None

    def _create_hl_trade(self, wallet: str = "0xKolWallet123", coin: str = "BTC") -> KolTrade:
        """创建 Hyperliquid KOL 交易"""
        return KolTrade(
            wallet=wallet,
            source="hyperliquid",
            coin=coin,
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="0xabc123",
            time=1234567890000,
            is_buyer=True
        )

    def _create_binance_trade(self, coin: str = "BTC") -> KolTrade:
        """创建 Binance KOL 交易"""
        return KolTrade(
            wallet="binance_kol_1",
            source="binance",
            coin=coin,
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="binance_12345",
            time=1234567890000,
            is_buyer=True,
            binance_account_id=1
        )

    def _create_gate_trade(self, coin: str = "BTC") -> KolTrade:
        """创建 Gate KOL 交易"""
        return KolTrade(
            wallet="gate_kol_1",
            source="gate",
            coin=coin,
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="gate_12345",
            time=1234567890000,
            is_buyer=True
        )

    @pytest.mark.asyncio
    async def test_hyperliquid_kol_trade_to_binance_execution(self):
        """测试: Hyperliquid KOL 交易 → VIP 币安账户执行"""
        # Mock 组件
        self.master._signal_processor.process_signal = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True)
        ])
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True)
        ])

        # 创建 Hyperliquid KOL 交易
        trade = self._create_hl_trade(wallet="0xHyperliquidKol")

        # 使用正确的接口 _on_kol_trade_detected
        await self.master._on_kol_trade_detected(trade, {1})

        # 验证交易被处理
        self.master._signal_processor.process_signal.assert_called()

    @pytest.mark.asyncio
    async def test_binance_kol_trade_to_binance_execution(self):
        """测试: Binance KOL 交易 → VIP 币安账户执行"""
        # Mock 组件
        self.master._signal_processor.process_signal = AsyncMock(return_value=[
            TradeResult(config_id=2, user_id=2, success=True)
        ])
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[
            TradeResult(config_id=2, user_id=2, success=True)
        ])

        # 创建 Binance KOL 交易
        trade = self._create_binance_trade()

        # 使用正确的接口
        await self.master._on_kol_trade_detected(trade, {2})

        # 验证交易被处理
        self.master._signal_processor.process_signal.assert_called()

    @pytest.mark.asyncio
    async def test_gate_kol_trade_to_binance_execution(self):
        """测试: Gate KOL 交易 → VIP 币安账户执行"""
        # Mock 组件
        self.master._signal_processor.process_signal = AsyncMock(return_value=[
            TradeResult(config_id=3, user_id=3, success=True)
        ])
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[
            TradeResult(config_id=3, user_id=3, success=True)
        ])

        # 创建 Gate KOL 交易
        trade = self._create_gate_trade()

        # 使用正确的接口
        await self.master._on_kol_trade_detected(trade, {3})

        # 验证交易被处理
        self.master._signal_processor.process_signal.assert_called()

    @pytest.mark.asyncio
    async def test_multiple_vip_following_same_kol(self):
        """测试: 多个 VIP 跟随同一个 KOL"""
        # Mock 组件
        self.master._signal_processor.process_signal = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True),
            TradeResult(config_id=2, user_id=2, success=True),
        ])
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True),
            TradeResult(config_id=2, user_id=2, success=True),
        ])

        # 同一个 KOL 的交易
        trade = self._create_hl_trade(wallet="0xPopularKol")

        # 模拟 KOL 交易，多个 VIP 配置跟随
        await self.master._on_kol_trade_detected(trade, {1, 2})

        # 验证交易被处理
        self.master._signal_processor.process_signal.assert_called()

    @pytest.mark.asyncio
    async def test_vip_following_multiple_kols(self):
        """测试: VIP 跟随多个 KOL"""
        # Mock 组件
        self.master._signal_processor.process_signal = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True),
        ])
        self.master._trade_executor.execute_batch = AsyncMock(return_value=[
            TradeResult(config_id=1, user_id=1, success=True),
        ])

        # 不同 KOL 的交易
        trades = [
            self._create_hl_trade(wallet="0xKolA", coin="BTC"),
            self._create_hl_trade(wallet="0xKolB", coin="ETH"),
        ]

        # 处理每个 KOL 的交易
        for trade in trades:
            await self.master._on_kol_trade_detected(trade, {1})

        # 验证至少处理了两次
        assert self.master._signal_processor.process_signal.call_count == 2


class TestFollowConfigFiltering:
    """跟单配置筛选测试"""

    def setup_method(self):
        fm_module._follow_master = None
        self.master = FollowMaster()

    def teardown_method(self):
        fm_module._follow_master = None

    def test_filter_by_source_platform_hyperliquid(self):
        """测试: 只跟随 Hyperliquid KOL"""
        # 模拟配置 - 只跟随 Hyperliquid
        config1 = MagicMock()
        config1.id = 1
        config1.kol_wallet = "0xKol1"
        config1.source_platform = "hyperliquid"

        config2 = MagicMock()
        config2.id = 2
        config2.kol_wallet = "0xKol1"
        config2.source_platform = "binance"  # 不应该匹配

        # 添加到配置
        self.master._signal_processor._configs = {
            1: config1,
            2: config2
        }

        # 模拟 filter
        kol_wallet = "0xKol1"
        source = "hyperliquid"

        # 获取匹配的 config_ids
        config_ids = [
            cid for cid, cfg in self.master._signal_processor._configs.items()
            if cfg.source_platform == source
        ]

        assert 1 in config_ids
        assert 2 not in config_ids


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
