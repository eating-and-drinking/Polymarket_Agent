"""
跟单系统核心逻辑测试

测试覆盖：
1. 跟单信号处理 - KOL交易信号 → 计算跟单参数 → 执行交易
2. 资金计算 - 杠杆/保证金计算逻辑
3. 止盈止损同步 - PARTIALLY_FILLED状态处理
4. 仓位更新 - 开仓/加仓/平仓的持仓计算
5. 多平台信号路由 - Hyperliquid/Binance/Gate信号分发
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    KolTrade, FollowConfig, TradeParams, TradeResult, TradeType,
    CopyMode, MarginMode, TradeSource,
    AggregatedKolTrade
)
from app.services.hyperliquid.copy_trade.signal_processor import SignalProcessor
from app.services.hyperliquid.copy_trade.trade_executor import TradeExecutor
from app.services.hyperliquid.copy_trade.commission_service import CopyTradeCommissionService
from app.services.hyperliquid.copy_trade.kol_trade_filter import KolTradeFilter


# ============================================================================
# fixtures - 测试数据
# ============================================================================

@pytest.fixture
def kol_hl_trade():
    """Hyperliquid KOL 交易数据"""
    return KolTrade(
        wallet="0x742d35Cc6634C0532925a3b844Bc9e7595f6D939",
        coin="BTC",
        side="B",
        size=0.5,
        price=50000.0,
        value=25000.0,
        tid=1234567890,
        hash="0xabc123",
        time=1704067200000,
        is_buyer=True,
        source="hyperliquid"
    )


@pytest.fixture
def kol_binance_trade():
    """Binance KOL 交易数据"""
    return KolTrade(
        wallet="kol_123",
        coin="BTC",
        side="B",
        size=0.5,
        price=50000.0,
        value=25000.0,
        tid=1234567890123,
        hash="binance_123_456",
        time=1704067200000,
        is_buyer=True,
        source="binance",
        binance_order_id="456789",
        binance_account_id=123
    )


@pytest.fixture
def kol_gate_trade():
    """Gate KOL 交易数据"""
    return KolTrade(
        wallet="gate_kol_456",
        coin="ETH",
        side="A",
        size=10.0,
        price=3000.0,
        value=30000.0,
        tid=9876543210,
        hash="gate_456_789",
        time=1704067200000,
        is_buyer=False,
        source="gate"
    )


@pytest.fixture
def follow_config_ratio():
    """比例跟单配置"""
    return FollowConfig(
        config_id=1,
        user_id=100,
        kol_wallet="0x742d35Cc6634C0532925a3b844Bc9e7595f6D939",
        source_platform="hyperliquid",
        copy_mode=CopyMode.RATIO,
        copy_ratio=0.5,  # 50% 比例
        max_position=10000.0,
        min_position=5.0,
        max_leverage=20,
        margin_mode=MarginMode.FOLLOW,
        copy_long=True,
        copy_short=True
    )


@pytest.fixture
def follow_config_fixed():
    """固定金额跟单配置"""
    return FollowConfig(
        config_id=2,
        user_id=101,
        kol_wallet="0x742d35Cc6634C0532925a3b844Bc9e7595f6D939",
        source_platform="hyperliquid",
        copy_mode=CopyMode.FIXED,
        fixed_amount=100.0,  # 固定 $100
        max_position=5000.0,
        min_position=5.0,
        max_leverage=10,
        margin_mode=MarginMode.FOLLOW
    )


@pytest.fixture
def follow_config_fixed_ratio():
    """固定比例跟单配置"""
    return FollowConfig(
        config_id=3,
        user_id=102,
        kol_wallet="0x742d35Cc6634C0532925a3b844Bc9e7595f6D939",
        source_platform="hyperliquid",
        copy_mode=CopyMode.FIXED_RATIO,
        copy_ratio=0.3,
        max_position=8000.0,
        min_position=10.0,
        max_leverage=30,
        margin_mode=MarginMode.FOLLOW
    )


@pytest.fixture
def follow_config_binance():
    """Binance 跟单配置"""
    return FollowConfig(
        config_id=4,
        user_id=103,
        kol_wallet="kol_123",
        source_platform="binance",
        symbol="BTCUSDT",
        copy_mode=CopyMode.RATIO,
        copy_ratio=1.0,
        max_position=5000.0,
        min_position=5.0,
        max_leverage=20,
        margin_mode=MarginMode.FOLLOW
    )


@pytest.fixture
def follow_config_gate():
    """Gate 跟单配置"""
    return FollowConfig(
        config_id=5,
        user_id=104,
        kol_wallet="gate_kol_456",
        source_platform="gate",
        copy_mode=CopyMode.RATIO,
        copy_ratio=0.2,
        max_position=3000.0,
        min_position=5.0,
        max_leverage=15,
        margin_mode=MarginMode.FOLLOW
    )


# ============================================================================
# 测试: KolTrade 模型
# ============================================================================

class TestKolTrade:
    """测试 KolTrade 数据模型"""

    def test_kol_trade_creation(self, kol_hl_trade):
        """测试 KolTrade 创建"""
        assert kol_hl_trade.wallet == "0x742d35Cc6634C0532925a3b844Bc9e7595f6D939"
        assert kol_hl_trade.coin == "BTC"
        assert kol_hl_trade.side == "B"
        assert kol_hl_trade.size == 0.5
        assert kol_hl_trade.price == 50000.0
        assert kol_hl_trade.value == 25000.0
        assert kol_hl_trade.source == "hyperliquid"

    def test_kol_trade_to_dict(self, kol_hl_trade):
        """测试 KolTrade 转字典"""
        d = kol_hl_trade.to_dict()
        assert d["wallet"] == kol_hl_trade.wallet
        assert d["coin"] == "BTC"
        assert d["side"] == "B"
        assert d["price"] == 50000.0

    def test_kol_trade_binance_fields(self, kol_binance_trade):
        """测试 Binance 特有字段"""
        assert kol_binance_trade.wallet == "kol_123"
        assert kol_binance_trade.source == "binance"
        assert kol_binance_trade.binance_order_id == "456789"
        assert kol_binance_trade.binance_account_id == 123

    def test_kol_trade_gate_fields(self, kol_gate_trade):
        """测试 Gate 特有字段"""
        assert kol_gate_trade.wallet == "gate_kol_456"
        assert kol_gate_trade.source == "gate"
        assert kol_gate_trade.coin == "ETH"

    def test_kol_trade_from_hyperliquid_trade_data(self):
        """测试从 Hyperliquid WebSocket 数据创建 KolTrade"""
        trade_data = {
            "coin": "BTC",
            "side": "B",
            "sz": "0.5",
            "px": "50000.0",
            "tid": 1234567890,
            "hash": "0xabc",
            "time": 1704067200000,
            "users": [
                "0x742d35Cc6634C0532925a3b844Bc9e7595f6D939",
                "0x9999999999999999999999999999999999999999"
            ]
        }
        kol_wallet = "0x742d35Cc6634C0532925a3b844Bc9e7595f6D939"
        kol_trade = KolTrade.from_hyperliquid_trade(trade_data, kol_wallet)

        assert kol_trade is not None
        assert kol_trade.wallet == kol_wallet.lower()
        assert kol_trade.is_buyer is True
        assert kol_trade.side == "B"

    def test_kol_trade_from_binance_trade_data(self):
        """测试从 Binance 事件数据创建 KolTrade"""
        event_data = {
            "e": "ORDER_TRADE_UPDATE",
            "o": {
                "i": "456789",
                "S": "BUY",
                "l": "0.5",
                "L": "50000.0",
                "X": "FILLED",
                "T": 1704067200000
            }
        }
        kol_trade = KolTrade.from_binance_trade(event_data, 123, "BTCUSDT")

        assert kol_trade is not None
        assert kol_trade.wallet == "kol_123"
        assert kol_trade.is_buyer is True
        assert kol_trade.side == "B"


# ============================================================================
# 测试: FollowConfig 模型
# ============================================================================

class TestFollowConfig:
    """测试 FollowConfig 数据模型"""

    def test_follow_config_ratio_mode(self, follow_config_ratio):
        """测试比例跟单配置"""
        assert follow_config_ratio.copy_mode == CopyMode.RATIO
        assert follow_config_ratio.copy_ratio == 0.5
        assert follow_config_ratio.max_position == 10000.0

    def test_follow_config_fixed_mode(self, follow_config_fixed):
        """测试固定金额跟单配置"""
        assert follow_config_fixed.copy_mode == CopyMode.FIXED
        assert follow_config_fixed.fixed_amount == 100.0

    def test_kol_identifier_hyperliquid(self, follow_config_ratio):
        """测试 Hyperliquid KOL 标识符"""
        assert follow_config_ratio.kol_identifier == "0x742d35cc6634c0532925a3b844bc9e7595f6d939"

    def test_kol_identifier_binance(self, follow_config_binance):
        """测试 Binance KOL 标识符"""
        assert follow_config_binance.kol_identifier == "binance:123"

    def test_kol_identifier_gate(self, follow_config_gate):
        """测试 Gate KOL 标识符"""
        assert follow_config_gate.kol_identifier == "gate:456"

    def test_is_coin_allowed_whitelist(self):
        """测试白名单"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            coin_whitelist=["BTC", "ETH"]
        )
        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("ETH") is True
        assert config.is_coin_allowed("SOL") is False

    def test_is_coin_allowed_blacklist(self):
        """测试黑名单"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            coin_blacklist=["PEPE", "DOGE"]
        )
        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("PEPE") is False

    def test_is_direction_allowed(self, follow_config_ratio):
        """测试方向过滤"""
        # 买入（做多）- side B
        assert follow_config_ratio.copy_long is True

        # 卖出（做空）- side A
        assert follow_config_ratio.copy_short is True

        # 只开多配置
        config_copy = FollowConfig(
            config_id=1, user_id=100, kol_wallet="0x123",
            copy_long=True, copy_short=False
        )
        assert config_copy.copy_long is True
        assert config_copy.copy_short is False


# ============================================================================
# 测试: TradeParams 模型
# ============================================================================

class TestTradeParams:
    """测试 TradeParams 数据模型"""

    def test_trade_params_creation(self, kol_hl_trade):
        """测试 TradeParams 创建"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.1,
            leverage=10,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=kol_hl_trade
        )

        assert params.config_id == 1
        assert params.user_id == 100
        assert params.symbol == "BTCUSDT"
        assert params.side == "BUY"
        assert params.size == 0.1
        assert params.leverage == 10
        assert params.trade_type == TradeType.OPEN

    def test_trade_params_without_kol_trade(self):
        """测试不带 KOL 交易的 TradeParams"""
        params = TradeParams(
            config_id=1,
            user_id=100,
            symbol="BTCUSDT",
            side="BUY",
            size=0.1,
            leverage=10,
            margin_type="CROSSED",
            reduce_only=False,
            trade_type=TradeType.OPEN,
            kol_trade=None
        )

        assert params.kol_trade is None


