"""KOL 搜索 API 单元测试"""
import pytest
import sys

sys.path.insert(0, '.')

from app.api.endpoints.kol import (
    _classify_query_type,
    _get_search_order,
    _merge_and_sort_results,
    KolSearchItem
)


class TestQueryTypeClassification:
    """测试查询类型分类"""

    def test_chinese_query(self):
        """测试中文查询"""
        assert _classify_query_type("交易员") == "chinese"
        assert _classify_query_type("顶级") == "chinese"
        assert _classify_query_type("量化") == "chinese"

    def test_digit_query(self):
        """测试纯数字查询"""
        assert _classify_query_type("1234") == "digit"
        assert _classify_query_type("123456") == "digit"

    def test_letter_query(self):
        """测试纯字母查询"""
        assert _classify_query_type("abcd") == "letter"
        assert _classify_query_type("trader") == "letter"
        assert _classify_query_type("TEST") == "letter"

    def test_mixed_query(self):
        """测试混合查询"""
        assert _classify_query_type("abc123") == "mixed"
        assert _classify_query_type("trader123") == "mixed"
        assert _classify_query_type("123abc") == "mixed"
        # 包含中文应返回 chinese

    def test_empty_query(self):
        """测试空查询"""
        assert _classify_query_type("") == "mixed"
        assert _classify_query_type(None) == "mixed"  # type: ignore


class TestSearchOrder:
    """测试搜索顺序"""

    def test_chinese_search_order(self):
        """测试中文查询的搜索顺序"""
        order = _get_search_order("chinese")
        assert order == ["binance", "gate", "hyperliquid"]

    def test_digit_search_order(self):
        """测试数字查询的搜索顺序"""
        order = _get_search_order("digit")
        assert order == ["hyperliquid", "binance", "gate"]

    def test_letter_search_order(self):
        """测试字母查询的搜索顺序"""
        order = _get_search_order("letter")
        assert order == ["binance", "gate", "hyperliquid"]

    def test_mixed_search_order(self):
        """测试混合查询的搜索顺序"""
        order = _get_search_order("mixed")
        assert order == ["hyperliquid", "binance", "gate"]


class TestMergeAndSortResults:
    """测试结果合并和排序"""

    def test_merge_results_preserves_order(self):
        """测试合并结果保持搜索顺序"""
        binance_results = [
            KolSearchItem(
                platform="binance",
                platform_id="bin1",
                wallet_address="bin1",
                name="Binance Trader"
            )
        ]
        hyperliquid_results = [
            KolSearchItem(
                platform="hyperliquid",
                platform_id="hl1",
                wallet_address="hl1",
                name="HL Trader"
            )
        ]

        results_dict = {
            "hyperliquid": hyperliquid_results,
            "binance": binance_results
        }

        # 搜索顺序为 binance, gate, hyperliquid
        merged = _merge_and_sort_results(
            results_dict,
            ["binance", "gate", "hyperliquid"]
        )

        # binance 结果应该在前面
        assert merged[0].platform == "binance"
        assert merged[1].platform == "hyperliquid"

    def test_merge_results_empty_dict(self):
        """测试空字典"""
        merged = _merge_and_sort_results({}, ["binance", "gate"])
        assert merged == []


class TestKolSearchItem:
    """测试 KOL 搜索结果模型"""

    def test_create_search_item(self):
        """测试创建搜索项"""
        item = KolSearchItem(
            platform="hyperliquid",
            platform_id="0x1234",
            wallet_address="0x1234",
            name="Test Trader",
            avatar_url=None,
            aum=10000.0,
            pnl=500.0,
            pnl_percentage=5.0,
            win_rate=60.0,
            followers=10,
            created_at="2024-01-01T00:00:00"
        )

        assert item.platform == "hyperliquid"
        assert item.platform_id == "0x1234"
        assert item.name == "Test Trader"
        assert item.aum == 10000.0

    def test_search_item_optional_fields(self):
        """测试可选字段"""
        item = KolSearchItem(
            platform="binance",
            platform_id="bin1",
            wallet_address="bin1",
            name="Test"
        )

        assert item.avatar_url is None
        assert item.aum is None
        assert item.pnl is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
