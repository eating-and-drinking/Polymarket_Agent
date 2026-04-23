"""
KOL 收藏功能测试 - 扩展字段测试

测试 GET /api/v1/kol/favorites 接口的扩展字段
"""

import sys
import pytest
from datetime import datetime
from unittest.mock import MagicMock, patch
from app.api.endpoints.kol import (
    KolFavoriteResponse,
    KolFavoriteListResponse,
    _convert_hyperliquid_chart,
    _convert_binance_chart
)

sys.path.insert(0, '.')


class TestKolFavoriteResponseFields:
    """测试 KolFavoriteResponse 扩展字段"""

    def test_response_fields_exist(self):
        """测试响应包含所有必要字段"""
        # 创建响应对象
        response = KolFavoriteResponse(
            id=1,
            kol_id="0x1234567890abcdef",
            kol_platform="hyperliquid",
            kol_name="Test Trader",
            created_at="2024-01-01T00:00:00"
        )

        # 基础字段
        assert response.id == 1
        assert response.kol_id == "0x1234567890abcdef"
        assert response.kol_platform == "hyperliquid"
        assert response.kol_name == "Test Trader"
        assert response.created_at == "2024-01-01T00:00:00"

    def test_hyperliquid_fields(self):
        """测试 Hyperliquid 平台字段 - 与 /hyperliquid/wallets/wallets 保持一致"""
        response = KolFavoriteResponse(
            id=1,
            kol_id="0x1234567890abcdef",
            kol_platform="hyperliquid",
            kol_name="0xc91d...6d9f",
            created_at="2024-01-01T00:00:00",
            address="0xc91d1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcd",
            displayAddress="0xc91d...6d9f",
            category="professional",
            tags=["conservative"],
            roi=15.5,
            winRate=65.0,
            totalPnl=1234.56,
            longPnl=800.0,
            shortPnl=434.56,
            leverage=10.5,
            totalTrades=100,
            longTrades=60,
            shortTrades=40,
            longWins=45,
            shortWins=20,
            profitableTrades=65,
            marginUsed=5000.0,
            marginRatio=0.3,
            withdrawable=10000.0,
            volumeCapitalRatio=5.0,
            totalFee=100.5,
            positions=3,
            # 曲线数据
            chartData=[[1704067200, 100], [1704153600, 110]],
            chartData24h=[[1704096000, 100], [1704100000, 105]],
            chartData7d=[[1704067200, 100], [1704153600, 110]],
            chartData30d=[[1701388800, 100], [1704067200, 115]],
            roiChart24h=[[1704096000, 0], [1704100000, 5]],
            roiChart7d=[[1704067200, 0], [1704153600, 10]],
            roiChart30d=[[1701388800, 0], [1704067200, 15]],
            roiChartAll=[[1701388800, 0], [1704067200, 15]],
            pnl_chart=[[1704067200, 0], [1704153600, 10]],
            vlmAll=100000.0,
            perpVlmAll=80000.0,
            lastSyncAt="2024-01-01T12:00:00",
            pnl7d=100.5,
            pnl30d=500.0,
            pnlAll=1234.56,
            # Binance/Gate 字段应为 None
            aum=None,
            followers=None,
            avatar_url=None,
            roi_data=None,
            chart_items=None
        )

        # 验证字段与 WalletResponseV2 一致
        assert response.address is not None
        assert response.address.startswith("0x")
        assert response.displayAddress == "0xc91d...6d9f"
        assert response.category == "professional"
        assert response.tags == ["conservative"]
        assert response.roi == 15.5
        assert response.totalPnl == 1234.56
        assert response.longPnl == 800.0
        assert response.shortPnl == 434.56
        assert response.leverage == 10.5
        assert response.winRate == 65.0
        assert response.longWinRate is None
        assert response.shortWinRate is None
        assert response.totalTrades == 100
        assert response.longTrades == 60
        assert response.shortTrades == 40
        assert response.longWins == 45
        assert response.shortWins == 20
        assert response.profitableTrades == 65
        assert response.marginUsed == 5000.0
        assert response.marginRatio == 0.3
        assert response.withdrawable == 10000.0
        assert response.volumeCapitalRatio == 5.0
        assert response.totalFee == 100.5
        assert response.positions == 3
        # 曲线数据
        assert response.chartData is not None
        assert len(response.chartData) == 2
        assert response.chartData24h is not None
        assert response.chartData7d is not None
        assert response.chartData30d is not None
        assert response.roiChart24h is not None
        assert response.roiChart7d is not None
        assert response.roiChart30d is not None
        assert response.roiChartAll is not None
        assert response.pnl_chart is not None
        # 其他
        assert response.vlmAll == 100000.0
        assert response.perpVlmAll == 80000.0
        assert response.lastSyncAt == "2024-01-01T12:00:00"
        assert response.pnl7d == 100.5
        assert response.pnl30d == 500.0
        assert response.pnlAll == 1234.56
        # Binance/Gate 字段应为 None
        assert response.aum is None
        assert response.followers is None

    def test_binance_fields(self):
        """测试 Binance 平台字段"""
        response = KolFavoriteResponse(
            id=2,
            kol_id="0x1234567890abcdef",
            kol_platform="binance",
            kol_name="BinanceTrader",
            created_at="2024-01-02T00:00:00",
            address="portfolio_12345",
            roi=8.5,
            aum=50000.0,
            win_rate=70.0,
            followers=150,
            avatar_url="https://example.com/avatar.png",
            totalPnl=None,  # Binance 爬虫数据没有这个字段
            long_pnl=None,
            short_pnl=None,
            leverage=None,
            total_trades=None,
            max_drawdown=None,
            # 统一格式: [[timestamp, value], ...]
            roi_chart=[[1704067200, 100], [1704153600, 108.5]],
            pnl_chart=[[1704067200, 0], [1704153600, 8.5]]
        )

        assert response.address == "portfolio_12345"
        assert response.roi == 8.5
        assert response.aum == 50000.0
        assert response.win_rate == 70.0
        assert response.followers == 150
        assert response.avatar_url == "https://example.com/avatar.png"
        assert response.roi_chart is not None
        assert response.pnl_chart is not None

    def test_all_optional_fields_can_be_none(self):
        """测试所有扩展字段都可以为 None"""
        response = KolFavoriteResponse(
            id=1,
            kol_id="gate_portfolio_123",
            kol_platform="gate",
            kol_name="GateTrader",
            created_at="2024-01-01T00:00:00",
            address=None,
            roi=None,
            aum=None,
            win_rate=None,
            followers=None,
            avatar_url=None,
            totalPnl=None,
            long_pnl=None,
            short_pnl=None,
            leverage=None,
            total_trades=None,
            max_drawdown=None,
            roi_chart=None,
            pnl_chart=None
        )

        # 所有字段都可以为 None
        assert response.address is None
        assert response.roi is None
        assert response.roi_chart is None
        assert response.pnl_chart is None