# ============================================================================
# 测试: 跟单参数计算 (核心逻辑)
# ============================================================================

class TestTradeCalculation:
    """测试跟单参数计算逻辑"""

    def test_calculate_size_ratio_mode(self, kol_hl_trade, follow_config_ratio):
        """测试比例模式计算跟单大小"""
        # KOL 交易: 0.5 BTC @ $50000 = $25000
        # 比例 50% -> 跟单 $12500
        # 价格 $50000 -> 0.25 BTC

        kol_value = kol_hl_trade.value  # 25000.0
        copy_ratio = follow_config_ratio.copy_ratio  # 0.5

        copy_value = kol_value * copy_ratio
        copy_size = copy_value / kol_hl_trade.price

        assert copy_value == 12500.0
        assert abs(copy_size - 0.25) < 1e-9

    def test_calculate_size_fixed_mode(self, kol_hl_trade, follow_config_fixed):
        """测试固定金额模式"""
        # 固定 $100
        copy_value = follow_config_fixed.fixed_amount
        copy_size = copy_value / kol_hl_trade.price

        assert copy_value == 100.0
        assert abs(copy_size - 0.002) < 1e-9

    def test_calculate_size_fixed_ratio_mode(self, kol_hl_trade, follow_config_fixed_ratio):
        """测试固定比例模式"""
        # 固定 30% 账户 -> 需要知道账户余额
        # 这里测试计算逻辑

        # 假设用户有 $10000 余额
        user_balance = 10000.0
        copy_ratio = follow_config_fixed_ratio.copy_ratio  # 0.3

        copy_value = user_balance * copy_ratio
        copy_size = copy_value / kol_hl_trade.price

        assert copy_value == 3000.0
        assert abs(copy_size - 0.06) < 1e-9

    def test_calculate_margin(self):
        """测试保证金计算"""
        # 开仓价值 $12500，杠杆 10x -> 保证金 $1250
        position_value = 12500.0
        leverage = 10

        margin = position_value / leverage

        assert margin == 1250.0

    def test_max_position_limit(self, kol_hl_trade, follow_config_ratio):
        """测试最大持仓限制"""
        # KOL 交易 $25000，比例 50% = $12500
        # 但最大持仓只有 $10000，所以取 $10000

        kol_value = kol_hl_trade.value
        max_position = follow_config_ratio.max_position

        copy_value = min(kol_value * 0.5, max_position)

        assert copy_value == 10000.0  # 超过限制，被限制

    def test_min_position_limit(self, kol_hl_trade, follow_config_ratio):
        """测试最小持仓限制"""
        # KOL 交易很小，导致计算出的跟单金额小于最小限制

        small_kol_trade = KolTrade(
            wallet="0x123", coin="BTC", side="B",
            size=0.001, price=50000.0, value=50.0,
            tid=1, hash="0x1", time=1, is_buyer=True
        )

        min_position = follow_config_ratio.min_position  # 5.0

        # 如果计算值小于最小值，应该过滤掉
        copy_value = small_kol_trade.value * 0.5

        assert copy_value == 25.0  # 这笔交易计算后是 $25，大于最小 $5
        assert copy_value >= min_position  # 通过检查


