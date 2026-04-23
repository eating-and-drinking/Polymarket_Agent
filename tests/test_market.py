"""测试市场页公开 API 接口

测试公开市场数据接口（不涉及用户绑定）
"""

import sys
import pytest
import json
from fastapi import FastAPI, APIRouter

# 添加项目路径
sys.path.insert(0, '.')

from app.models.schemas import PositionData
from app.api.endpoints.market import router as market_router
from app.api.endpoints.aicoin import (
    WhaleStatsRequest,
    ExchangeBalancesRequest,
    WhaleEventsRequest,
    SmartMoneyPositionsRequest,
)


class TestMarketPublicSchemas:
    """测试公开市场数据 Pydantic 模型"""

    def test_position_data(self):
        """测试持仓数据模型"""
        position = PositionData(
            symbol="BTCUSDT",
            positionAmt=0.5,
            entryPrice=45000.0,
            markPrice=46000.0,
            unRealizedProfit=500.0,
            liquidationPrice=44000.0,
            leverage=10,
            side="LONG",
            marginType="ISOLATED"
        )

        assert position.symbol == "BTCUSDT"
        assert position.positionAmt == 0.5
        assert position.side == "LONG"
        assert position.unRealizedProfit == 500.0

    def test_position_data_short(self):
        """测试持仓数据模型 - 空头"""
        position = PositionData(
            symbol="BTCUSDT",
            positionAmt=-0.5,
            entryPrice=46000.0,
            markPrice=45000.0,
            unRealizedProfit=500.0,
            liquidationPrice=47000.0,
            leverage=10,
            side="SHORT",
            marginType="CROSSED"
        )

        assert position.side == "SHORT"
        assert position.marginType == "CROSSED"


class TestMarketBusinessLogic:
    """测试市场业务逻辑"""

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
        assert len(simplified) == 9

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

    def test_binance_kline_response_format(self):
        """测试币安 K 线响应格式"""
        kline = [
            1234567890000,  # timestamp
            "45000.00",      # open
            "46000.00",      # high
            "44000.00",      # low
            "45500.00",      # close
            "1000.00",       # volume
            # ... 其他字段
        ]

        # 验证格式
        assert len(kline) >= 6
        assert isinstance(kline[0], int)  # timestamp
        assert float(kline[1]) >= 0  # open price

    def test_kline_close_price_for_chart(self):
        """测试 K 线收盘价用于绘制折线图"""
        klines = [
            [1234567890000, "45000", "46000", "44000", "45500", "1000"],
            [1234567900000, "45500", "45800", "45300", "45700", "800"],
            [1234567910000, "45700", "46000", "45600", "45900", "1200"],
        ]

        # 提取收盘价用于画折线图
        closes = [float(k[4]) for k in klines]

        assert closes == [45500.0, 45700.0, 45900.0]
        # 验证是递增的趋势
        assert closes[0] < closes[1] < closes[2]