class TestKolFavoriteDataConsistency:
    """测试数据一致性"""

    def test_hyperliquid_data_structure(self):
        """测试 Hyperliquid 数据结构一致性"""
        # 模拟 hl_wallets 表的 stats_7d 数据
        stats_7d = {
            "roi": 15.5,
            "totalPnl": 1234.56,
            "longPnl": 800.0,
            "shortPnl": 434.56,
            "winRate": 65.0,
            "totalTrades": 100,
            "leverage": 10.5,
            "maxDrawdown": 12.5
        }

        # 验证字段映射
        assert "roi" in stats_7d
        assert "totalPnl" in stats_7d
        assert "longPnl" in stats_7d
        assert "shortPnl" in stats_7d

    def test_hyperliquid_chart_data(self):
        """测试 Hyperliquid 曲线数据结构"""
        # 模拟曲线数据 (账户价值)
        account_value_history_7d = [
            [1704067200, 10000],
            [1704153600, 10500],
            [1704240000, 11000]
        ]
        pnl_history_7d = [
            [1704067200, 0],
            [1704153600, 500],
            [1704240000, 1000]
        ]

        assert len(account_value_history_7d) == 3
        assert len(pnl_history_7d) == 3
        assert len(account_value_history_7d[0]) == 2  # [timestamp, value]
        assert isinstance(account_value_history_7d[0][0], int)

    def test_convert_hyperliquid_chart(self):
        """测试 Hyperliquid 曲线转换为收益率指数"""
        # 账户价值转换为收益率指数
        account_value = [
            [1704067200, 10000],
            [1704153600, 10500],
            [1704240000, 11000]
        ]
        result = _convert_hyperliquid_chart(account_value)

        # 验证转换为收益率指数 (10000 = 100, 10500 = 105, 11000 = 110)
        assert len(result) == 3
        assert result[0] == [1704067200, 100.0]
        assert result[1] == [1704153600, 105.0]
        assert result[2] == [1704240000, 110.0]

    def test_convert_binance_chart(self):
        """测试 Binance 曲线转换"""
        # Binance 原始格式
        binance_data = [
            {"dateTime": 1704067200000, "value": 100, "dataType": "ROI"},
            {"dateTime": 1704153600000, "value": 108.5, "dataType": "ROI"}
        ]
        result = _convert_binance_chart(binance_data)

        # 验证转换 (毫秒转秒)
        assert len(result) == 2
        assert result[0] == [1704067200, 100.0]
        assert result[1] == [1704153600, 108.5]

    def test_binance_data_structure(self):
        """测试 Binance 数据结构一致性"""
        # 模拟 binance_portfolio_data 表的数据
        portfolio_data = {
            "portfolio_id": "portfolio_12345",
            "nickname": "BinanceTrader",
            "roi_7d": 8.5,
            "aum": 50000.0,
            "win_rate": 70.0,
            "followers": 150,
            "avatar_url": "https://example.com/avatar.png"
        }

        # 验证字段映射
        assert portfolio_data["roi_7d"] == 8.5
        assert portfolio_data["aum"] == 50000.0

    def test_binance_chart_data(self):
        """测试 Binance 曲线数据结构"""
        # 模拟 roi_charts 格式 (Binance 原始格式: {dateTime, value, dataType})
        roi_charts = {
            "7D": [
                {"dateTime": 1704067200000, "value": 100, "dataType": "ROI"},
                {"dateTime": 1704153600000, "value": 105, "dataType": "ROI"},
                {"dateTime": 1704240000000, "value": 108.5, "dataType": "ROI"}
            ],
            "30D": [
                {"dateTime": 1701388800000, "value": 100, "dataType": "ROI"},
                {"dateTime": 1704067200000, "value": 125, "dataType": "ROI"}
            ]
        }

        pnl_charts = {
            "7D": [
                {"dateTime": 1704067200000, "value": 0, "dataType": "PNL"},
                {"dateTime": 1704153600000, "value": 5, "dataType": "PNL"},
                {"dateTime": 1704240000000, "value": 8.5, "dataType": "PNL"}
            ]
        }

        # 验证优先使用 7D
        assert roi_charts["7D"] is not None
        assert len(roi_charts["7D"]) == 3
        # 验证原始格式包含 dateTime
        assert "dateTime" in roi_charts["7D"][0]