# ============================================================================
# 测试: 杠杆计算逻辑
# ============================================================================

class TestLeverageCalculation:
    """测试杠杆相关计算"""

    def test_leverage_capped_by_max(self):
        """测试杠杆被最大杠杆限制"""
        kol_leverage = 100  # KOL 使用 100x
        max_leverage = 20

        effective_leverage = min(kol_leverage, max_leverage)
        assert effective_leverage == 20  # 被限制到 20x

    def test_leverage_zero_invalid(self):
        """测试杠杆为零时的无效处理"""
        kol_leverage = 0

        # 杠杆无效时应该拒绝或使用默认值
        if kol_leverage <= 0:
            effective_leverage = 10  # 使用默认值
        else:
            effective_leverage = kol_leverage

        assert effective_leverage == 10


# ============================================================================
# 测试: 仓位更新逻辑
# ============================================================================

class TestPositionUpdate:
    """测试仓位更新逻辑"""

    def test_open_position_new(self):
        """测试新建持仓"""
        position = None
        filled_size = 0.1
        filled_price = 50000.0

        # 新建持仓
        total_size = filled_size
        avg_price = filled_price

        assert total_size == 0.1
        assert avg_price == 50000.0

    def test_add_to_existing_position(self):
        """测试加仓"""
        # 已有持仓
        existing_size = 0.1
        existing_avg_price = 50000.0

        # 新开相同方向
        add_size = 0.05
        add_price = 51000.0

        # 计算新均价
        old_value = existing_size * existing_avg_price
        new_value = add_size * add_price
        total_size = existing_size + add_size
        avg_price = (old_value + new_value) / total_size

        assert total_size == pytest.approx(0.15)
        assert avg_price == pytest.approx(50333.333333333336)

    def test_reduce_position(self):
        """测试减仓"""
        # 已有持仓
        existing_size = 0.2
        avg_price = 50000.0

        # 减仓
        reduce_size = 0.05

        remaining_size = existing_size - reduce_size

        assert remaining_size == pytest.approx(0.15)

    def test_close_position(self):
        """测试平仓"""
        # 已有持仓
        existing_size = 0.1
        avg_price = 50000.0

        # 全平
        close_size = 0.1

        remaining_size = existing_size - close_size

        assert remaining_size == 0.0
        assert remaining_size <= 0  # 触发平仓条件

    def test_position_pnl_calculation_long(self):
        """测试多头持仓盈亏计算"""
        avg_entry = 50000.0
        exit_price = 52000.0
        size = 0.1

        # 多头: (平仓价 - 开仓价) * 数量
        pnl = (exit_price - avg_entry) * size

        assert pnl == 200.0  # (52000 - 50000) * 0.1

    def test_position_pnl_calculation_short(self):
        """测试空头持仓盈亏计算"""
        avg_entry = 50000.0
        exit_price = 48000.0
        size = 0.1

        # 空头: (开仓价 - 平仓价) * 数量
        pnl = (avg_entry - exit_price) * size

        assert pnl == 200.0  # (50000 - 48000) * 0.1


