"""KolTradeFilter 单元测试"""

import sys
import pytest
import asyncio
import time
from unittest.mock import MagicMock, AsyncMock
from typing import Dict, Any

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import KolTrade
from app.services.hyperliquid.copy_trade.kol_trade_filter import (
    KolTradeFilter,
    PendingAggregation,
    DEDUP_CACHE_SIZE,
    DEDUP_CACHE_TTL,
    AGGREGATION_WINDOW_MS,
    MAX_PENDING_KEYS
)


class TestPendingAggregation:
    """测试 PendingAggregation 数据类"""

    def test_empty_aggregation(self):
        """测试空聚合"""
        agg = PendingAggregation()
        assert agg.trades == []
        assert agg.first_time == 0
        assert agg.last_time == 0

    def test_add_trade(self):
        """测试添加交易"""
        agg = PendingAggregation()
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        agg.add(trade)

        assert len(agg.trades) == 1
        assert agg.first_time > 0
        assert agg.last_time > 0

    def test_add_multiple_trades(self):
        """测试添加多笔交易"""
        agg = PendingAggregation()

        for i in range(3):
            trade = KolTrade(
                wallet="0x123",
                coin="BTC",
                side="B",
                size=1.0,
                price=50000.0,
                value=50000.0,
                tid=12345 + i,
                hash=f"0x{i}",
                time=1234567890000 + i,
                is_buyer=True
            )
            agg.add(trade)

        assert len(agg.trades) == 3


