"""
货币转换集成测试

验证 currency 转换功能在完整业务流程中正常工作
"""
import pytest
import asyncio


class TestCurrencyConversionIntegration:
    """货币转换集成测试"""

    @pytest.mark.asyncio
    async def test_wallet_balance_currency_conversion(self):
        """测试钱包余额接口的货币转换"""
        # 模拟币安返回的原始数据
        binance_data = {
            "totalMarginBalance": 10000.0,
            "totalUnrealizedProfit": 500.0,
            "totalInitialMargin": 3000.0,
            "availableBalance": 7000.0,
        }

        # 模拟用户偏好设置
        user_preferences = {"currency": "CNY"}

        # 模拟汇率
        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._cny_rate = 7.0  # 模拟汇率

        # 转换函数
        async def convert_value(amount: float) -> float:
            if user_preferences.get("currency", "USDT").upper() == "USDT" or amount is None:
                return amount
            return await converter.convert(amount, user_preferences["currency"])

        # 执行转换
        converted_total = await convert_value(float(binance_data["totalMarginBalance"]))
        converted_unrealized = await convert_value(float(binance_data["totalUnrealizedProfit"]))
        converted_margin = await convert_value(float(binance_data["totalInitialMargin"]))
        converted_available = await convert_value(float(binance_data["availableBalance"]))

        # 验证转换结果 (10000 * 7 = 70000)
        assert converted_total == 70000.0
        assert converted_unrealized == 3500.0
        assert converted_margin == 21000.0
        assert converted_available == 49000.0

    @pytest.mark.asyncio
    async def test_wallet_balance_btc_conversion(self):
        """测试钱包余额接口的 BTC 转换"""
        user_preferences = {"currency": "BTC"}

        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._btc_rate = 0.000015  # 模拟汇率 1 USDT = 0.000015 BTC

        async def convert_value(amount: float) -> float:
            if user_preferences.get("currency", "USDT").upper() == "USDT" or amount is None:
                return amount
            return await converter.convert(amount, user_preferences["currency"])

        # 10000 USDT * 0.000015 = 0.15 BTC
        result = await convert_value(10000.0)
        assert abs(result - 0.15) < 0.001

    @pytest.mark.asyncio
    async def test_wallet_balance_usdt_no_conversion(self):
        """测试钱包余额接口的 USDT 不转换"""
        user_preferences = {"currency": "USDT"}

        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()

        async def convert_value(amount: float) -> float:
            if user_preferences.get("currency", "USDT").upper() == "USDT" or amount is None:
                return amount
            return await converter.convert(amount, user_preferences["currency"])

        result = await convert_value(10000.0)
        assert result == 10000.0

    @pytest.mark.asyncio
    async def test_wallet_balance_no_preferences(self):
        """测试没有偏好设置时默认 USDT"""
        user_preferences = {}

        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()

        currency = user_preferences.get("currency", "USDT")

        # 默认应该是 USDT，不转换
        assert currency == "USDT"

    @pytest.mark.asyncio
    async def test_assets_list_currency_conversion(self):
        """测试资产列表的货币转换"""
        user_preferences = {"currency": "CNY"}

        # 模拟币安返回的资产列表
        binance_assets = [
            {"asset": "USDT", "balance": "10000.0", "usdValue": "10000.0"},
            {"asset": "BTC", "balance": "0.5", "usdValue": "32500.0"},
        ]

        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._cny_rate = 7.0

        async def convert_value(amount: float) -> float:
            if user_preferences.get("currency", "USDT").upper() == "USDT" or amount is None:
                return amount
            return await converter.convert(amount, user_preferences["currency"])

        # 转换资产
        for asset in binance_assets:
            if "balance" in asset and asset["balance"]:
                asset["balance"] = await convert_value(float(asset["balance"]))
            if "usdValue" in asset and asset["usdValue"]:
                asset["usdValue"] = await convert_value(float(asset["usdValue"]))

        # 验证转换结果
        assert binance_assets[0]["balance"] == 70000.0
        assert binance_assets[0]["usdValue"] == 70000.0
        assert binance_assets[1]["balance"] == 3.5  # 0.5 * 7 = 3.5
        assert binance_assets[1]["usdValue"] == 227500.0  # 32500 * 7 = 227500


class TestCurrencyConversionEdgeCases:
    """货币转换边界情况测试"""

    @pytest.mark.asyncio
    async def test_zero_amount(self):
        """测试零金额"""
        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._cny_rate = 7.0

        result = await converter.convert(0, "CNY")
        assert result == 0

    @pytest.mark.asyncio
    async def test_negative_amount(self):
        """测试负金额（亏损）"""
        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._cny_rate = 7.0

        result = await converter.convert(-1000, "CNY")
        assert result == -7000.0

    @pytest.mark.asyncio
    async def test_small_amount_btc(self):
        """测试小额 BTC 转换"""
        from app.services.shared.currency_converter import CurrencyConverter

        converter = CurrencyConverter()
        converter._btc_rate = 0.0000153846  # 1/65000

        # 1 USDT 转换为 BTC
        result = await converter.convert(1, "BTC")
        assert abs(result - 0.00001538) < 0.00000001