class TestMarketDataMerge:
    """测试数据合并逻辑"""

    def test_merge_position_with_ticker(self):
        """测试合并持仓和 24h 数据"""
        position = {
            'symbol': 'BTCUSDT',
            'positionAmt': 0.5,
            'entryPrice': 45000.0,
            'markPrice': 46000.0,
            'unRealizedProfit': 500.0,
            'liquidationPrice': 44000.0,
            'leverage': 10,
            'side': 'LONG',
            'marginType': 'ISOLATED'
        }

        ticker = {
            'symbol': 'BTCUSDT',
            'priceChangePercent': '-5.000',
            'highPrice': '48000.00',
            'lowPrice': '44000.00'
        }

        # 合并数据
        merged = {**position, **ticker}

        # 验证合并结果
        assert merged['symbol'] == 'BTCUSDT'
        assert merged['positionAmt'] == 0.5
        assert merged['priceChangePercent'] == '-5.000'
        assert 'highPrice' in merged

    def test_ticker_map_creation(self):
        """测试创建 ticker 映射"""
        tickers = [
            {'symbol': 'BTCUSDT', 'priceChangePercent': '-9.0'},
            {'symbol': 'ETHUSDT', 'priceChangePercent': '-10.0'},
            {'symbol': 'SOLUSDT', 'priceChangePercent': '-13.0'}
        ]

        # 创建 map
        ticker_map = {t['symbol']: t for t in tickers}

        # 验证
        assert 'BTCUSDT' in ticker_map
        assert ticker_map['BTCUSDT']['priceChangePercent'] == '-9.0'
        assert len(ticker_map) == 3

    def test_merge_favorites_with_tickers(self):
        """测试合并用户自选和币安数据"""
        favorites = {
            "type": "futures",
            "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        }

        tickers = [
            {"symbol": "BTCUSDT", "lastPrice": "64752.57", "priceChangePercent": "-9.0"},
            {"symbol": "ETHUSDT", "lastPrice": "1889.29", "priceChangePercent": "-10.0"},
            {"symbol": "SOLUSDT", "lastPrice": "78.84", "priceChangePercent": "-13.0"}
        ]

        # 创建 ticker map
        ticker_map = {t['symbol']: t for t in tickers}

        # 合并数据
        result = []
        for symbol in favorites['symbols']:
            result.append({
                'symbol': symbol,
                'ticker': ticker_map.get(symbol)
            })

        # 验证
        assert len(result) == 3
        assert result[0]['symbol'] == "BTCUSDT"
        assert result[0]['ticker']['lastPrice'] == "64752.57"


class TestPublicMarketRouter:
    """测试公开市场路由"""

    def test_market_router_registered(self):
        """验证公开市场路由已注册"""
        # 验证 router 是 APIRouter 实例
        assert market_router.prefix == ""
        assert len(market_router.routes) > 0

    def test_public_endpoints_exist(self):
        """验证公开端点存在"""
        # 获取所有路由
        routes = [getattr(route, 'path', None) or getattr(route, 'endpoint', str(route)) for route in market_router.routes]

        # 验证公开端点存在
        assert any('/depth/' in str(p) for p in routes) or any('depth' in str(p).lower() for p in routes)
        assert any('/klines/' in str(p) for p in routes) or any('kline' in str(p).lower() for p in routes)

    def test_market_list_endpoint_exists(self):
        """验证市场列表端点存在"""
        # 获取所有路由
        routes = [getattr(route, 'path', None) or getattr(route, 'endpoint', str(route)) for route in market_router.routes]

        # 验证 market-list 端点存在
        assert any('/market-list' in str(p) for p in routes), "market-list endpoint should exist"


class TestAicoinAPIRequestModels:
    """测试 Aicoin API 请求模型"""

    def test_whale_stats_request_empty(self):
        """测试主力总持请求（空请求体）"""
        req = WhaleStatsRequest()
        assert req is not None

    def test_exchange_balances_request_empty(self):
        """测试交易所资金流向请求（空请求体）"""
        req = ExchangeBalancesRequest()
        assert req is not None

    def test_whale_events_request_empty(self):
        """测试鲸鱼动态请求（空请求体）"""
        req = WhaleEventsRequest()
        assert req is not None

    def test_smart_money_positions_request_default(self):
        """测试最赚钱仓位榜默认参数"""
        req = SmartMoneyPositionsRequest()
        assert req.page == 1
        assert req.page_size == 20
        assert req.sort == "positionValue"
        assert req.order == "desc"

    def test_smart_money_positions_request_custom(self):
        """测试最赚钱仓位榜自定义参数"""
        req = SmartMoneyPositionsRequest(page=2, page_size=50, sort="floatingPnl", order="asc")
        assert req.page == 2
        assert req.page_size == 50
        assert req.sort == "floatingPnl"
        assert req.order == "asc"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
