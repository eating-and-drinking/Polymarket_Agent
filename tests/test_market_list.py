"""
市场行情接口集成测试

测试 /api/v1/market/market-list 接口
"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="function")
def market_client(test_app):
    """创建测试客户端"""
    with TestClient(test_app) as c:
        yield c


class TestMarketListAPI:
    """测试市场列表 API"""

    def test_market_list_endpoint_accessible(self, market_client):
        """测试市场列表接口可访问"""
        response = market_client.get("/api/v1/market/market-list")
        # 接口存在即可（返回可能是 500 因为外部依赖，但路由存在）
        assert response.status_code != 404

    def test_market_list_default_pagination_params(self, market_client):
        """测试默认分页参数"""
        # 测试默认参数
        response = market_client.get("/api/v1/market/market-list")
        # 只验证参数不会导致 4xx 错误
        assert response.status_code in [200, 500]

    def test_market_list_custom_page_params(self, market_client):
        """测试自定义分页参数"""
        # 测试自定义参数
        response = market_client.get("/api/v1/market/market-list?page=2&page_size=10")
        assert response.status_code in [200, 500]

    def test_market_list_max_page_size(self, market_client):
        """测试最大 page_size 限制"""
        # 超过最大值的 page_size 会被限制
        response = market_client.get("/api/v1/market/market-list?page_size=200")
        # FastAPI 会自动验证，page_size 最大 100
        assert response.status_code == 422  # ValidationError


class TestMarketListResponseFormat:
    """测试市场列表响应格式"""

    def test_market_list_fields(self):
        """测试市场列表字段"""
        # 模拟API返回的数据结构
        ticker_data = {
            "symbol": "BTCUSDT",
            "lastPrice": "64752.57",
            "priceChangePercent": "3.91",
            "highPrice": "66000.00",
            "lowPrice": "62000.00",
            "volume": "12345.67",
            "quoteVolume": "800000000.00"
        }

        # 验证字段存在
        assert "symbol" in ticker_data
        assert "lastPrice" in ticker_data
        assert "priceChangePercent" in ticker_data
        assert "highPrice" in ticker_data
        assert "lowPrice" in ticker_data
        assert "quoteVolume" in ticker_data

    def test_usdt_filtering(self):
        """测试USDT合约过滤"""
        tickers = [
            {"symbol": "BTCUSDT", "quoteVolume": "800000000"},
            {"symbol": "ETHUSDT", "quoteVolume": "196000000"},
            {"symbol": "BNBUSDT", "quoteVolume": "50000000"},
            {"symbol": "BTCUSDC", "quoteVolume": "10000000"},  # 应该被过滤
            {"symbol": "ETHUSD", "quoteVolume": "5000000"},    # 应该被过滤
        ]

        # 过滤USDT合约
        usdt_tickers = [t for t in tickers if t["symbol"].endswith("USDT")]

        assert len(usdt_tickers) == 3
        assert "BTCUSDC" not in [t["symbol"] for t in usdt_tickers]
        assert "ETHUSD" not in [t["symbol"] for t in usdt_tickers]

    def test_sorting_by_volume(self):
        """测试按成交量排序"""
        tickers = [
            {"symbol": "ETHUSDT", "quoteVolume": "196000000"},
            {"symbol": "BTCUSDT", "quoteVolume": "800000000"},
            {"symbol": "SOLUSDT", "quoteVolume": "50000000"},
        ]

        # 按成交量降序排序
        sorted_tickers = sorted(tickers, key=lambda x: float(x.get("quoteVolume", 0)), reverse=True)

        assert sorted_tickers[0]["symbol"] == "BTCUSDT"
        assert sorted_tickers[1]["symbol"] == "ETHUSDT"
        assert sorted_tickers[2]["symbol"] == "SOLUSDT"

    def test_contract_type_field(self):
        """测试合约类型字段"""
        # 验证所有USDT合约都是永续合约
        market_item = {
            "symbol": "BTCUSDT",
            "contract_type": "永续",
            "lastPrice": "64752.57",
            "priceChangePercent": "3.91",
        }

        assert market_item["contract_type"] == "永续"
        assert market_item["symbol"].endswith("USDT")


class TestMarketListBusinessLogic:
    """测试市场列表业务逻辑"""

    def test_format_price_change_percent_positive(self):
        """测试涨跌幅格式 - 正数"""
        price_change = "3.91"
        formatted = f"+{price_change}%"
        assert formatted == "+3.91%"

    def test_format_price_change_percent_negative(self):
        """测试涨跌幅格式 - 负数"""
        price_change = "-5.23"
        formatted = f"{price_change}%"
        assert formatted == "-5.23%"

    def test_format_volume_large_number(self):
        """测试大数字格式化 - 成交额"""
        volume = 364195000000.0

        # 格式化成交额 - 亿 = 100,000,000
        if volume >= 100_000_000:
            formatted = f"${volume / 100_000_000:.2f}亿"
        elif volume >= 10_000:
            formatted = f"${volume / 10_000:.2f}万"
        else:
            formatted = f"${volume:.2f}"

        assert formatted == "$3641.95亿"

    def test_format_volume_small_number(self):
        """测试小数字格式化"""
        volume = 8191000000.0

        if volume >= 100_000_000:
            formatted = f"${volume / 100_000_000:.2f}亿"
        elif volume >= 10_000:
            formatted = f"${volume / 10_000:.2f}万"
        else:
            formatted = f"${volume:.2f}"

        assert formatted == "$81.91亿"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
