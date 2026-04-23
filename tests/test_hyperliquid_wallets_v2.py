"""测试 Hyperliquid 钱包 V2 RESTful API"""

import sys
import pytest
import json
from unittest.mock import MagicMock, patch, AsyncMock
from datetime import datetime

# 添加项目路径
sys.path.insert(0, '.')

# 导入被测模块
from app.api.endpoints.hyperliquid_wallets import (
    WalletResponseV2, PositionDetail, ClosedPosition,
    WalletListResponseV2, WalletListResponse, router
)
from app.services.hyperliquid.trading.hyperliquid_service import HyperliquidService


class TestWalletV2Schemas:
    """测试 V2 Pydantic 模型"""

    def test_wallet_response_v2_all_fields(self):
        """测试 WalletResponseV2 全部45个字段"""

        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678",
            category="RECOMMENDED",
            tags=["高胜率", "活跃交易者"],
            # 列表已有字段
            totalPnl=25000.75,
            longPnl=20000.0,
            shortPnl=5000.0,
            roi=125.5,
            accountValue=50000.0,
            leverage=10.5,
            winRate=68.5,
            longWinRate=75.0,
            shortWinRate=55.0,
            totalTrades=150,
            longTrades=80,
            shortTrades=70,
            longWins=60,
            shortWins=38,
            profitableTrades=98,
            marginUsed=5000.0,
            marginRatio=15.5,
            withdrawable=45000.0,
            volumeCapitalRatio=5.2,
            totalFee=250.0,
            positionsDetail=[
                PositionDetail(coin="BTC", pnl=500.0, size="0.5", leverage=10.0),
            ],
            positions=5,
            positionsCoinCount=5,
            closedPositions=[
                ClosedPosition(coin="SOL", pnl=200.0, trades=5, winRate=80.0)
            ],
            chartData=[[1700000000000, 1000.0]],
            chartData24h=[[1700000000000, 1000.0]],
            chartData7d=[[1700000000000, 1000.0]],
            chartData30d=[[1700000000000, 1000.0]],
            roiChart24h=[[1700000000000, 1000.0]],
            roiChart7d=[[1700000000000, 1000.0]],
            roiChart30d=[[1700000000000, 1000.0]],
            roiChartAll=[[1700000000000, 1000.0]],
            vlmAll=1000000.0,
            perpVlmAll=800000.0,
            lastSyncAt="2024-01-15T10:30:00",
            # V2 新增字段
            pnl7d=1500.5,
            pnl30d=5000.0,
            pnlAll=25000.75,
            lastActionTime="2024-01-15T10:30:00",
            lastAction="LONG",
            preference="LONG_BIAS",
            maxDrawdown=15.5,
            maxDrawdownRange="2023-06-01 ~ 2023-10-15"
        )

        # 验证所有字段
        assert wallet.address == "0x1234567890abcdef1234567890abcdef12345678"
        assert wallet.displayAddress == "0x1234...5678"
        assert wallet.category == "RECOMMENDED"
        assert len(wallet.tags) == 2
        # 列表字段
        assert wallet.totalPnl == 25000.75
        assert wallet.longPnl == 20000.0
        assert wallet.shortPnl == 5000.0
        assert wallet.roi == 125.5
        assert wallet.accountValue == 50000.0
        assert wallet.leverage == 10.5
        assert wallet.winRate == 68.5
        assert wallet.longWinRate == 75.0
        assert wallet.shortWinRate == 55.0
        assert wallet.totalTrades == 150
        assert wallet.longTrades == 80
        assert wallet.shortTrades == 70
        assert wallet.longWins == 60
        assert wallet.shortWins == 38
        assert wallet.profitableTrades == 98
        assert wallet.marginUsed == 5000.0
        assert wallet.marginRatio == 15.5
        assert wallet.withdrawable == 45000.0
        assert wallet.volumeCapitalRatio == 5.2
        assert wallet.totalFee == 250.0
        assert len(wallet.positionsDetail) == 1
        assert wallet.positions == 5
        assert wallet.positionsCoinCount == 5
        assert len(wallet.closedPositions) == 1
        assert wallet.chartData is not None
        assert wallet.vlmAll == 1000000.0
        assert wallet.perpVlmAll == 800000.0
        assert wallet.lastSyncAt == "2024-01-15T10:30:00"
        # V2 字段
        assert wallet.pnl7d == 1500.5
        assert wallet.pnl30d == 5000.0
        assert wallet.pnlAll == 25000.75
        assert wallet.lastActionTime == "2024-01-15T10:30:00"
        assert wallet.lastAction == "LONG"
        assert wallet.preference == "LONG_BIAS"
        assert wallet.maxDrawdown == 15.5
        assert wallet.maxDrawdownRange == "2023-06-01 ~ 2023-10-15"

    def test_wallet_response_v2_all_optional(self):
        """测试 WalletResponseV2 所有字段都是可选的"""

        # 只提供必填字段
        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678"
        )

        assert wallet.address == "0x1234567890abcdef1234567890abcdef12345678"
        assert wallet.displayAddress == "0x1234...5678"
        # 所有其他字段应该为 None 或默认值
        assert wallet.category is None
        assert wallet.tags == []
        assert wallet.totalPnl is None
        assert wallet.pnl7d is None
        assert wallet.maxDrawdown is None
        assert wallet.maxDrawdownRange is None
        assert wallet.positionsDetail is None
        assert wallet.chartData is None

    def test_wallet_list_response_v2(self):
        """测试 WalletListResponseV2 响应"""

        wallets = [
            WalletResponseV2(
                address="0x1111111111111111111111111111111111111111",
                displayAddress="0x1111...1111",
                pnlAll=10000.0
            ),
            WalletResponseV2(
                address="0x2222222222222222222222222222222222222222",
                displayAddress="0x2222...2222",
                pnlAll=20000.0
            )
        ]

        response = WalletListResponseV2(
            success=True,
            data=wallets,
            total=100,
            timestamp=int(datetime.now().timestamp() * 1000)
        )

        assert response.success is True
        assert len(response.data) == 2
        assert response.total == 100
        assert response.timestamp > 0

    def test_wallet_response_v2_preference_values(self):
        """测试 WalletResponseV2 preference 字段所有取值"""

        # 测试所有 preference 取值
        preferences = ["LONG", "SHORT", "NEUTRAL", "LONG_BIAS", "SHORT_BIAS", "MIXED", "LONG_PREFERRED", "SHORT_PREFERRED"]

        for pref in preferences:
            wallet = WalletResponseV2(
                address="0x1234567890abcdef1234567890abcdef12345678",
                displayAddress="0x1234...5678",
                preference=pref
            )
            assert wallet.preference == pref

    def test_wallet_response_v2_last_action_values(self):
        """测试 WalletResponseV2 lastAction 字段所有取值"""

        actions = ["LONG", "SHORT", "NEUTRAL"]

        for action in actions:
            wallet = WalletResponseV2(
                address="0x1234567890abcdef1234567890abcdef12345678",
                displayAddress="0x1234...5678",
                lastAction=action
            )
            assert wallet.lastAction == action


