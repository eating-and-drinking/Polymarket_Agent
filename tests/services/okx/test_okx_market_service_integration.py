"""
OKX 市场服务集成测试

测试实际的 OKX API 端点（需要网络连接）
"""

import pytest

from app.services.okx.market_service import OKXMarketService


@pytest.fixture(autouse=True, scope="module")
async def ensure_okx_available():
    """外部 OKX 网络不可达时跳过集成测试，避免把环境问题误报成代码问题。"""
    service = OKXMarketService()
    try:
        await service._make_request("GET", "/api/v5/public/time")
    except Exception as exc:
        pytest.skip(f"OKX API not reachable in current environment: {exc}")
    finally:
        await service.close()


class TestOKXMarketServiceIntegration:
    """OKX 市场服务集成测试"""

    @pytest.fixture
    async def okx_service(self):
        """创建 OKX 服务实例"""
        service = OKXMarketService()
        yield service
        # 清理：关闭会话
        await service.close()

    @pytest.mark.asyncio
    async def test_get_24hr_ticker_btcusdt(self, okx_service):
        """测试获取 BTCUSDT 24小时行情"""
        result = await okx_service.get_24hr_ticker("BTCUSDT")

        assert result is not None
        assert result["symbol"] == "BTCUSDT"
        assert "lastPrice" in result
        assert "priceChangePercent" in result
        assert "highPrice" in result
        assert "lowPrice" in result
        # 验证价格是有效的数字
        assert float(result["lastPrice"]) > 0

    @pytest.mark.asyncio
    async def test_get_24hr_ticker_ethusdt(self, okx_service):
        """测试获取 ETHUSDT 24小时行情"""
        result = await okx_service.get_24hr_ticker("ETHUSDT")

        assert result is not None
        assert result["symbol"] == "ETHUSDT"
        assert float(result["lastPrice"]) > 0

    @pytest.mark.asyncio
    async def test_get_klines_btcusdt_1h(self, okx_service):
        """测试获取 BTCUSDT 1小时K线"""
        result = await okx_service.get_klines("BTCUSDT", "1h", 24)

        assert result is not None
        assert len(result) > 0
        assert len(result) <= 24

        # 验证 K 线格式
        kline = result[0]
        assert len(kline) >= 6  # 至少包含: openTime, open, high, low, close, volume

    @pytest.mark.asyncio
    async def test_get_klines_ethusdt_15m(self, okx_service):
        """测试获取 ETHUSDT 15分钟K线"""
        result = await okx_service.get_klines("ETHUSDT", "15m", 10)

        assert result is not None
        assert len(result) > 0

    @pytest.mark.asyncio
    async def test_get_all_24hr_tickers_futures(self, okx_service):
        """测试获取所有永续合约行情"""
        result = await okx_service.get_all_24hr_tickers("futures")

        assert result is not None
        assert len(result) > 0

        # 验证返回的数据包含必要的字段
        ticker = result[0]
        assert "symbol" in ticker
        assert "lastPrice" in ticker
        assert ticker["symbol"].endswith("USDT")

    @pytest.mark.asyncio
    async def test_get_all_24hr_tickers_spot(self, okx_service):
        """测试获取所有现货行情"""
        result = await okx_service.get_all_24hr_tickers("spot")

        assert result is not None
        assert len(result) > 0


class TestOKXMarketDataFormat:
    """测试 OKX 市场数据格式"""

    @pytest.mark.asyncio
    async def test_ticker_fields(self):
        """测试行情数据字段完整性"""
        service = OKXMarketService()
        try:
            result = await service.get_24hr_ticker("BTCUSDT")

            required_fields = [
                "symbol", "lastPrice", "priceChange", "priceChangePercent",
                "highPrice", "lowPrice", "volume", "quoteVolume", "openPrice"
            ]

            for field in required_fields:
                assert field in result, f"Missing field: {field}"

        finally:
            await service.close()

    @pytest.mark.asyncio
    async def test_kline_format_compatibility(self):
        """测试 K 线格式与 Binance 兼容"""
        service = OKXMarketService()
        try:
            result = await service.get_klines("BTCUSDT", "1h", 1)

            # Binance 格式: [openTime, open, high, low, close, volume, closeTime, quoteVolume, count]
            kline = result[0]

            # 验证基本字段
            assert len(kline) >= 6
            # openTime
            assert isinstance(kline[0], (int, float))
            # open, high, low, close 应该是数字字符串
            assert float(kline[1]) > 0  # open
            assert float(kline[2]) >= float(kline[1])  # high >= open
            assert float(kline[3]) <= float(kline[1])  # low <= open
            assert float(kline[4]) > 0  # close

        finally:
            await service.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