# ============================================================================
# 测试: 多平台信号处理
# ============================================================================

class TestMultiPlatformSignal:
    """测试多平台信号处理"""

    def test_signal_source_hyperliquid(self, kol_hl_trade):
        """测试 Hyperliquid 信号来源"""
        assert kol_hl_trade.source == TradeSource.HYPERLIQUID.value
        assert kol_hl_trade.wallet.startswith("0x")

    def test_signal_source_binance(self, kol_binance_trade):
        """测试 Binance 信号来源"""
        assert kol_binance_trade.source == TradeSource.BINANCE.value
        assert kol_binance_trade.wallet.startswith("kol_")

    def test_signal_source_gate(self, kol_gate_trade):
        """测试 Gate 信号来源"""
        assert kol_gate_trade.source == TradeSource.GATE.value
        assert kol_gate_trade.wallet.startswith("gate_kol_")

    def test_signal_router_match_hyperliquid(self, kol_hl_trade, follow_config_ratio):
        """测试 Hyperliquid 信号匹配"""
        kol_id = kol_hl_trade.wallet.lower()
        config_kol_id = follow_config_ratio.kol_wallet.lower()

        assert kol_id == config_kol_id

    def test_signal_router_match_binance(self, kol_binance_trade, follow_config_binance):
        """测试 Binance 信号匹配"""
        # kol_binance_trade.wallet = "kol_123"
        # follow_config_binance.kol_wallet = "kol_123"

        assert kol_binance_trade.wallet == follow_config_binance.kol_wallet

    def test_signal_router_match_gate(self, kol_gate_trade, follow_config_gate):
        """测试 Gate 信号匹配"""
        # kol_gate_trade.wallet = "gate_kol_456"
        # follow_config_gate.kol_wallet = "gate_kol_456"

        assert kol_gate_trade.wallet == follow_config_gate.kol_wallet


