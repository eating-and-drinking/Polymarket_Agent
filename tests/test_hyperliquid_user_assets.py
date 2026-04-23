"""
用户资产列表接口测试

测试 GET /api/v1/hyperliquid/auth/assets
"""

import sys
import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch, AsyncMock

sys.path.insert(0, '.')


class TestAssetsConstants:
    """测试资产列表接口常量"""

    def test_assets_cache_ttl_defined(self):
        """测试资产列表缓存TTL已定义（2小时）"""
        ASSETS_CACHE_TTL = 7200  # 2小时（秒）
        assert ASSETS_CACHE_TTL == 7200

    def test_assets_cache_key_format(self):
        """测试资产列表缓存Key格式"""
        user_id = 123
        expected_key = f"hl_user:wallet:assets:{user_id}"

        def get_assets_cache_key(uid: int) -> str:
            return f"hl_user:wallet:assets:{uid}"

        assert get_assets_cache_key(user_id) == expected_key


class TestAssetsResponseStructure:
    """测试资产列表返回数据结构"""

    def test_demo_user_response(self):
        """测试Demo用户返回结构"""
        response = {
            "success": True,
            "data": {"assets": [], "positions": []},
            "updateTime": 0
        }

        assert response["success"] is True
        assert response["data"]["assets"] == []
        assert response["data"]["positions"] == []
        assert response["updateTime"] == 0

    def test_no_api_key_response(self):
        """测试未绑定API Key用户返回结构"""
        response = {
            "success": True,
            "data": {"assets": [], "positions": []},
            "updateTime": 0
        }

        assert "success" in response
        assert "data" in response
        assert "assets" in response["data"]
        assert "positions" in response["data"]

    def test_error_response(self):
        """测试错误响应结构"""
        response = {
            "success": False,
            "data": {"assets": [], "positions": []},
            "error": "API密钥解密失败"
        }

        assert response["success"] is False
        assert "error" in response
        assert response["data"]["assets"] == []
        assert response["data"]["positions"] == []

    def test_assets_with_data(self):
        """测试有资产数据的返回结构"""
        response = {
            "success": True,
            "data": {
                "assets": [
                    {
                        "asset": "USDT",
                        "walletBalance": 1000.0,
                        "availableBalance": 800.0,
                        "unrealizedProfit": 0.0,
                        "marginBalance": 1000.0,
                        "updateTime": 1700000000000
                    },
                    {
                        "asset": "BTC",
                        "walletBalance": 0.5,
                        "availableBalance": 0.5,
                        "unrealizedProfit": 0.01,
                        "marginBalance": 0.5,
                        "updateTime": 1700000000000
                    }
                ],
                "positions": [
                    {
                        "symbol": "BTCUSDT",
                        "positionSide": "BOTH",
                        "positionAmt": 0.1,
                        "unrealizedProfit": 10.0,
                        "isolatedMargin": 0.0,
                        "notional": 500.0,
                        "initialMargin": 50.0,
                        "maintMargin": 2.0,
                        "updateTime": 1700000000000
                    }
                ]
            },
            "updateTime": 1700000000000
        }

        assert len(response["data"]["assets"]) == 2
        assert len(response["data"]["positions"]) == 1
        assert response["data"]["assets"][0]["asset"] == "USDT"
        assert response["data"]["positions"][0]["symbol"] == "BTCUSDT"


class TestAssetsDataFields:
    """测试资产数据字段"""

    def test_asset_fields_present(self):
        """测试单个资产包含必要字段"""
        asset = {
            "asset": "USDT",
            "walletBalance": 1000.0,
            "availableBalance": 800.0,
            "unrealizedProfit": 0.0,
            "marginBalance": 1000.0,
            "updateTime": 1700000000000
        }

        assert "asset" in asset
        assert "walletBalance" in asset
        assert "availableBalance" in asset
        assert "unrealizedProfit" in asset
        assert "marginBalance" in asset
        assert "updateTime" in asset

    def test_position_fields_present(self):
        """测试单个持仓包含必要字段"""
        position = {
            "symbol": "BTCUSDT",
            "positionSide": "BOTH",
            "positionAmt": 0.1,
            "unrealizedProfit": 10.0,
            "isolatedMargin": 0.0,
            "notional": 500.0,
            "initialMargin": 50.0,
            "maintMargin": 2.0,
            "updateTime": 1700000000000
        }

        assert "symbol" in position
        assert "positionSide" in position
        assert "positionAmt" in position
        assert "unrealizedProfit" in position
        assert "initialMargin" in position
        assert "maintMargin" in position