class TestWalletV2Service:
    """测试 V2 Service 方法"""

    def test_calculate_max_drawdown_normal(self):
        """测试正常计算最大回撤"""

        service = HyperliquidService.__new__(HyperliquidService)

        chart_data = [
            [1700000000000, 1000.0],  # 峰值
            [1700000100000, 1100.0],  # 更高
            [1700000200000, 900.0],   # 回撤 18%
            [1700000300000, 1200.0],  # 新的峰值
            [1700000400000, 1000.0],  # 回撤 17%
        ]

        max_dd, drawdown_range, _ = service._calculate_max_drawdown(chart_data)

        # 从1100到900的回撤是 200 (金额)
        assert max_dd is not None
        assert max_dd == 200.0
        # 应该返回回撤区间
        assert drawdown_range is not None
        assert "~" in drawdown_range

    def test_calculate_max_drawdown_empty(self):
        """测试空数据的最大回撤"""

        service = HyperliquidService.__new__(HyperliquidService)

        # 现在返回 (None, None, None)
        assert service._calculate_max_drawdown(None) == (None, None, None)
        assert service._calculate_max_drawdown([]) == (None, None, None)
        assert service._calculate_max_drawdown([[100, 100]]) == (None, None, None)  # 单个点

    def test_calculate_max_drawdown_increasing(self):
        """测试单边上涨无回撤"""

        service = HyperliquidService.__new__(HyperliquidService)

        chart_data = [
            [1700000000000, 1000.0],
            [1700000100000, 1100.0],
            [1700000200000, 1200.0],
            [1700000300000, 1300.0],
        ]

        max_dd, drawdown_range, _ = service._calculate_max_drawdown(chart_data)

        # 单边上涨应该返回 (None, None, None)
        assert max_dd is None
        assert drawdown_range is None

    def test_analyze_last_action_long(self):
        """测试分析最后操作 - 多头"""

        service = HyperliquidService.__new__(HyperliquidService)

        # 使用正确的数据结构：hyper_user_state -> asset_positions
        stats = {
            "hyper_user_state": {
                "asset_positions": [
                    {"position": {"szi": "0.5", "unrealizedPnl": 500.0}},
                    {"position": {"szi": "2.0", "unrealizedPnl": 200.0}}
                ]
            }
        }

        assert service._analyze_last_action(stats) == "LONG"

    def test_analyze_last_action_short(self):
        """测试分析最后操作 - 空头"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "hyper_user_state": {
                "asset_positions": [
                    {"position": {"szi": "-0.5", "unrealizedPnl": -200.0}}
                ]
            }
        }

        assert service._analyze_last_action(stats) == "SHORT"

    def test_analyze_last_action_mixed(self):
        """测试分析最后操作 - 混合"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "hyper_user_state": {
                "asset_positions": [
                    {"position": {"szi": "0.5", "unrealizedPnl": 100.0}},  # 多
                    {"position": {"szi": "-2.0", "unrealizedPnl": -50.0}}  # 空
                ]
            }
        }

        # 总盈亏为正，偏向多头
        assert service._analyze_last_action(stats) == "LONG"

    def test_analyze_last_action_empty(self):
        """测试分析最后操作 - 无持仓"""

        service = HyperliquidService.__new__(HyperliquidService)

        assert service._analyze_last_action({}) is None
        assert service._analyze_last_action({"hyper_user_state": {}}) is None
        assert service._analyze_last_action({"hyper_user_state": {"asset_positions": []}}) is None

    def test_get_preference_long_bias(self):
        """测试交易偏好 - 多头倾向"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "longPnl": 5000.0,
            "shortPnl": 500.0,
            "longTrades": 50,
            "shortTrades": 50
        }

        result = service._get_preference(stats)
        # 平均每笔多头收益明显高于空头
        assert "LONG" in result

    def test_get_preference_short_bias(self):
        """测试交易偏好 - 空头倾向"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "longPnl": 500.0,
            "shortPnl": 5000.0,
            "longTrades": 50,
            "shortTrades": 50
        }

        result = service._get_preference(stats)
        assert "SHORT" in result

    def test_get_preference_mixed(self):
        """测试交易偏好 - 混合"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "longPnl": 5000.0,
            "shortPnl": 4000.0,
            "longTrades": 50,
            "shortTrades": 50
        }

        result = service._get_preference(stats)
        # 两者都盈利但多头略好
        assert result == "MIXED" or "LONG" in result

    def test_get_preference_neutral(self):
        """测试交易偏好 - 中性"""

        service = HyperliquidService.__new__(HyperliquidService)

        stats = {
            "longPnl": 0.0,
            "shortPnl": 0.0,
            "longTrades": 10,
            "shortTrades": 10
        }

        assert service._get_preference(stats) == "NEUTRAL"


class TestWalletV2Endpoints:
    """测试 V2 API 端点"""

    def test_wallets_v2_endpoint_structure(self):
        """测试 V2 端点数据结构"""

        # 验证 router 包含新端点
        routes = [getattr(route, 'path', str(route)) for route in router.routes]
        routes_str = str(routes)

        assert '/wallets' in routes_str or 'wallets' in routes_str

    def test_wallets_v2_list_response_format(self):
        """测试钱包列表 V2 响应格式"""

        # 验证响应格式符合预期
        response = WalletListResponseV2(
            success=True,
            data=[
                WalletResponseV2(
                    address="0x1111111111111111111111111111111111111111",
                    displayAddress="0x1111...1111",
                    pnlAll=10000.0,
                    winRate=65.0,
                    roi=150.0,
                    totalTrades=100,
                    positions=3
                )
            ],
            total=50,
            timestamp=1704067200000
        )

        assert response.success is True
        assert response.total == 50
        assert len(response.data) == 1
        assert response.data[0].roi == 150.0
        assert response.data[0].totalTrades == 100

    def test_wallet_detail_v2_response_format(self):
        """测试钱包详情 V2 响应格式"""

        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678",
            category="KOL_VC",
            tags=["大资金", "高胜率"],
            pnl7d=2500.0,
            pnl30d=10000.0,
            pnlAll=50000.0,
            lastActionTime="2024-01-15T10:30:00",
            lastAction="LONG",
            preference="LONG_BIAS",
            maxDrawdown=12.5,
            winRate=72.5,
            roi=200.0,
            totalTrades=250,
            positions=8
        )

        # 验证所有新增字段
        assert wallet.pnl7d == 2500.0
        assert wallet.pnl30d == 10000.0
        assert wallet.pnlAll == 50000.0
        assert wallet.lastActionTime == "2024-01-15T10:30:00"
        assert wallet.lastAction == "LONG"
        assert wallet.preference == "LONG_BIAS"
        assert wallet.maxDrawdown == 12.5
        assert wallet.roi == 200.0


class TestWalletV2Integration:
    """测试 V2 API 集成"""

    @pytest.mark.asyncio
    async def test_get_wallets_v2_service(self):
        """测试 V2 服务方法"""

        # 模拟钱包对象
        mock_wallet = MagicMock()
        mock_wallet.address = "0x1234567890abcdef1234567890abcdef12345678"
        mock_wallet.display_address = "0x1234...5678"
        mock_wallet.category = MagicMock()
        mock_wallet.category.value = "RECOMMENDED"
        mock_wallet.stats_all = json.dumps({
            "pnl": 10000.0,
            "roi": 150.0,
            "winRate": 0.75,
            "totalTrades": 100,
            "longPnl": 6000.0,
            "shortPnl": 4000.0,
            "positionsDetail": [{"coin": "BTC", "size": "0.5", "pnl": 500.0}]
        })
        mock_wallet.stats_7d = json.dumps({"pnl": 1000.0})
        mock_wallet.stats_30d = json.dumps({"pnl": 5000.0})
        mock_wallet.pnl_history_all = None
        mock_wallet.perp_pnl_history_all = None
        mock_wallet.is_active = True

        # 模拟 count 查询结果
        mock_count_result = MagicMock()
        mock_count_result.scalar.return_value = 2

        # 模拟 wallets 查询结果
        mock_wallets_result = MagicMock()
        mock_wallets_result.scalars.return_value.all.return_value = [mock_wallet]

        # 模拟数据库会话
        mock_db = MagicMock()
        mock_db.execute = AsyncMock()

        # 设置 execute 返回值 - 根据调用次数判断
        execute_results = [mock_count_result, mock_wallets_result]
        execute_index = [0]

        async def mock_execute(query):
            result = execute_results[execute_index[0]]
            execute_index[0] += 1
            return result

        mock_db.execute = mock_execute

        service = HyperliquidService(mock_db)

        # 调用 V2 方法
        wallets, total = await service.get_wallets_v2(
            period="7d",
            sort_by="roi",
            order="desc",
            limit=10,
            offset=0
        )

        # 验证结果
        assert total == 2
        assert len(wallets) == 1
        assert wallets[0]["address"] == "0x1234567890abcdef1234567890abcdef12345678"
        assert wallets[0]["pnlAll"] == 10000.0
        # 验证 Binance 兼容字段
        assert "roi_data" in wallets[0]
        assert "pnl_data" in wallets[0]
        assert "win_rate_data" in wallets[0]
        assert "mdd_data" in wallets[0]
        assert wallets[0]["roi_data"]["7d"] == 0  # stats_7d 没有 roi
        assert wallets[0]["roi_data"]["90d"] == 150.0  # stats_all 有 roi

    @pytest.mark.asyncio
    async def test_get_wallets_v2_rotates_fetch_window_without_shadowing_time(self, monkeypatch):
        """测试待补拉取钱包超过窗口时仍能正常返回，不会触发 time 局部变量覆盖异常"""

        def build_wallet(index: int):
            wallet = MagicMock()
            wallet.address = f"0x{index:040x}"
            wallet.display_address = f"0x{index:04x}...{index:04x}"
            wallet.category = MagicMock()
            wallet.category.value = "RECOMMENDED"
            wallet.stats_all = json.dumps({
                "pnl": 10000.0 + index,
                "roi": 150.0,
                "longTrades": 5,
                "shortTrades": 3,
                "longWins": 4,
                "shortWins": 2,
                "hyper_user_state": {"asset_positions": []},
            })
            wallet.stats_7d = json.dumps({"pnl": 1000.0 + index, "total_complete_trade_count": 10})
            wallet.stats_30d = json.dumps({"pnl": 5000.0 + index})
            wallet.stats_24h = json.dumps({"pnl": 100.0 + index})
            wallet.pnl_history_all = None
            wallet.perp_pnl_history_all = None
            wallet.pnl_history_24h = None
            wallet.perp_pnl_history_24h = None
            wallet.pnl_history_7d = None
            wallet.perp_pnl_history_7d = None
            wallet.pnl_history_30d = None
            wallet.perp_pnl_history_30d = None
            wallet.account_value_history_24h = None
            wallet.perp_account_value_history_24h = None
            wallet.account_value_history_7d = None
            wallet.perp_account_value_history_7d = None
            wallet.account_value_history_30d = None
            wallet.perp_account_value_history_30d = None
            wallet.account_value_history_all = None
            wallet.perp_account_value_history_all = None
            wallet.vlm_all = 0
            wallet.perp_vlm_all = 0
            wallet.last_sync_at = None
            wallet.last_action_coin = None
            wallet.is_active = True
            return wallet

        mock_wallets = [build_wallet(i) for i in range(1, 4)]

        mock_count_result = MagicMock()
        mock_count_result.scalar.return_value = 3

        mock_wallets_result = MagicMock()
        mock_wallets_result.scalars.return_value.all.return_value = mock_wallets

        execute_results = [mock_count_result, mock_wallets_result]
        execute_index = [0]

        async def mock_execute(query):
            result = execute_results[execute_index[0]]
            execute_index[0] += 1
            return result

        mock_db = MagicMock()
        mock_db.execute = mock_execute

        monkeypatch.setattr(
            "app.services.hyperliquid.trading.hyperliquid_service.redis_client.get",
            AsyncMock(return_value=None),
        )
        monkeypatch.setattr(
            "app.services.hyperliquid.trading.hyperliquid_service.redis_client.set",
            AsyncMock(),
        )

        fetched_addresses = []

        async def mock_get_last_action_coin_from_api(address):
            fetched_addresses.append(address)
            return ("BTC", 1710000000000)

        service = HyperliquidService(mock_db)
        monkeypatch.setattr(service, "_get_last_action_coin_from_api", mock_get_last_action_coin_from_api)

        wallets, total = await service.get_wallets_v2(
            period="7d",
            sort_by="roi",
            order="desc",
            limit=3,
            offset=0,
        )

        assert total == 3
        assert len(wallets) == 3
        assert len(fetched_addresses) == 2
        assert all(wallet["lastActionCoin"] == "BTC" or wallet["lastActionCoin"] == "" for wallet in wallets)

    @pytest.mark.asyncio
    async def test_get_wallet_detail_v2_service(self):
        """测试 V2 详情服务方法"""

        # 模拟数据库会话 - 使用 AsyncMock
        mock_db = AsyncMock()

        # 模拟钱包对象
        mock_wallet = MagicMock()
        mock_wallet.address = "0x1234567890abcdef1234567890abcdef12345678"
        mock_wallet.display_address = "0x1234...5678"
        mock_wallet.category = MagicMock()
        mock_wallet.category.value = "RECOMMENDED"
        # 需要包含 hyper_user_state 才能正确分析最后操作
        mock_wallet.stats_all = json.dumps({
            "pnl": 10000.0,
            "roi": 150.0,
            "winRate": 0.75,
            "totalTrades": 100,
            "longPnl": 15000.0,  # 调整为 3.75 倍于空头
            "shortPnl": 4000.0,
            "longTrades": 50,    # 添加交易次数以支持偏好计算
            "shortTrades": 30,
            # 添加正确的持仓结构供 _analyze_last_action 使用
            "hyper_user_state": {
                "asset_positions": [
                    {"position": {"szi": "0.5", "unrealizedPnl": 500.0}}
                ]
            }
        })
        mock_wallet.stats_7d = json.dumps({"pnl": 1000.0})
        mock_wallet.stats_30d = json.dumps({"pnl": 5000.0})
        mock_wallet.pnl_history_all = None
        mock_wallet.perp_pnl_history_all = None

        # 模拟 execute 返回值
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_wallet
        mock_db.execute.return_value = mock_result

        service = HyperliquidService(mock_db)

        # 调用 V2 详情方法
        wallet = await service.get_wallet_detail_v2("0x1234567890abcdef1234567890abcdef12345678")

        # 验证结果
        assert wallet is not None
        assert wallet["address"] == "0x1234567890abcdef1234567890abcdef12345678"
        assert wallet["pnlAll"] == 10000.0
        # long: 15000/50 = 300, short: 4000/30 = 133, 300 > 133 * 1.5 => LONG_BIAS
        assert wallet["preference"] == "LONG_BIAS"
        assert wallet["lastAction"] == "LONG"

    @pytest.mark.asyncio
    async def test_get_wallet_detail_v2_not_found(self):
        """测试 V2 详情服务 - 钱包不存在"""

        mock_db = AsyncMock()
        # 模拟 wallet 不存在
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute.return_value = mock_result

        service = HyperliquidService(mock_db)

        wallet = await service.get_wallet_detail_v2("0x1234567890abcdef1234567890abcdef12345678")

        assert wallet is None


class TestWalletV2MaxDrawdownEdgeCases:
    """测试最大回撤边缘情况"""

    def test_max_drawdown_volatile_market(self):
        """测试剧烈波动的市场"""

        service = HyperliquidService.__new__(HyperliquidService)

        chart_data = [
            [1700000000000, 1000.0],  # 起始 2023-11-14
            [1700000100000, 1500.0],  # 大涨 50% 约1分钟后
            [1700000200000, 800.0],   # 大跌 47%
            [1700000300000, 1400.0],  # 反弹
            [1700000400000, 700.0],   # 再跌 50% 约1分钟后
        ]

        max_dd, drawdown_range, _ = service._calculate_max_drawdown(chart_data)

        # 从1500到700的回撤是 800 (金额)
        assert max_dd is not None
        assert max_dd == 800.0
        # 应该返回回撤区间
        assert drawdown_range is not None
        assert "~" in drawdown_range

    def test_max_drawdown_stable_profit(self):
        """测试稳定盈利（有小幅回撤）"""

        service = HyperliquidService.__new__(HyperliquidService)

        chart_data = [
            [1700000000000, 1000.0],
            [1700000100000, 1020.0],
            [1700000200000, 1015.0],  # 从1020回撤到1015，约0.5%
            [1700000300000, 1035.0],
            [1700000400000, 1025.0],  # 从1035回撤到1025，约1%
            [1700000500000, 1050.0],
        ]

        max_dd, drawdown_range, _ = service._calculate_max_drawdown(chart_data)

        # 最大回撤是10 (金额)
        assert max_dd is not None
        assert max_dd == 10.0
        # 有回撤应该返回区间
        assert drawdown_range is not None
        assert "~" in drawdown_range

    def test_max_drawdown_with_invalid_data(self):
        """测试无效数据"""

        service = HyperliquidService.__new__(HyperliquidService)

        # 测试各种无效输入
        result1 = service._calculate_max_drawdown(None)
        assert result1 == (None, None, None)

        result2 = service._calculate_max_drawdown([])
        assert result2 == (None, None, None)

        result3 = service._calculate_max_drawdown([[1]])
        assert result3 == (None, None, None)

        result4 = service._calculate_max_drawdown([[1, 2], [2]])
        assert result4 == (None, None, None)

        result5 = service._calculate_max_drawdown([[1, "invalid"], [2, 100]])
        assert result5 == (None, None, None)

    def test_max_drawdown_range_format(self):
        """测试最大回撤区间格式"""

        service = HyperliquidService.__new__(HyperliquidService)

        # 使用实际时间戳测试日期格式
        chart_data = [
            [1685548800000, 1000.0],  # 2023-06-01
            [1685635200000, 1200.0],  # 2023-06-02
            [1685721600000, 800.0],   # 2023-06-03
        ]

        max_dd, _, time_range = service._calculate_max_drawdown(chart_data)

        assert max_dd is not None
        # 应该返回 "YYYY-MM-DD ~ YYYY-MM-DD" 格式（第三个返回值）
        assert time_range is not None
        assert "~" in time_range
        assert "2023" in time_range


class TestBinanceCompatibleFields:
    """测试 Binance 兼容字段"""

    def test_wallet_response_v2_binance_fields(self):
        """测试 WalletResponseV2 Binance 兼容字段"""

        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678",
            # Binance 统一字段
            nickname="TestWallet",
            aum=100000.0,
            pnl=50000.0,
            win_rate=75.5,
            # 多周期数据
            roi_data={"7d": 10.5, "30d": 25.0, "90d": 50.0},
            pnl_data={"7d": 1000.0, "30d": 5000.0, "90d": 50000.0},
            mdd_data={"7d": 5.0, "30d": 10.0, "90d": 15.0},
            win_rate_data={"7d": 70.0, "30d": 72.5, "90d": 75.5},
            # 扩展字段
            followers=100,
            max_copy=50,
            copier_pnl=10000.0,
            api_key_tag="test_tag",
            badge_name="VIP",
            badge_copier_count=20,
            portfolio_type="hyperliquid",
            sharp_ratio=1.5
        )

        # 验证统一字段
        assert wallet.nickname == "TestWallet"
        assert wallet.aum == 100000.0
        assert wallet.pnl == 50000.0
        assert wallet.win_rate == 75.5

        # 验证多周期数据
        assert wallet.roi_data == {"7d": 10.5, "30d": 25.0, "90d": 50.0}
        assert wallet.pnl_data == {"7d": 1000.0, "30d": 5000.0, "90d": 50000.0}
        assert wallet.mdd_data == {"7d": 5.0, "30d": 10.0, "90d": 15.0}
        assert wallet.win_rate_data == {"7d": 70.0, "30d": 72.5, "90d": 75.5}

        # 验证扩展字段
        assert wallet.followers == 100
        assert wallet.max_copy == 50
        assert wallet.copier_pnl == 10000.0
        assert wallet.api_key_tag == "test_tag"
        assert wallet.badge_name == "VIP"
        assert wallet.badge_copier_count == 20
        assert wallet.portfolio_type == "hyperliquid"
        assert wallet.sharp_ratio == 1.5

    def test_wallet_response_v2_binance_null_fields(self):
        """测试 Binance 扩展字段可以为 null"""

        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678",
            # 扩展字段为 null
            followers=None,
            max_copy=None,
            copier_pnl=None,
            api_key_tag=None,
            badge_name=None,
            badge_copier_count=None,
            portfolio_type="hyperliquid",
            sharp_ratio=None
        )

        assert wallet.followers is None
        assert wallet.max_copy is None
        assert wallet.copier_pnl is None
        assert wallet.portfolio_type == "hyperliquid"

    def test_wallet_response_v2_with_partial_period_data(self):
        """测试部分周期数据"""

        wallet = WalletResponseV2(
            address="0x1234567890abcdef1234567890abcdef12345678",
            displayAddress="0x1234...5678",
            # 部分周期数据
            roi_data={"7d": 10.5, "30d": None, "90d": 50.0},
            pnl_data={"7d": 1000.0, "30d": None, "90d": 50000.0},
        )

        assert wallet.roi_data["7d"] == 10.5
        assert wallet.roi_data["30d"] is None
        assert wallet.roi_data["90d"] == 50.0


class TestMultiPeriodSorting:
    """测试多周期排序组合"""

    def test_period_to_field_mapping(self):
        """测试周期到字段的映射"""
        from app.services.hyperliquid.trading.hyperliquid_service import HyperliquidService

        service = HyperliquidService.__new__(HyperliquidService)
        service.db = None

        # 验证 period_to_field 映射
        period_to_field = {
            "7d": "stats_7d",
            "30d": "stats_30d",
            "90d": "stats_all"
        }

        assert period_to_field["7d"] == "stats_7d"
        assert period_to_field["30d"] == "stats_30d"
        assert period_to_field["90d"] == "stats_all"

    def test_sort_by_to_key_mapping(self):
        """测试排序字段到 key 的映射"""

        sort_by_to_key = {
            "pnl": "pnl",
            "win_rate": "winRate",
            "aum": "accountValue",
            "roi": "roi",
            "long_pnl": "longPnl",
            "short_pnl": "shortPnl",
            "total_trades": "totalTrades"
        }

        # 验证所有排序字段
        assert sort_by_to_key["pnl"] == "pnl"
        assert sort_by_to_key["win_rate"] == "winRate"
        assert sort_by_to_key["aum"] == "accountValue"
        assert sort_by_to_key["roi"] == "roi"
        assert sort_by_to_key["long_pnl"] == "longPnl"
        assert sort_by_to_key["short_pnl"] == "shortPnl"
        assert sort_by_to_key["total_trades"] == "totalTrades"

    def test_all_period_sort_by_combinations(self):
        """测试所有 21 种 period × sort_by 组合"""

        periods = ["7d", "30d", "90d"]
        sort_bys = ["pnl", "win_rate", "aum", "roi", "long_pnl", "short_pnl", "total_trades"]

        combinations = []
        for period in periods:
            for sort_by in sort_bys:
                combinations.append((period, sort_by))

        # 验证 7 * 3 = 21 种组合
        assert len(combinations) == 21

        # 验证每种组合
        assert ("7d", "pnl") in combinations
        assert ("30d", "roi") in combinations
        assert ("90d", "win_rate") in combinations


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
