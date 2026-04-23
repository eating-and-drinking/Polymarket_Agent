"""
汇率转换服务单元测试
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock


class TestCurrencyConverter:
    """汇率转换服务测试"""

    @pytest.fixture
    def converter(self):
        """创建汇率转换器实例"""
        from app.services.shared.currency_converter import CurrencyConverter
        # 每次测试创建新实例，避免状态污染
        return CurrencyConverter()

    @pytest.mark.asyncio
    async def test_get_btc_rate(self, converter):
        """测试获取 BTC 汇率"""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock 币安 API 响应
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"price": "65000.0"}
            mock_response.raise_for_status = MagicMock()

            mock_client.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_response)

            rate = await converter.get_btc_rate(force_refresh=True)

            # 1 USDT = 1/65000 BTC ≈ 0.00001538 BTC
            expected_rate = 1.0 / 65000.0
            assert abs(rate - expected_rate) < 0.000001

    @pytest.mark.asyncio
    async def test_get_cny_rate(self, converter):
        """测试获取 CNY 汇率"""
        # 直接设置内存缓存，测试转换逻辑
        converter._cny_rate = 7.25
        converter._cache_time = 0

        rate = await converter.get_cny_rate(force_refresh=False)

        # 应返回缓存值
        assert rate == 7.25

    @pytest.mark.asyncio
    async def test_convert_to_cny(self, converter):
        """测试转换为 CNY"""
        # 设置汇率
        converter._cny_rate = 7.0

        result = await converter.convert(1000, "CNY")

        assert result == 7000.0

    @pytest.mark.asyncio
    async def test_convert_to_btc(self, converter):
        """测试转换为 BTC"""
        # 设置汇率 1 BTC = 65000 USDT, 所以 1 USDT = 1/65000 BTC
        converter._btc_rate = 1.0 / 65000.0

        result = await converter.convert(65000, "BTC")

        # 65000 USDT = 65000 * (1/65000) = 1 BTC
        assert abs(result - 1.0) < 0.00000001

    @pytest.mark.asyncio
    async def test_convert_to_usdt(self, converter):
        """测试转换为 USDT（应返回原值）"""
        result = await converter.convert(1000, "USDT")

        assert result == 1000

    @pytest.mark.asyncio
    async def test_convert_invalid_currency(self, converter):
        """测试无效货币类型"""
        result = await converter.convert(1000, "INVALID")

        # 无效货币应返回原值
        assert result == 1000

    @pytest.mark.asyncio
    async def test_cny_rate_default_value(self, converter):
        """测试 CNY 汇率获取失败时使用默认值"""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock 抛出异常
            mock_client.return_value.__aenter__.return_value.get = AsyncMock(side_effect=Exception("Network error"))

            rate = await converter.get_cny_rate(force_refresh=True)

            # 应返回默认值 7.0
            assert rate == 7.0

    @pytest.mark.asyncio
    async def test_btc_rate_default_value(self, converter):
        """测试 BTC 汇率获取失败时使用默认值"""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock 抛出异常
            mock_client.return_value.__aenter__.return_value.get = AsyncMock(side_effect=Exception("Network error"))

            rate = await converter.get_btc_rate(force_refresh=True)

            # 应返回默认值 0.00001
            assert rate == 0.00001

    @pytest.mark.asyncio
    async def test_memory_cache(self, converter):
        """测试内存缓存"""
        # 第一次设置汇率
        converter._btc_rate = 0.0001

        # 第二次调用应直接返回缓存值（不发起网络请求）
        rate = await converter.get_btc_rate(force_refresh=False)

        assert rate == 0.0001

    @pytest.mark.asyncio
    async def test_convert_with_none_value(self, converter):
        """测试转换 None 值"""
        result = await converter.convert(None, "CNY")

        assert result is None

    @pytest.mark.asyncio
    async def test_case_insensitive_currency(self, converter):
        """测试货币类型大小写不敏感"""
        converter._cny_rate = 7.0

        result1 = await converter.convert(1000, "cny")
        result2 = await converter.convert(1000, "CNY")
        result3 = await converter.convert(1000, "Cny")

        assert result1 == result2 == result3 == 7000.0


class TestCurrencyConverterSingleton:
    """测试单例模式"""

    @pytest.mark.asyncio
    async def test_singleton(self):
        """测试单例返回同一实例"""
        from app.services.shared.currency_converter import get_currency_converter

        converter1 = get_currency_converter()
        converter2 = get_currency_converter()

        assert converter1 is converter2