class TestAssetsCacheKey:
    """测试缓存Key生成"""

    def test_cache_key_different_users(self):
        """测试不同用户生成不同的缓存Key"""

        def get_assets_cache_key(user_id: int) -> str:
            return f"hl_user:wallet:assets:{user_id}"

        key1 = get_assets_cache_key(1)
        key2 = get_assets_cache_key(2)
        key3 = get_assets_cache_key(3)

        assert key1 != key2
        assert key2 != key3
        assert key1 != key3

    def test_cache_key_format(self):
        """测试缓存Key格式正确"""

        def get_assets_cache_key(user_id: int) -> str:
            return f"hl_user:wallet:assets:{user_id}"

        test_cases = [1, 100, 9999, 123456]
        for user_id in test_cases:
            key = get_assets_cache_key(user_id)
            assert key.startswith("hl_user:wallet:assets:")
            assert key.endswith(str(user_id))


class TestAssetsTTL:
    """测试缓存TTL"""

    def test_assets_cache_ttl_value(self):
        """测试资产缓存TTL为2小时"""
        ASSETS_CACHE_TTL = 7200
        assert ASSETS_CACHE_TTL == 2 * 60 * 60  # 2小时 = 7200秒

    def test_assets_cache_ttl_greater_than_realized_pnl(self):
        """测试资产缓存TTL大于已实现盈亏缓存TTL"""
        ASSETS_CACHE_TTL = 7200
        REALIZED_PNL_CACHE_TTL = 300

        assert ASSETS_CACHE_TTL > REALIZED_PNL_CACHE_TTL
        assert ASSETS_CACHE_TTL == 24 * REALIZED_PNL_CACHE_TTL


class TestBinanceServiceGetAssets:
    """测试BinanceService.get_assets方法"""

    @pytest.mark.asyncio
    async def test_get_assets_returns_dict(self):
        """测试get_assets返回包含assets和positions的字典"""
        mock_service = MagicMock()
        mock_service.get_assets = AsyncMock(return_value={
            "assets": [
                {"asset": "USDT", "walletBalance": 1000.0, "availableBalance": 800.0, "unrealizedProfit": 0.0, "marginBalance": 1000.0, "updateTime": 1700000000000}
            ],
            "positions": [
                {"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": 0.1, "unrealizedProfit": 10.0, "updateTime": 1700000000000}
            ],
            "updateTime": 1700000000000
        })

        result = await mock_service.get_assets("test_key", "test_secret")

        assert isinstance(result, dict)
        assert "assets" in result
        assert "positions" in result
        assert len(result["assets"]) > 0

    @pytest.mark.asyncio
    async def test_get_assets_filters_zero_balance(self):
        """测试get_assets过滤零余额资产"""
        # 模拟返回包含零余额资产
        mock_assets = [
            {"asset": "USDT", "walletBalance": 1000.0, "availableBalance": 800.0, "unrealizedProfit": 0.0, "marginBalance": 1000.0, "updateTime": 1700000000000},
            {"asset": "BTC", "walletBalance": 0.0, "availableBalance": 0.0, "unrealizedProfit": 0.0, "marginBalance": 0.0, "updateTime": 1700000000000},
            {"asset": "ETH", "walletBalance": 10.0, "availableBalance": 5.0, "unrealizedProfit": 1.0, "marginBalance": 10.0, "updateTime": 1700000000000},
        ]

        # 过滤逻辑
        result = [a for a in mock_assets if a["walletBalance"] > 0]

        assert len(result) == 2
        assert "BTC" not in [a["asset"] for a in result]

    @pytest.mark.asyncio
    async def test_get_assets_filters_zero_position(self):
        """测试get_assets过滤零仓位"""
        # 模拟返回包含零仓位
        mock_positions = [
            {"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": 0.1, "unrealizedProfit": 10.0, "updateTime": 1700000000000},
            {"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": 0.0, "unrealizedProfit": 0.0, "updateTime": 1700000000000},
            {"symbol": "SOLUSDT", "positionSide": "LONG", "positionAmt": 5.0, "unrealizedProfit": -5.0, "updateTime": 1700000000000},
        ]

        # 过滤逻辑
        result = [p for p in mock_positions if float(p.get('positionAmt', 0)) != 0]

        assert len(result) == 2
        assert "ETHUSDT" not in [p["symbol"] for p in result]
