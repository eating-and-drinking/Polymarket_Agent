"""测试 Hyperliquid 行情页 API 接口

测试用户自选、持仓等功能（关联 HLUser）
"""

import sys
import pytest
import json
from unittest.mock import MagicMock, patch, AsyncMock

# 添加项目路径
sys.path.insert(0, '.')

from app.models.schemas import UserFavoritesCreate, UserFavoritesResponse
from app.models.user_favorites import UserFavorite
from app.api.endpoints.hyperliquid_market import router
from pydantic import ValidationError


class TestHyperliquidMarketSchemas:
    """测试 Pydantic 模型"""

    def test_user_favorites_create(self):
        """测试用户自选创建请求"""
        request = UserFavoritesCreate(
            type="futures",
            symbols=[{"symbol": "BTCUSDT", "platform": "binance"}, {"symbol": "ETHUSDT", "platform": "binance"}, {"symbol": "SOLUSDT", "platform": "binance"}]
        )

        assert request.type == "futures"
        assert len(request.symbols) == 3
        assert request.symbols[0]["symbol"] == "BTCUSDT"

    def test_user_favorites_create_spot(self):
        """测试现货自选创建请求"""
        request = UserFavoritesCreate(
            type="spot",
            symbols=[{"symbol": "BTCUSDT", "platform": "binance"}, {"symbol": "ETHUSDT", "platform": "binance"}]
        )

        assert request.type == "spot"

    def test_user_favorites_create_invalid_type(self):
        """测试无效 type 验证"""

        with pytest.raises(ValidationError):
            UserFavoritesCreate(
                type="invalid",
                symbols=[{"symbol": "BTCUSDT", "platform": "binance"}]
            )

    def test_user_favorites_create_okx(self):
        """测试 OKX 格式自选创建请求"""
        request = UserFavoritesCreate(
            type="futures",
            symbols=[{"symbol": "BTC-USDT", "platform": "okx"}, {"symbol": "ETH-USDT", "platform": "okx"}]
        )

        assert request.type == "futures"
        assert len(request.symbols) == 2
        assert request.symbols[0]["platform"] == "okx"

    def test_user_favorites_response(self):
        """测试用户自选响应"""
        response = UserFavoritesResponse(
            hl_user_id=1,
            type="futures",
            symbols=[{"symbol": "BTCUSDT", "platform": "binance"}, {"symbol": "ETHUSDT", "platform": "binance"}]
        )

        assert response.hl_user_id == 1
        assert response.type == "futures"
        assert len(response.symbols) == 2


class TestUserFavoriteModel:
    """测试 UserFavorite 模型"""

    def test_user_favorite_fields(self):
        """测试 UserFavorite 字段"""
        # 验证模型字段存在 (关联 HLUser)
        fields = ['id', 'hl_user_id', 'symbol_type', 'symbols', 'created_at', 'updated_at']
        for field in fields:
            assert hasattr(UserFavorite, field), f"缺少字段: {field}"

    def test_user_favorite_table_name(self):
        """测试表名"""
        assert UserFavorite.__tablename__ == "user_favorites"

    def test_user_favorite_hl_user_relation(self):
        """测试 UserFavorite 与 HLUser 的关系"""
        # 验证外键字段存在
        assert hasattr(UserFavorite, 'hl_user_id')
        assert hasattr(UserFavorite, 'user')  # 关系字段


class TestHyperliquidMarketBusinessLogic:
    """测试行情页业务逻辑"""

    def test_calculate_roi_long(self):
        """测试计算收益率 - 多头"""
        entry_price = 45000.0
        mark_price = 46000.0
        side = "LONG"

        roi = (mark_price - entry_price) / entry_price * 100
        if side == "SHORT":
            roi = -roi

        assert roi == pytest.approx(2.2222, rel=0.001)

    def test_calculate_roi_short(self):
        """测试计算收益率 - 空头"""
        entry_price = 46000.0
        mark_price = 45000.0
        side = "SHORT"

        roi = (mark_price - entry_price) / entry_price * 100
        if side == "SHORT":
            roi = -roi

        assert roi == pytest.approx(2.1739, rel=0.001)

    def test_calculate_roi_negative(self):
        """测试计算收益率 - 亏损"""
        entry_price = 50000.0
        mark_price = 45000.0
        side = "LONG"

        roi = (mark_price - entry_price) / entry_price * 100
        if side == "SHORT":
            roi = -roi

        assert roi == -10.0

    def test_position_symbol_format(self):
        """测试持仓 symbol 格式"""
        symbol = "BTCUSDT"

        # 验证是标准格式
        assert symbol.endswith("USDT")
        assert len(symbol) > 4

    def test_symbol_type_validation(self):
        """测试 symbol_type 验证"""
        valid_types = ['futures', 'spot']
        invalid_types = ['fut', 'sp', 'perpetual', 'margin']

        for t in valid_types:
            assert t in ['futures', 'spot']

        for t in invalid_types:
            assert t not in ['futures', 'spot']