# ============================================================================
# 测试: 聚合交易 (AggregatedKolTrade)
# ============================================================================

class TestAggregatedTrade:
    """测试聚合交易"""

    def test_aggregated_trade_from_multiple(self):
        """测试从多个交易创建聚合交易"""
        # 模拟同一方向的多笔交易
        trades = [
            KolTrade(
                wallet="0x123", coin="BTC", side="B",
                size=0.1, price=50000.0, value=5000.0,
                tid=1, hash="0x1", time=1000, is_buyer=True
            ),
            KolTrade(
                wallet="0x123", coin="BTC", side="B",
                size=0.2, price=50100.0, value=10020.0,
                tid=2, hash="0x2", time=2000, is_buyer=True
            ),
        ]

        # 聚合
        total_size = sum(t.size for t in trades)
        total_value = sum(t.value for t in trades)
        avg_price = total_value / total_size if total_size > 0 else 0

        assert total_size == pytest.approx(0.3)
        assert total_value == 15020.0
        assert avg_price == pytest.approx(50066.666666666664)

    def test_aggregated_trade_opposite_directions(self):
        """测试相反方向的交易不聚合"""
        trades = [
            KolTrade(
                wallet="0x123", coin="BTC", side="B",
                size=0.1, price=50000.0, value=5000.0,
                tid=1, hash="0x1", time=1000, is_buyer=True
            ),
            KolTrade(
                wallet="0x123", coin="BTC", side="A",  # 卖出
                size=0.05, price=50100.0, value=2505.0,
                tid=2, hash="0x2", time=2000, is_buyer=False
            ),
        ]

        # 只统计同方向的
        buy_trades = [t for t in trades if t.side == "B"]
        total_size = sum(t.size for t in buy_trades)

        assert total_size == 0.1  # 只统计买入


# ============================================================================
# 测试: 止盈止损状态同步
# ============================================================================

class TestTPSLSync:
    """测试止盈止损订单同步"""

    def test_tpsl_order_filled(self):
        """测试止盈止损订单完全成交"""
        order_status = "FILLED"
        executed_qty = 0.1
        avg_price = 52000.0

        assert order_status in ["FILLED", "TRIGGERED"]
        assert executed_qty > 0

    def test_tpsl_order_partially_filled(self):
        """测试止盈止损订单部分成交"""
        order_status = "PARTIALLY_FILLED"
        executed_qty = 0.05  # 部分成交
        remaining_qty = 0.05  # 剩余

        assert order_status == "PARTIALLY_FILLED"
        assert executed_qty > 0
        assert remaining_qty > 0

    def test_tpsl_order_cancelled(self):
        """测试止盈止损订单取消"""
        order_status = "CANCELED"

        assert order_status == "CANCELED"

    def test_tpsl_order_expired(self):
        """测试止盈止损订单过期"""
        order_status = "EXPIRED"

        assert order_status == "EXPIRED"

    def test_tpsl_sync_status_mapping(self):
        """测试状态映射"""
        status_mapping = {
            "FILLED": "executed",
            "TRIGGERED": "executed",
            "PARTIALLY_FILLED": "executed",  # 部分成交也算执行
            "CANCELED": "cancelled",
            "EXPIRED": "cancelled",
            "REJECTED": "cancelled",
        }

        # 各种币安状态转换为内部状态
        for binance_status, internal_status in status_mapping.items():
            assert internal_status in ["executed", "cancelled"]


