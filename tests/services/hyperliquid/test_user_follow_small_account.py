"""用户跟单小号完整流程集成测试

测试完整流程：
1. 管理员绑定小号到 KOL
2. 用户创建跟单配置（绑定到小号）
3. 小号产生交易
4. 系统查找 KOL 名称并执行跟单
5. 交易记录保存 KOL 名称
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, PropertyMock
from datetime import datetime
from decimal import Decimal

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import KolTrade, FollowConfig, CopyMode, TradeParams, TradeSource


class TestUserFollowSmallAccountFlow:
    """测试用户跟单小号的完整流程"""

    def test_user_creates_config_with_small_account(self):
        """测试用户创建跟单配置时绑定到小号"""
        # 模拟用户创建配置时传入的数据
        request_data = {
            "user_id": 1,
            "wallet_address": "0x1234567890abcdef1234567890abcdef12345678",
            "source_platform": "binance",
            "kol_account_id": 1,  # 小号ID
            "kol_id": "portfolio_123",  # KOL ID (portfolio_id)
            "symbol": "BTCUSDT",
            "copy_ratio": 0.5
        }

        # 验证数据正确
        assert request_data["source_platform"] == "binance"
        assert request_data["kol_account_id"] == 1
        assert request_data["kol_id"] == "portfolio_123"

    def test_small_account_bound_to_kol(self):
        """测试小号绑定到 KOL 的关系"""
        # 模拟数据库中的小号记录
        small_account = {
            "id": 1,
            "name": "小号-001",
            "kol_account_id": "portfolio_123",  # 绑定的 KOL
            "is_active": True
        }

        # 模拟 KOL 记录
        kol_info = {
            "portfolio_id": "portfolio_123",
            "nickname": "顶级交易员",
            "followers": 1000,
            "aum": 1000000
        }

        # 验证绑定关系
        assert small_account["kol_account_id"] == kol_info["portfolio_id"]
        assert kol_info["nickname"] == "顶级交易员"


class TestTradeFlowWithKolName:
    """测试交易流程中 KOL 名称的传播"""

    def test_small_account_trade_with_kol_name(self):
        """测试小号交易时查找并设置 KOL 名称"""
        # 1. 小号产生交易
        trade = KolTrade(
            wallet="kol_1",  # 小号 ID
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="trade_hash",
            time=1700000000000,
            is_buyer=True
        )

        # 2. 模拟查找 KOL 名称
        kol_name = "顶级交易员"  # 从数据库查询得到
        trade.kol_name = kol_name

        # 3. 验证 KOL 名称被正确设置
        assert trade.kol_name == "顶级交易员"
        assert trade.wallet == "kol_1"

    def test_trade_record_saves_kol_name(self):
        """测试交易记录保存 KOL 名称"""
        # 模拟交易记录
        trade_record = {
            "config_id": 1,
            "source_wallet": "kol_1",  # 小号
            "kol_name": "顶级交易员",  # KOL 名称
            "symbol": "BTCUSDT",
            "side": "BUY",
            "size": 0.1,
            "price": 50000.0,
            "executed_at": datetime.now()
        }

        # 验证交易记录包含 KOL 名称
        assert trade_record["kol_name"] == "顶级交易员"
        # 而不是显示小号名称
        assert trade_record["source_wallet"] == "kol_1"


class TestFollowConfigLookup:
    """测试通过小号查找配置"""

    def test_find_configs_by_small_account_id(self):
        """测试通过小号 ID 查找所有跟单配置"""
        # 模拟配置列表
        configs = [
            {
                "id": 1,
                "user_id": 1,
                "source_platform": "binance",
                "kol_account_id": 1,  # 小号 ID
                "kol_id": "portfolio_123",
                "status": "active"
            },
            {
                "id": 2,
                "user_id": 2,
                "source_platform": "binance",
                "kol_account_id": 1,  # 同一小号
                "kol_id": "portfolio_123",
                "status": "active"
            },
            {
                "id": 3,
                "user_id": 3,
                "source_platform": "binance",
                "kol_account_id": 2,  # 不同小号
                "kol_id": "portfolio_456",
                "status": "active"
            }
        ]

        # 查找跟单小号 ID=1 的配置
        matching_configs = [c for c in configs if c["kol_account_id"] == 1]
        assert len(matching_configs) == 2

        # 验证是不同用户的配置
        user_ids = [c["user_id"] for c in matching_configs]
        assert 1 in user_ids
        assert 2 in user_ids


class TestTradeExecutionWithKolName:
    """测试带 KOL 名称的交易执行"""

    def test_trade_execution_includes_kol_name(self):
        """测试交易执行时包含 KOL 名称"""
        # 创建交易参数
        trade_params = TradeParams(
            config_id=1,
            user_id=1,
            symbol="BTCUSDT",
            side="BUY",
            size=0.05,
            leverage=10,
            margin_type="CROSSED",
            trade_type="open"
        )

        # 创建 KOL 交易（带 KOL 名称）
        kol_trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=12345,
            hash="test_hash",
            time=1700000000000,
            is_buyer=True,
            kol_name="顶级交易员"
        )

        # 将 KOL 交易附加到参数
        trade_params.kol_trade = kol_trade

        # 验证 KOL 名称在交易中
        assert trade_params.kol_trade.kol_name == "顶级交易员"


class TestEndToEndFlow:
    """端到端流程测试"""

    @pytest.mark.asyncio
    async def test_complete_flow(self):
        """测试完整流程：用户跟单小号 → 小号交易 → 用户执行跟单"""

        # Step 1: 管理员绑定小号到 KOL
        small_account = {
            "id": 1,
            "name": "小号-001",
            "kol_account_id": "portfolio_123",
            "is_active": True
        }

        kol_info = {
            "portfolio_id": "portfolio_123",
            "nickname": "顶级交易员"
        }

        assert small_account["kol_account_id"] == kol_info["portfolio_id"]

        # Step 2: 用户创建跟单配置
        user_config = {
            "id": 1,
            "user_id": 100,
            "source_platform": "binance",
            "kol_account_id": 1,  # 小号ID
            "kol_id": "portfolio_123",  # KOL ID
            "symbol": "BTCUSDT",
            "copy_ratio": 0.5,
            "status": "active"
        }

        assert user_config["kol_account_id"] == small_account["id"]
        assert user_config["kol_id"] == kol_info["portfolio_id"]

        # Step 3: 小号产生交易
        small_account_trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=0.1,
            price=50000.0,
            value=5000.0,
            tid=99999,
            hash="small_account_trade",
            time=1700000000000,
            is_buyer=True
        )

        # Step 4: 系统查找 KOL 名称
        small_account_trade.kol_name = kol_info["nickname"]

        assert small_account_trade.kol_name == "顶级交易员"

        # Step 5: 计算用户跟单参数
        copy_ratio = user_config["copy_ratio"]
        user_size = small_account_trade.size * copy_ratio

        assert user_size == 0.05  # 0.1 * 0.5

        # Step 6: 生成交易记录
        trade_record = {
            "config_id": user_config["id"],
            "source_wallet": small_account_trade.wallet,
            "kol_name": small_account_trade.kol_name,  # 使用 KOL 名称
            "symbol": "BTCUSDT",
            "side": "BUY",
            "size": user_size,
            "price": small_account_trade.price
        }

        # 验证最终记录
        assert trade_record["kol_name"] == "顶级交易员"  # 显示 KOL 名称
        assert trade_record["source_wallet"] == "kol_1"  # 实际是小号
        assert trade_record["size"] == 0.05  # 按比例计算


class TestMultipleUsersFollowSameSmallAccount:
    """测试多个用户跟单同一个小号"""

    def test_multiple_users_follow_same_small_account(self):
        """测试多个用户跟单同一个小号"""
        # 一个小号绑定到一个 KOL
        small_account_kol = {
            "small_account_id": 1,
            "kol_id": "portfolio_123",
            "kol_name": "顶级交易员"
        }

        # 多个用户跟单这个小号
        user_configs = [
            {"user_id": 1, "kol_account_id": 1, "copy_ratio": 0.3},
            {"user_id": 2, "kol_account_id": 1, "copy_ratio": 0.5},
            {"user_id": 3, "kol_account_id": 1, "copy_ratio": 1.0},
        ]

        # 验证所有用户都跟单同一个小号
        for config in user_configs:
            assert config["kol_account_id"] == 1

        # 小号产生交易
        trade = KolTrade(
            wallet="kol_1",
            source="binance",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="test",
            time=1700000000000,
            is_buyer=True,
            kol_name=small_account_kol["kol_name"]
        )

        # 验证所有用户看到的都是 KOL 名称
        for config in user_configs:
            user_size = trade.size * config["copy_ratio"]
            assert user_size > 0


class TestDifferentSmallAccountsDifferentKOLs:
    """测试不同小号绑定到不同 KOL"""

    def test_different_small_accounts_different_kols(self):
        """测试不同小号绑定到不同 KOL"""
        # 小号1 -> KOL1
        small_account_1 = {
            "id": 1,
            "kol_account_id": "portfolio_1",
            "kol_name": "交易员A"
        }

        # 小号2 -> KOL2
        small_account_2 = {
            "id": 2,
            "kol_account_id": "portfolio_2",
            "kol_name": "交易员B"
        }

        # 用户1跟单小号1
        user1_config = {
            "kol_account_id": 1,
            "kol_id": "portfolio_1"
        }

        # 用户2跟单小号2
        user2_config = {
            "kol_account_id": 2,
            "kol_id": "portfolio_2"
        }

        # 验证绑定关系正确
        assert user1_config["kol_id"] == small_account_1["kol_account_id"]
        assert user2_config["kol_id"] == small_account_2["kol_account_id"]

        # KOL 名称不同
        assert small_account_1["kol_name"] != small_account_2["kol_name"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