class TestKolTradeFilter:
    """测试 KolTradeFilter 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.filter = KolTradeFilter()


    def test_add_kol(self):
        """测试添加 KOL"""
        self.filter.add_kol("0x1234567890abcdef", 1)

        assert self.filter.get_kol_count() == 1
        assert 1 in self.filter.get_config_ids_for_kol("0x1234567890abcdef")

    def test_add_kol_case_insensitive(self):
        """测试添加 KOL - 大小写不敏感"""
        self.filter.add_kol("0x1234567890ABCDEF", 1)
        assert self.filter.get_kol_count() == 1

        # 使用小写访问
        assert 1 in self.filter.get_config_ids_for_kol("0x1234567890abcdef")
        # 使用大写访问
        assert 1 in self.filter.get_config_ids_for_kol("0x1234567890ABCDEF")

    def test_add_kol_multiple_configs(self):
        """测试添加 KOL - 多个配置"""
        self.filter.add_kol("0x123", 1)
        self.filter.add_kol("0x123", 2)
        self.filter.add_kol("0x123", 3)

        assert self.filter.get_kol_count() == 1
        assert self.filter.get_config_ids_for_kol("0x123") == {1, 2, 3}

    def test_remove_kol(self):
        """测试移除 KOL"""
        self.filter.add_kol("0x123", 1)
        self.filter.add_kol("0x123", 2)

        self.filter.remove_kol("0x123", 1)

        assert self.filter.get_kol_count() == 1
        assert 1 not in self.filter.get_config_ids_for_kol("0x123")
        assert 2 in self.filter.get_config_ids_for_kol("0x123")

    def test_remove_kol_last_config(self):
        """测试移除 KOL - 最后一个配置"""
        self.filter.add_kol("0x123", 1)

        self.filter.remove_kol("0x123", 1)

        assert self.filter.get_kol_count() == 0
        assert self.filter.get_config_ids_for_kol("0x123") == set()

    def test_remove_kol_not_exists(self):
        """测试移除不存在的 KOL"""
        self.filter.remove_kol("0x123", 1)  # 不应报错

        assert self.filter.get_kol_count() == 0

    def test_callback(self):
        """测试回调函数"""
        callback_called = []

        async def my_callback(trade, config_ids):
            callback_called.append((trade, config_ids))

        self.filter.add_callback(my_callback)

        assert len(self.filter._callbacks) == 1

        self.filter.remove_callback(my_callback)

        assert len(self.filter._callbacks) == 0

    def test_callback_duplicate_not_added(self):
        """测试回调不重复添加"""
        def my_callback(trade, config_ids):
            pass

        self.filter.add_callback(my_callback)
        self.filter.add_callback(my_callback)

        assert len(self.filter._callbacks) == 1


class TestKolTradeFilterProcess:
    """测试 KolTradeFilter 处理交易"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.filter = KolTradeFilter()

    def _create_trade_data(self, tid: int, users: list, coin: str = "BTC",
                           side: str = "B", size: float = 1.0,
                           price: float = 50000.0) -> Dict[str, Any]:
        """创建测试交易数据"""
        return {
            "tid": tid,
            "coin": coin,
            "side": side,
            "sz": size,
            "px": str(price),  # API 返回字符串
            "time": 1234567890000 + tid,
            "hash": f"0x{tid}",
            "users": users  # [buyer, seller]
        }

    @pytest.mark.asyncio
    async def test_process_trade_no_kol(self):
        """测试处理交易 - 无匹配的 KOL"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0xbuyer", "0xseller"]
        )

        self.filter.add_kol("0xother", 1)

        result = await self.filter.process_trade(trade_data)

        assert result is None

    @pytest.mark.asyncio
    async def test_process_trade_matching_kol(self):
        """测试处理交易 - 匹配 KOL"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0x1234567890abcdef", "0xseller"]  # 0x123 是买方
        )

        self.filter.add_kol("0x1234567890abcdef", 1)

        result = await self.filter.process_trade(trade_data)

        assert result is not None
        assert result.wallet == "0x1234567890abcdef"
        assert result.coin == "BTC"
        assert result.is_buyer is True

    @pytest.mark.asyncio
    async def test_process_trade_kol_is_seller(self):
        """测试处理交易 - KOL 是卖方"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0xbuyer", "0x1234567890abcdef"]  # 0x123 是卖方
        )

        self.filter.add_kol("0x1234567890abcdef", 1)

        result = await self.filter.process_trade(trade_data)

        assert result is not None
        assert result.is_buyer is False

    @pytest.mark.asyncio
    async def test_process_trade_duplicate(self):
        """测试处理交易 - 重复交易"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0x123", "0xseller"]
        )

        self.filter.add_kol("0x123", 1)

        # 第一次处理
        await self.filter.process_trade(trade_data)
        # 第二次处理（重复）
        result = await self.filter.process_trade(trade_data)

        assert result is None
        assert self.filter._duplicates_skipped == 1

    @pytest.mark.asyncio
    async def test_process_trade_empty_users(self):
        """测试处理交易 - 空 users"""
        trade_data = {
            "tid": 12345,
            "coin": "BTC",
            "side": "B",
            "sz": 1.0,
            "px": "50000",
            "users": []
        }

        result = await self.filter.process_trade(trade_data)

        assert result is None

    @pytest.mark.asyncio
    async def test_process_trade_single_user(self):
        """测试处理交易 - 单个用户"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0x123"]  # 只有一个用户
        )

        result = await self.filter.process_trade(trade_data)

        assert result is None

    @pytest.mark.asyncio
    async def test_process_trade_with_callback(self):
        """测试处理交易 - 带回调"""
        trade_data = self._create_trade_data(
            tid=12345,
            users=["0x123", "0xseller"]
        )

        self.filter.add_kol("0x123", 1)
        self.filter.add_kol("0x123", 2)

        callback_results = []

        async def my_callback(trade, config_ids):
            callback_results.append((trade, config_ids))

        self.filter.add_callback(my_callback)

        result = await self.filter.process_trade(trade_data)

        assert result is not None
        assert len(callback_results) == 1
        trade, config_ids = callback_results[0]
        assert config_ids == {1, 2}


class TestDeduplication:
    """测试去重功能"""

    def setup_method(self):
        self.filter = KolTradeFilter()

    def test_is_duplicate(self):
        """测试重复检测"""
        assert self.filter._is_duplicate(12345) is False

        self.filter._mark_processed(12345)

        assert self.filter._is_duplicate(12345) is True

    def test_mark_processed_cache_cleanup(self):
        """测试处理标记和缓存清理 - 只删除过期条目"""
        # 先添加一些旧条目（会被清理）
        old_time = time.time() - DEDUP_CACHE_TTL - 10

        for i in range(100):
            self.filter._processed_tids[i] = old_time

        # 再添加新条目
        for i in range(100, DEDUP_CACHE_SIZE + 150):
            self.filter._mark_processed(i)

        # 旧条目应该被清理，新条目保留
        # 只保留未过期的条目
        current_time = time.time()
        for tid, ts in self.filter._processed_tids.items():
            assert ts >= current_time - DEDUP_CACHE_TTL


class TestStats:
    """测试统计信息"""

    def setup_method(self):
        self.filter = KolTradeFilter()


    def test_clear(self):
        """测试清空过滤器"""
        self.filter.add_kol("0x123", 1)
        self.filter._total_trades_checked = 100
        self.filter._kol_trades_found = 50

        self.filter.clear()

        assert self.filter.get_kol_count() == 0
        assert self.filter._total_trades_checked == 0
        assert self.filter._kol_trades_found == 0


class TestConstants:
    """测试常量"""

    def test_dedup_cache_size(self):
        """测试去重缓存大小"""
        assert DEDUP_CACHE_SIZE == 10000

    def test_dedup_cache_ttl(self):
        """测试去重缓存 TTL"""
        assert DEDUP_CACHE_TTL == 300

    def test_aggregation_window(self):
        """测试聚合窗口"""
        assert AGGREGATION_WINDOW_MS == 500

    def test_max_pending_keys(self):
        """测试最大待处理 key 数"""
        assert MAX_PENDING_KEYS == 1000


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