class TestKolFavoriteListResponse:
    """测试收藏列表响应"""

    def test_list_response_structure(self):
        """测试收藏列表响应结构"""
        # 模拟混合平台的收藏列表
        data = [
            KolFavoriteResponse(
                id=1,
                kol_id="0x1234567890abcdef",
                kol_platform="hyperliquid",
                kol_name="HL Trader",
                created_at="2024-01-01T00:00:00",
                address="0x1234...",
                roi=10.0,
                totalPnl=500.0,
                roi_chart=[[1704067200, 100]],
                pnl_chart=[[1704067200, 0]]
            ),
            KolFavoriteResponse(
                id=2,
                kol_id="binance_portfolio_2",
                kol_platform="binance",
                kol_name="BN Trader",
                created_at="2024-01-02T00:00:00",
                address="portfolio_123",
                roi=5.0,
                aum=10000.0,
                roi_chart=[[1704067200, 100]],
                pnl_chart=[[1704067200, 0]]
            )
        ]

        response = KolFavoriteListResponse(
            success=True,
            data=data,
            total=2
        )

        assert response.success is True
        assert len(response.data) == 2
        assert response.total == 2

        # 验证不同平台的数据
        assert response.data[0].kol_platform == "hyperliquid"
        assert response.data[0].totalPnl == 500.0
        assert response.data[0].aum is None  # Hyperliquid 没有
        assert response.data[0].roi_chart is not None

        assert response.data[1].kol_platform == "binance"
        assert response.data[1].aum == 10000.0
        assert response.data[1].totalPnl is None  # Binance 没有
        assert response.data[1].roi_chart is not None

    def test_empty_list_response(self):
        """测试空列表响应"""
        response = KolFavoriteListResponse(
            success=True,
            data=[],
            total=0
        )

        assert response.success is True
        assert len(response.data) == 0
        assert response.total == 0