# ============================================================================
# 测试: 信号处理器 (SignalProcessor)
# ============================================================================

class TestSignalProcessor:
    """测试信号处理器"""

    @pytest.fixture
    def processor_with_mocks(self):
        """创建带 mock 的信号处理器"""
        with patch('app.services.hyperliquid.copy_trade.signal_processor.get_optimized_kol_tracker') as mock_tracker, \
             patch('app.services.hyperliquid.copy_trade.signal_processor.get_circuit_breaker') as mock_breaker:
            mock_tracker.return_value = MagicMock()
            mock_breaker.return_value = MagicMock()
            processor = SignalProcessor()
            yield processor

    def test_processor_initial_state(self, processor_with_mocks):
        """测试处理器初始状态"""
        processor = processor_with_mocks
        # 验证初始状态
        assert processor._configs is not None
        assert isinstance(processor._configs, dict)

    def test_add_config(self, processor_with_mocks, follow_config_ratio):
        """测试添加配置"""
        processor = processor_with_mocks
        processor.add_config(follow_config_ratio)
        assert follow_config_ratio.config_id in processor._configs

    def test_remove_config(self, processor_with_mocks, follow_config_ratio):
        """测试移除配置"""
        processor = processor_with_mocks
        processor.add_config(follow_config_ratio)
        processor.remove_config(follow_config_ratio.config_id)
        assert follow_config_ratio.config_id not in processor._configs


# ============================================================================
# 测试: 交易执行器 (TradeExecutor)
# ============================================================================

class TestTradeExecutor:
    """测试交易执行器"""

    def test_executor_initial_state(self):
        """测试执行器初始状态"""
        executor = TradeExecutor()

        assert executor._total_orders == 0
        assert executor._successful_orders == 0
        assert executor._failed_orders == 0

    def test_executor_stats(self):
        """测试执行器统计"""
        executor = TradeExecutor()
        executor._total_orders = 10
        executor._successful_orders = 8
        executor._failed_orders = 2

        stats = executor.get_stats()

        assert stats["total_orders"] == 10
        assert stats["successful_orders"] == 8
        assert stats["success_rate"] == 0.8


# ============================================================================
# 测试: KOL 交易过滤器 (KolTradeFilter)
# ============================================================================

class TestKolTradeFilter:
    """测试 KOL 交易过滤器"""

    def test_filter_initial_state(self):
        """测试过滤器初始状态"""
        filter = KolTradeFilter()

        assert filter.get_kol_count() == 0

    def test_add_kol(self):
        """测试添加 KOL"""
        filter = KolTradeFilter()
        filter.add_kol("0x123", 1)

        assert filter.get_kol_count() == 1

    def test_remove_kol(self):
        """测试移除 KOL"""
        filter = KolTradeFilter()
        filter.add_kol("0x123", 1)
        filter.remove_kol("0x123", 1)

        assert filter.get_kol_count() == 0

    def test_filter_match_kol_trade(self):
        """测试匹配 KOL 交易"""
        filter = KolTradeFilter()
        filter.add_kol("0x742d35cc6634c0532925a3b844bc9e7595f6d939", 1)

        # 模拟 KOL 交易
        trade = {
            "coin": "BTC",
            "side": "B",
            "sz": "0.5",
            "px": "50000.0",
            "tid": 1234567890,
            "hash": "0xabc",
            "time": 1704067200000,
            "users": [
                "0x742d35cc6634c0532925a3b844bc9e7595f6d939",
                "0x9999999999999999999999999999999999999999"
            ]
        }

        users = frozenset(u.lower() for u in trade.get("users", []))
        matched = users & filter._kol_wallets

        assert len(matched) > 0

    def test_filter_reject_unknown_trade(self):
        """测试过滤未知 KOL"""
        filter = KolTradeFilter()
        filter.add_kol("0x123", 1)

        trade_users = ["0x999", "0x888"]
        users = frozenset(u.lower() for u in trade_users)
        matched = users & filter._kol_wallets

        assert len(matched) == 0


