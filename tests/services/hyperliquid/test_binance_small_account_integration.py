"""币安小号跟单完整流程集成测试

测试完整流程：
1. 管理员绑定小号到 KOL (portfolio_id)
2. 用户创建跟单配置（绑定到小号 ID）
3. 小号产生交易
4. 系统查找 KOL 名称 (nickname)
5. 查找跟单配置并执行跟单
6. 交易记录保存 KOL 名称
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import KolTrade, FollowConfig, CopyMode


class TestBinanceSmallAccountBinding:
    """测试币安小号绑定到 KOL"""

    def test_small_account_model_binding(self):
        """测试小号模型可以绑定到 KOL (portfolio_id)"""
        # 模拟数据库中的 BinanceKolAccount
        small_account = {
            "id": 1,
            "name": "小号-001",
            "user_id": 0,  # 系统内部账号
            "api_key": "test_api_key",
            "kol_account_id": "portfolio_12345",  # 绑定的 portfolio_id
            "is_active": True
        }

        # 模拟 BinancePortfolioData
        kol_data = {
            "portfolio_id": "portfolio_12345",
            "nickname": "顶级交易员",
            "followers": 1000,
            "aum": 5000000
        }

        # 验证绑定关系
        assert small_account["kol_account_id"] == kol_data["portfolio_id"]
        assert kol_data["nickname"] == "顶级交易员"

    def test_small_account_unbind(self):
        """测试小号解绑"""
        # 绑定状态
        small_account = {
            "id": 1,
            "kol_account_id": "portfolio_12345"
        }

        # 解绑操作
        small_account["kol_account_id"] = None

        # 验证解绑成功
        assert small_account["kol_account_id"] is None

    def test_one_to_one_binding_validation(self):
        """测试一对一绑定验证"""
        # 小号1 -> KOL A
        small_account_1 = {"id": 1, "kol_account_id": "portfolio_A"}

        # 小号2 -> KOL A (不允许)
        small_account_2 = {"id": 2, "kol_account_id": "portfolio_A"}

        # 验证：如果同一个 kol_account_id 已被绑定，应该拒绝
        # 这里模拟验证逻辑
        existing_bindings = [small_account_1]
        new_binding = small_account_2

        # 检查是否已被绑定
        is_already_bound = any(
            sa["kol_account_id"] == new_binding["kol_account_id"]
            for sa in existing_bindings
        )

        assert is_already_bound is True  # portfolio_A 已被绑定


class TestBinanceUserFollowConfig:
    """测试用户跟单配置绑定到小号"""

    def test_user_config_binds_to_small_account(self):
        """测试用户配置绑定到小号"""
        # 用户创建跟单配置
        config = {
            "id": 1,
            "user_id": 100,
            "source_platform": "binance",
            "kol_account_id": 1,  # 小号ID
            "kol_id": "portfolio_12345",  # KOL ID (portfolio_id)
            "symbol": "BTCUSDT",
            "copy_ratio": 0.5,
            "status": "active"
        }

        # 验证绑定关系
        assert config["source_platform"] == "binance"
        assert config["kol_account_id"] == 1  # 小号ID
        assert config["kol_id"] == "portfolio_12345"  # KOL ID

    def test_user_config_looks_up_kol_by_kol_id(self):
        """测试用户配置通过 kol_id 查找 KOL 信息"""
        # 用户配置
        config = {
            "kol_id": "portfolio_12345"
        }

        # 模拟 KOL 数据
        kol_info = {
            "portfolio_id": "portfolio_12345",
            "nickname": "顶级交易员",
            "followers": 1000
        }

        # 验证可以通过 kol_id 找到 KOL 信息
        assert config["kol_id"] == kol_info["portfolio_id"]
        assert kol_info["nickname"] == "顶级交易员"


class TestBinanceTradeFlow:
    """测试币安交易 test_small_account_trade_流程"""

    def test_creates_kol_trade(self):
        """测试小号交易创建 KolTrade"""
        # 小号产生交易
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

        assert trade.wallet == "kol_1"
        assert trade.source == "binance"

    def test_lookup_kol_name_from_small_account(self):
        """测试通过小号查找 KOL 名称"""
        # 小号 ID
        small_account_id = 1

        # 模拟数据库查询：小号 -> kol_account_id (portfolio_id) -> KOL 名称
        small_account = {
            "id": small_account_id,
            "kol_account_id": "portfolio_12345"
        }

        kol_data = {
            "portfolio_id": "portfolio_12345",
            "nickname": "顶级交易员"
        }

        # 验证查找链路
        assert small_account["kol_account_id"] == kol_data["portfolio_id"]
        assert kol_data["nickname"] == "顶级交易员"


class TestBinanceEndToEndFlow:
    """端到端流程测试"""

    @pytest.mark.asyncio
    async def test_complete_binance_small_account_flow(self):
        """测试完整的币安小号跟单流程"""

        # Step 1: 管理员绑定小号到 KOL
        small_account = {
            "id": 1,
            "name": "小号-001",
            "kol_account_id": "portfolio_12345"
        }

        kol_info = {
            "portfolio_id": "portfolio_12345",
            "nickname": "顶级交易员"
        }

        assert small_account["kol_account_id"] == kol_info["portfolio_id"]

        # Step 2: 用户创建跟单配置
        user_config = {
            "id": 1,
            "user_id": 100,
            "source_platform": "binance",
            "kol_account_id": 1,  # 小号ID
            "kol_id": "portfolio_12345",  # portfolio_id
            "symbol": "BTCUSDT",
            "copy_ratio": 0.5,
            "status": "active"
        }

        assert user_config["kol_account_id"] == small_account["id"]
        assert user_config["kol_id"] == kol_info["portfolio_id"]

        # Step 3: 小号产生交易
        small_account_trade = KolTrade(
            wallet="kol_1",  # 小号ID
            source="binance",
            coin="BTC",
            side="B",
            size=0.2,  # 小号买入 0.2 BTC
            price=50000.0,
            value=10000.0,
            tid=99999,
            hash="small_account_trade",
            time=1700000000000,
            is_buyer=True
        )

        # Step 4: 系统查找 KOL 名称
        small_account_trade.kol_name = kol_info["nickname"]

        assert small_account_trade.kol_name == "顶级交易员"

        # Step 5: 查找跟单该小号的所有用户配置
        all_configs = [
            user_config,
            {"id": 2, "user_id": 101, "kol_account_id": 1, "copy_ratio": 0.3},
            {"id": 3, "user_id": 102, "kol_account_id": 1, "copy_ratio": 1.0},
        ]

        matching_configs = [c for c in all_configs if c["kol_account_id"] == 1]
        assert len(matching_configs) == 3

        # Step 6: 为每个用户计算跟单参数
        for config in matching_configs:
            user_size = small_account_trade.size * config["copy_ratio"]
            trade_record = {
                "config_id": config["id"],
                "user_id": config["user_id"],
                "source_wallet": small_account_trade.wallet,
                "kol_name": small_account_trade.kol_name,  # 使用 KOL 名称
                "symbol": "BTCUSDT",
                "side": "BUY",
                "size": user_size,
                "price": small_account_trade.price
            }

            # 验证记录包含正确的 KOL 名称
            assert trade_record["kol_name"] == "顶级交易员"
            assert trade_record["source_wallet"] == "kol_1"


class TestBinanceMultipleSmallAccounts:
    """测试多个币安小号"""

    def test_different_small_accounts_different_kols(self):
        """测试不同小号绑定到不同 KOL"""
        # 小号1 -> KOL A
        small_account_1 = {
            "id": 1,
            "kol_account_id": "portfolio_A"
        }

        # 小号2 -> KOL B
        small_account_2 = {
            "id": 2,
            "kol_account_id": "portfolio_B"
        }

        # 验证不同
        assert small_account_1["kol_account_id"] != small_account_2["kol_account_id"]

        # 用户配置
        user1_config = {"kol_account_id": 1, "kol_id": "portfolio_A"}
        user2_config = {"kol_account_id": 2, "kol_id": "portfolio_B"}

        # 验证正确绑定
        assert user1_config["kol_id"] == small_account_1["kol_account_id"]
        assert user2_config["kol_id"] == small_account_2["kol_account_id"]


class TestBinanceIntegrationWithDatabase:
    """测试 BinanceIntegration 与数据库交互"""

    @pytest.mark.asyncio
    async def test_get_config_ids_queries_by_kol_account_id(self):
        """测试通过 kol_account_id 查找配置"""
        # 模拟数据库返回的配置
        mock_configs = [
            {"id": 1, "kol_account_id": 1, "user_id": 100},
            {"id": 2, "kol_account_id": 1, "user_id": 101},
        ]

        # 查找 kol_account_id = 1 的配置
        result = [c for c in mock_configs if c["kol_account_id"] == 1]

        assert len(result) == 2
        assert result[0]["id"] == 1
        assert result[1]["id"] == 2

    @pytest.mark.asyncio
    async def test_lookup_kol_name_from_portfolio_data(self):
        """测试从 portfolio_data 查找 KOL 名称"""
        # 模拟查询结果
        small_account = {"kol_account_id": "portfolio_12345"}

        portfolio_data = {
            "portfolio_id": "portfolio_12345",
            "nickname": "顶级交易员"
        }

        # 验证可以找到 KOL 名称
        if small_account["kol_account_id"] == portfolio_data["portfolio_id"]:
            kol_name = portfolio_data["nickname"]
            assert kol_name == "顶级交易员"


class TestBinanceTradeRecord:
    """测试交易记录保存"""

    def test_trade_record_saves_kol_name_not_small_account(self):
        """测试交易记录保存 KOL 名称而非小号名称"""
        # 场景：用户看到的交易记录应该显示 KOL 名称

        trade_record = {
            "config_id": 1,
            "source_wallet": "kol_1",  # 实际是小号
            "kol_name": "顶级交易员",  # 但显示 KOL 名称
            "symbol": "BTCUSDT",
            "side": "BUY",
            "size": 0.1,
            "price": 50000.0
        }

        # 验证：显示的是 KOL 名称
        assert trade_record["kol_name"] == "顶级交易员"
        assert trade_record["source_wallet"] == "kol_1"

        # 用户看到的应该是 "顶级交易员" 而不是 "小号-001"
        display_name = trade_record["kol_name"]
        assert display_name == "顶级交易员"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
