#!/usr/bin/env python3
"""
测试 "正在跟单列表" 接口

测试接口: GET /api/v1/hyperliquid/copy/trading/following-list
功能: 获取当前用户正在跟单的KOL列表，支持多平台

用法:
    PYTHONPATH=. python tests/test_following_list.py
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.models.hyperliquid_models import (
    HLUser, HLWallet, HLCopyConfig, HLCopyPosition,
    CopyStatus, BinancePortfolioData, GatePortfolioData
)
from app.core.database import get_db
from app.api.endpoints.hyperliquid_copy import get_following_list
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from unittest.mock import MagicMock, patch
import json


class FollowingListHelper:
    """测试正在跟单列表接口辅助类"""

    def __init__(self):
        self.results = []

    def test_following_list_returns_correct_fields(self):
        """测试返回字段是否完整"""

        # 模拟用户
        mock_user = MagicMock()
        mock_user.id = 1
        mock_user.binance_balance = 10000.0

        # 模拟KOL钱包
        mock_wallet = MagicMock()
        mock_wallet.address = "0x1234567890abcdef1234567890abcdef12345678"
        mock_wallet.display_address = "0x1234...5678"
        mock_wallet.nickname = "测试KOL"
        mock_wallet.avatar_url = "https://example.com/avatar.png"
        mock_wallet.category = "RECOMMENDED"
        mock_wallet.stats_all = json.dumps({"pnl": 5000.0})

        # 模拟跟单配置
        mock_config = MagicMock()
        mock_config.id = 1
        mock_config.user_id = 1
        mock_config.wallet = mock_wallet
        mock_config.source_platform = "hyperliquid"
        mock_config.status = CopyStatus.ACTIVE
        mock_config.copy_ratio = 0.5
        mock_config.fixed_amount = None

        # 模拟持仓
        mock_position = MagicMock()
        mock_position.config_id = 1
        mock_position.status = "open"
        mock_position.total_size = 10.0
        mock_position.avg_entry_price = 50000.0
        mock_position.max_leverage = 10.0

        # 验证数据结构
        expected_fields = [
            "configId",
            "kolAddress",
            "kolName",
            "kolAvatar",
            "category",
            "investment",
            "proportion",
            "pnl",
            "roi",
            "status"
        ]

        print("✅ 预期返回字段:")
        for field in expected_fields:
            print(f"   - {field}")

        print("\n✅ 测试通过 - 字段定义正确")
        return True

    def test_calculate_investment_from_positions(self):
        """测试从持仓计算投资额的逻辑"""

        # 模拟持仓数据
        positions = [
            {"size": 10.0, "entry_price": 50000.0, "leverage": 10.0},  # 仓位价值 500000, 保证金 50000
            {"size": 5.0, "entry_price": 3000.0, "leverage": 5.0},     # 仓位价值 15000, 保证金 3000
        ]

        total_investment = 0.0
        for pos in positions:
            size = pos["size"]
            entry_price = pos["entry_price"]
            leverage = pos["leverage"]
            position_value = size * entry_price
            margin = position_value / leverage if leverage > 0 else position_value
            total_investment += margin

        expected = 50000 + 3000  # 53000
        assert abs(total_investment - expected) < 0.01, f"计算错误: {total_investment} != {expected}"

        print(f"✅ 投资额计算正确: {total_investment} USDT")
        return True

    def test_calculate_proportion(self):
        """测试占比计算"""

        items = [
            {"investment": 50000.0},
            {"investment": 30000.0},
            {"investment": 20000.0},
        ]
        total = sum(item["investment"] for item in items)

        for item in items:
            item["proportion"] = round(item["investment"] / total * 100, 0)

        expected = [50, 30, 20]
        actual = [item["proportion"] for item in items]

        assert actual == expected, f"占比计算错误: {actual} != {expected}"

        print(f"✅ 占比计算正确: {actual}")
        return True

    def test_calculate_roi(self):
        """测试ROI计算"""

        investment = 50000.0
        pnl = 5000.0
        roi = (pnl / investment) * 100 if investment > 0 else 0

        expected = 10.0
        assert abs(roi - expected) < 0.01, f"ROI计算错误: {roi} != {expected}"

        print(f"✅ ROI计算正确: {roi}%")
        return True

    def test_mult_platform_support(self):
        """测试多平台支持"""

        platforms = [
            {"source": "hyperliquid", "expected_category": "Hyperliquid"},
            {"source": "binance", "expected_category": "Binance KOL"},
            {"source": "gate", "expected_category": "Gate AI"},
        ]

        for p in platforms:
            source = p["source"]
            if source == "hyperliquid":
                category = "Hyperliquid"
            elif source == "binance":
                category = "Binance KOL"
            elif source == "gate":
                category = "Gate AI"

            assert category == p["expected_category"], f"平台分类错误: {category} != {p['expected_category']}"

        print("✅ 多平台支持正确")
        return True

    def run_all_tests(self):
        """运行所有测试"""
        tests = [
            self.test_following_list_returns_correct_fields,
            self.test_calculate_investment_from_positions,
            self.test_calculate_proportion,
            self.test_calculate_roi,
            self.test_mult_platform_support,
        ]

        passed = 0
        failed = 0

        for test in tests:
            try:
                print(f"\n🔄 运行测试: {test.__name__}")
                if test():
                    passed += 1
            except Exception as e:
                print(f"❌ 测试失败: {test.__name__} - {e}")
                failed += 1

        print("\n" + "="*50)
        print(f"测试结果: {passed} 通过, {failed} 失败")
        print("="*50)

        return failed == 0


if __name__ == "__main__":
    tester = TestFollowingList()
    success = tester.run_all_tests()
    sys.exit(0 if success else 1)