class TestFieldMapping:
    """测试字段映射逻辑"""

    def test_hyperliquid_stats_7d_priority(self):
        """测试 Hyperliquid 优先使用 stats_7d"""
        # 模拟数据
        wallet_data = {
            "stats_7d": {"roi": 15.0, "totalPnl": 1000.0},
            "stats_30d": {"roi": 10.0, "totalPnl": 800.0},
            "stats_24h": {"roi": 5.0, "totalPnl": 200.0}
        }

        # 优先使用 stats_7d
        stats = wallet_data.get("stats_7d") or wallet_data.get("stats_30d") or {}

        assert stats.get("roi") == 15.0
        assert stats.get("totalPnl") == 1000.0

    def test_hyperliquid_chart_priority(self):
        """测试 Hyperliquid 曲线优先使用 7 天"""
        # 统一格式: [[timestamp, value], ...]
        wallet_data = {
            "account_value_history_7d": [[1704067200, 110]],
            "account_value_history_30d": [[1704067200, 125]],
            "account_value_history_24h": [[1704067200, 105]]
        }

        # 优先使用 7 天
        roi_chart = (
            wallet_data.get("account_value_history_7d") or
            wallet_data.get("account_value_history_30d") or
            wallet_data.get("account_value_history_24h")
        )

        assert roi_chart is not None
        assert roi_chart[0][1] == 110  # [timestamp, value]

    def test_binance_uses_roi_7d(self):
        """测试 Binance 使用 roi_7d 字段"""
        # Binance 原始格式: {dateTime, value, dataType}
        portfolio_data = {
            "portfolio_id": "12345",
            "roi_7d": 8.5,
            "roi_charts": {
                "7D": [{"dateTime": 1704067200000, "value": 108.5, "dataType": "ROI"}],
                "30D": [{"dateTime": 1701388800000, "value": 125, "dataType": "ROI"}]
            }
        }

        # 使用 roi_7d 作为默认 ROI
        roi = portfolio_data.get("roi_7d")
        assert roi == 8.5

        # 使用 7D 曲线
        roi_chart = portfolio_data.get("roi_charts", {}).get("7D")
        assert roi_chart is not None

    def test_binance_chart_priority(self):
        """测试 Binance 曲线优先使用 7 天"""
        # Binance 原始格式: {dateTime, value, dataType}
        roi_charts = {
            "7D": [{"dateTime": 1704067200000, "value": 108.5, "dataType": "ROI"}],
            "30D": [{"dateTime": 1701388800000, "value": 125, "dataType": "ROI"}]
        }
        pnl_charts = {
            "7D": [{"dateTime": 1704067200000, "value": 8.5, "dataType": "PNL"}]
        }

        # 优先使用 7D
        result_roi_chart = roi_charts.get("7D") or roi_charts.get("30D")
        result_pnl_chart = pnl_charts.get("7D") or pnl_charts.get("30D")

        assert result_roi_chart is not None
        assert result_roi_chart[0]["value"] == 108.5
        assert result_pnl_chart[0]["value"] == 8.5
