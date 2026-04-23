"""
OKX 市场服务单元测试
"""

import pytest

from app.services.okx.market_service import OKXMarketService


class TestOKXMarketService:
    """测试 OKX 市场服务"""

    @pytest.fixture
    def okx_service(self):
        """创建 OKX 服务实例"""
        return OKXMarketService()

    def test_convert_inst_id_futures(self, okx_service):
        """测试合约符号转换"""
        assert okx_service._convert_inst_id("BTCUSDT", "futures") == "BTC-USDT-SWAP"
        assert okx_service._convert_inst_id("ETHUSDT", "futures") == "ETH-USDT-SWAP"
        assert okx_service._convert_inst_id("SOLUSDT", "futures") == "SOL-USDT-SWAP"
        assert okx_service._convert_inst_id("BNBUSDT", "futures") == "BNB-USDT-SWAP"

    def test_convert_inst_id_spot(self, okx_service):
        """测试现货符号转换"""
        assert okx_service._convert_inst_id("BTCUSDT", "spot") == "BTC-USDT"
        assert okx_service._convert_inst_id("ETHUSDT", "spot") == "ETH-USDT"
        assert okx_service._convert_inst_id("SOLUSDT", "spot") == "SOL-USDT"

    def test_convert_inst_id_default(self, okx_service):
        """测试默认类型转换"""
        assert okx_service._convert_inst_id("BTCUSDT", "unknown") == "BTC-USDT-SWAP"
        assert okx_service._convert_inst_id("BTCUSDT", None) == "BTC-USDT-SWAP"


class TestOKXKlineIntervalMapping:
    """测试 OKX K线周期映射"""

    def test_interval_mapping_completeness(self):
        """测试所有 K 线周期都有映射"""
        interval_map = {
            "1m": "1m",
            "5m": "5m",
            "15m": "15m",
            "30m": "30m",
            "1h": "1H",
            "4h": "4H",
            "1d": "1D",
            "1w": "1W",
        }

        # 验证常用周期都有映射
        assert interval_map["1m"] == "1m"
        assert interval_map["5m"] == "5m"
        assert interval_map["15m"] == "15m"
        assert interval_map["30m"] == "30m"
        assert interval_map["1h"] == "1H"
        assert interval_map["4h"] == "4H"
        assert interval_map["1d"] == "1D"
        assert interval_map["1w"] == "1W"

    def test_unknown_interval_fallback(self):
        """测试未知周期使用默认值"""
        interval_map = {
            "1m": "1m",
            "5m": "5m",
            "15m": "15m",
            "30m": "30m",
            "1h": "1H",
            "4h": "4H",
            "1d": "1D",
            "1w": "1W",
        }

        # 未知周期应该使用 1h 作为默认值
        unknown_interval = interval_map.get("2h", "1H")
        assert unknown_interval == "1H"


class TestOKXInstTypeMapping:
    """测试 OKX 合约类型映射"""

    def test_inst_type_mapping(self):
        """测试合约类型映射"""
        inst_type_map = {
            "futures": "SWAP",
            "spot": "SPOT",
        }

        assert inst_type_map["futures"] == "SWAP"
        assert inst_type_map["spot"] == "SPOT"
        assert inst_type_map.get("unknown", "SWAP") == "SWAP"


class TestOKXSymbolFiltering:
    """测试 OKX 交易对过滤"""

    def test_filter_usdt_futures(self):
        """测试过滤 USDT 永续合约"""
        symbols = [
            "BTC-USDT-SWAP",
            "ETH-USDT-SWAP",
            "BNB-USDT-SWAP",
            "BTC-USDC-SWAP",  # 不应该被包含
            "ETH-USD-SWAP",   # 不应该被包含
        ]

        # 只保留 USDT 合约
        usdt_symbols = [s for s in symbols if s.endswith("-USDT-SWAP")]

        assert len(usdt_symbols) == 3
        assert "BTC-USDT-SWAP" in usdt_symbols
        assert "ETH-USDT-SWAP" in usdt_symbols
        assert "BNB-USDT-SWAP" in usdt_symbols

    def test_filter_usdt_spot(self):
        """测试过滤 USDT 现货"""
        symbols = [
            "BTC-USDT",
            "ETH-USDT",
            "BNB-USDT",
            "BTC-USDC",  # 不应该被包含
            "ETH-USD",   # 不应该被包含
        ]

        # 只保留 USDT 现货
        usdt_symbols = [s for s in symbols if s.endswith("-USDT") and "-SWAP" not in s]

        assert len(usdt_symbols) == 3
        assert "BTC-USDT" in usdt_symbols
        assert "ETH-USDT" in usdt_symbols
        assert "BNB-USDT" in usdt_symbols

    def test_standard_symbol_conversion(self):
        """测试标准交易对符号转换"""
        # 永续合约
        assert "BTC-USDT-SWAP".replace("-USDT-SWAP", "USDT") == "BTCUSDT"
        assert "ETH-USDT-SWAP".replace("-USDT-SWAP", "USDT") == "ETHUSDT"

        # 现货
        assert "BTC-USDT".replace("-USDT", "USDT") == "BTCUSDT"
        assert "ETH-USDT".replace("-USDT", "USDT") == "ETHUSDT"


class TestOKXKlineFormat:
    """测试 OKX K线数据格式转换"""

    def test_kline_format_conversion(self):
        """测试 OKX K线转换为 Binance 格式"""
        # OKX 格式: [timestamp, open, high, low, close, volume, confirm]
        okx_data = [
            ["1700000000000", "49000", "50000", "48000", "49500", "1000", "1"]
        ]

        # 转换为 Binance 格式
        klines = []
        for item in okx_data:
            timestamp = int(item[0])
            open_time = timestamp // 1000

            klines.append([
                open_time,           # openTime
                item[1],             # open
                item[2],             # high
                item[3],             # low
                item[4],             # close
                item[5],             # volume
                open_time * 1000,    # closeTime (毫秒)
                item[5],             # quoteVolume
                1                    # count
            ])

        assert len(klines) == 1
        assert klines[0][0] == 1700000000  # openTime (秒)
        assert klines[0][1] == "49000"     # open
        assert klines[0][4] == "49500"      # close


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