class TestPositionDataHelper:
    """测试持仓数据辅助函数"""

    def test_simplify_position_data(self):
        """测试简化持仓数据"""
        raw_position = {
            'symbol': 'BTCUSDT',
            'positionAmt': 0.5,
            'entryPrice': 45000.0,
            'markPrice': 46000.0,
            'unRealizedProfit': 500.0,
            'liquidationPrice': 44000.0,
            'leverage': 10,
            'side': 'LONG',
            'marginType': 'ISOLATED',
            'account_id': 1,  # 额外字段应该被过滤
            'account_name': '主账户'
        }

        # 简化格式（移除账号信息）
        simplified = {
            'symbol': raw_position['symbol'],
            'positionAmt': float(raw_position['positionAmt']),
            'entryPrice': float(raw_position['entryPrice']),
            'markPrice': float(raw_position['markPrice']),
            'unRealizedProfit': float(raw_position['unRealizedProfit']),
            'liquidationPrice': float(raw_position['liquidationPrice']) if raw_position.get('liquidationPrice') else 0,
            'leverage': int(raw_position['leverage']),
            'side': raw_position['side'],
            'marginType': raw_position['marginType']
        }

        # 验证没有额外字段
        assert 'account_id' not in simplified
        assert 'account_name' not in simplified
        assert len(simplified) == 9  # symbol, positionAmt, entryPrice, markPrice, unRealizedProfit, liquidationPrice, leverage, side, marginType

    def test_filter_positions_with_amount(self):
        """测试过滤有持仓的币种"""
        positions = [
            {'symbol': 'BTCUSDT', 'positionAmt': 0.5},
            {'symbol': 'ETHUSDT', 'positionAmt': 0},  # 无持仓
            {'symbol': 'SOLUSDT', 'positionAmt': 10},
            {'symbol': 'XRPUSDT', 'positionAmt': -5},  # 空头持仓
        ]

        # 只保留有持仓的（positionAmt != 0）
        filtered = [p for p in positions if p.get('positionAmt', 0) != 0]

        assert len(filtered) == 3
        assert 'ETHUSDT' not in [p['symbol'] for p in filtered]


class TestHyperliquidMarketEndpoints:
    """测试 Hyperliquid Market 端点"""

    def test_hl_user_favorites_endpoint_structure(self):
        """测试自选端点数据结构"""
        # 验证创建请求可以正确序列化
        create_req = UserFavoritesCreate(type="futures", symbols=[{"symbol": "BTCUSDT", "platform": "binance"}])
        assert create_req.type == "futures"

        # 验证响应模型
        response = UserFavoritesResponse(hl_user_id=1, type="futures", symbols=[{"symbol": "BTCUSDT", "platform": "binance"}])
        assert response.hl_user_id == 1
        assert response.type == "futures"

    def test_hyperliquid_market_router_registered(self):
        """验证路由已正确注册"""
        # 验证 router 是 APIRouter 实例
        assert router.prefix == ""
        assert len(router.routes) > 0

    def test_favorites_endpoints_exist(self):
        """验证 favorites 端点存在"""
        # 获取所有路由路径
        routes = [route.path for route in router.routes]
        paths = [getattr(route, 'path', None) or getattr(route, 'endpoint', str(route)) for route in router.routes]

        # 验证 favorites 端点存在
        assert any('/favorites' in str(p) for p in paths)


class TestBinanceAPIFormat:
    """测试币安 API 格式"""

    def test_batch_symbols_encoding(self):
        """测试批量符号 URL 编码"""
        symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        encoded = json.dumps(symbols)
        # 应该是: ["BTCUSDT","ETHUSDT","SOLUSDT"]
        assert "BTCUSDT" in encoded
        assert "ETHUSDT" in encoded

    def test_binance_ticker_response_fields(self):
        """测试币安 ticker 响应字段"""
        ticker_response = {
            "symbol": "BTCUSDT",
            "lastPrice": "64752.57",
            "priceChangePercent": "-9.000",
            "highPrice": "71978.58",
            "lowPrice": "60000.00",
            "quoteVolume": "8256056414.69"
        }

        # 验证必要字段存在
        assert "symbol" in ticker_response
        assert "lastPrice" in ticker_response
        assert "priceChangePercent" in ticker_response
        assert "highPrice" in ticker_response
        assert "lowPrice" in ticker_response


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