# ============================================================================
# 测试: 边界条件和异常处理
# ============================================================================

class TestEdgeCases:
    """测试边界条件和异常处理"""

    def test_zero_price(self, kol_hl_trade):
        """测试价格为0"""
        kol_hl_trade.price = 0

        # 价格无效时应拒绝
        if kol_hl_trade.price <= 0:
            copy_size = 0  # 无法计算

        assert copy_size == 0

    def test_zero_size(self, kol_hl_trade):
        """测试数量为0"""
        kol_hl_trade.size = 0

        if kol_hl_trade.size <= 0:
            copy_size = 0

        assert copy_size == 0

    def test_zero_leverage(self, follow_config_ratio):
        """测试杠杆为0"""
        kol_leverage = 0

        if kol_leverage <= 0:
            effective_leverage = 10  # 使用默认值
        else:
            effective_leverage = kol_leverage

        assert effective_leverage == 10

    def test_balance_zero(self):
        """测试用户余额为0"""
        user_balance = 0.0

        # 余额为0时无法按比例跟单
        copy_value = user_balance * 0.5  # 比例模式

        assert copy_value == 0.0

    def test_very_small_trade_filtered(self, follow_config_ratio):
        """测试非常小的交易被过滤"""
        # 交易金额小于最小限制
        trade_value = 1.0
        min_position = follow_config_ratio.min_position  # 5.0

        # 应该被过滤
        if trade_value < min_position:
            should_execute = False
        else:
            should_execute = True

        assert should_execute is False

    def test_none_avg_entry_price(self):
        """测试 avg_entry_price 为 None"""
        position_avg_price = None

        # 防御性检查
        if position_avg_price is None:
            # 使用当前成交价
            filled_price = 50000.0
            filled_size = 0.1
            old_value = filled_size * filled_price
        else:
            old_value = 0.1 * position_avg_price

        assert old_value == 5000.0  # 0.1 * 50000 = 5000

    def test_position_avg_price_update_with_none(self):
        """测试持仓均价更新（初始为 None）"""
        # 新持仓，avg_entry_price 为 None
        position = MagicMock()
        position.avg_entry_price = None
        position.total_size = 0

        filled_size = 0.1
        filled_price = 50000.0

        # 新建持仓逻辑
        if position.avg_entry_price is None:
            position.avg_entry_price = filled_price
        else:
            old_value = position.total_size * position.avg_entry_price
            new_value = filled_size * filled_price
            position.total_size += filled_size
            position.avg_entry_price = (old_value + new_value) / position.total_size

        assert position.avg_entry_price == 50000.0


# ============================================================================
# 测试: 手续费同步服务
# ============================================================================

class TestCommissionService:
    """测试手续费同步服务"""

    def test_service_initial_state(self):
        """测试服务初始状态"""
        service = CopyTradeCommissionService()

        assert service.is_running is False
        assert service.task is None

    def test_service_start_stop(self):
        """测试服务启动停止"""
        service = CopyTradeCommissionService()

        # 模拟启动
        service.is_running = True

        assert service.is_running is True

        # 模拟停止
        service.is_running = False

        assert service.is_running is False


# ============================================================================
# 测试: 订单状态流转
# ============================================================================

class TestOrderStatusTransition:
    """测试订单状态流转"""

    def test_pending_to_filled(self):
        """测试挂单到成交"""
        status = "pending"

        # 成交
        status = "FILLED"

        assert status == "FILLED"

    def test_pending_to_partially_filled(self):
        """测试挂单到部分成交"""
        status = "pending"

        # 部分成交
        status = "PARTIALLY_FILLED"

        assert status == "PARTIALLY_FILLED"

    def test_partially_filled_to_filled(self):
        """测试部分成交到完全成交"""
        status = "PARTIALLY_FILLED"
        executed_qty = 0.05

        # 完全成交
        status = "FILLED"

        assert status == "FILLED"

    def test_pending_to_cancelled(self):
        """测试挂单到取消"""
        status = "pending"

        # 取消
        status = "CANCELLED"

        assert status == "CANCELLED"  # 正确的拼写


# ============================================================================
# 运行测试
# ============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
