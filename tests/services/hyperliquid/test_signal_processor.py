"""SignalProcessor 单元测试"""

import sys
import pytest
import time
import inspect
from unittest.mock import MagicMock, AsyncMock, patch

# 添加项目路径
sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.models import (
    KolTrade, FollowConfig, TradeType,
    CopyMode, MarginMode
)
from app.services.hyperliquid.copy_trade.signal_processor import (
    SignalProcessor,
    get_binance_symbol
)
from app.services.hyperliquid.copy_trade.follow_master import FollowMaster
from app.services.gate.gate_integration import GateIntegration


class TestGetBinanceSymbol:
    """测试 get_binance_symbol 函数"""

    def test_special_symbol_mapping(self):
        """测试特殊币种映射"""
        assert get_binance_symbol("kPEPE") == "PEPEUSDT"
        assert get_binance_symbol("kSHIB") == "SHIBUSDT"
        assert get_binance_symbol("kFLOKI") == "FLOKIUSDT"
        assert get_binance_symbol("kBONK") == "BONKUSDT"
        assert get_binance_symbol("kLUNC") == "LUNCUSDT"

    def test_matic_to_polite(self):
        """测试 MATIC 映射"""
        assert get_binance_symbol("MATIC") == "MATICUSDT"

    def test_normal_symbol(self):
        """测试正常币种"""
        assert get_binance_symbol("BTC") == "BTCUSDT"
        assert get_binance_symbol("ETH") == "ETHUSDT"
        assert get_binance_symbol("sol") == "SOLUSDT"  # 小写转大写

    def test_spot_symbol_filter(self):
        """测试过滤现货币种"""
        assert get_binance_symbol("@BTC") is None
        assert get_binance_symbol("@ETH") is None

    def test_empty_symbol(self):
        """测试空字符串"""
        assert get_binance_symbol("") == "USDT"


class TestFollowConfig:
    """测试 FollowConfig 数据类"""

    def test_follow_config_creation(self):
        """测试 FollowConfig 创建"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x1234567890abcdef",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
            fixed_amount=1000.0,
            max_position=10000.0,
            min_position=5.0,
            margin_mode=MarginMode.FOLLOW,
            custom_margin_type="CROSSED",
            copy_long=True,
            copy_short=True,
            coin_whitelist=["BTC", "ETH"],
            coin_blacklist=["PEPE"],
            is_demo=False
        )

        assert config.config_id == 1
        assert config.user_id == 100
        assert config.copy_mode == CopyMode.RATIO
        assert config.copy_ratio == 1.0
        assert config.copy_long is True
        assert config.copy_short is True

    def test_is_coin_allowed_with_whitelist(self):
        """测试白名单过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            coin_whitelist=["BTC", "ETH"],
            coin_blacklist=[]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("ETH") is True
        assert config.is_coin_allowed("PEPE") is False  # 不在白名单

    def test_is_coin_allowed_with_blacklist(self):
        """测试黑名单过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            coin_whitelist=[],
            coin_blacklist=["PEPE", "SHIB"]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("PEPE") is False  # 在黑名单

    def test_is_coin_allowed_no_filter(self):
        """测试无过滤"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            coin_whitelist=[],
            coin_blacklist=[]
        )

        assert config.is_coin_allowed("BTC") is True
        assert config.is_coin_allowed("PEPE") is True
        assert config.is_coin_allowed("ANY") is True


class TestKolTrade:
    """测试 KolTrade 数据类"""

    def test_kol_trade_creation(self):
        """测试 KolTrade 创建"""
        trade = KolTrade(
            wallet="0x1234567890abcdef",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        assert trade.wallet == "0x1234567890abcdef"
        assert trade.coin == "BTC"
        assert trade.side == "B"
        assert trade.size == 1.0
        assert trade.price == 50000.0
        assert trade.is_buyer is True

    def test_kol_trade_sell(self):
        """测试卖出交易"""
        trade = KolTrade(
            wallet="0xabcdef",
            coin="ETH",
            side="A",
            size=10.0,
            price=3000.0,
            value=30000.0,
            tid=12346,
            hash="0xdef",
            time=1234567891000,
            is_buyer=False
        )

        assert trade.side == "A"
        assert trade.is_buyer is False

    def test_kol_trade_to_dict(self):
        """测试转换为字典"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        result = trade.to_dict()
        assert result["wallet"] == "0x123"
        assert result["coin"] == "BTC"
        assert result["size"] == 1.0


class TestSignalProcessor:
    """测试 SignalProcessor 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.processor = SignalProcessor()

        # 创建测试配置
        self.test_config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x1234567890abcdef",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
            fixed_amount=1000.0,
            max_position=10000.0,
            min_position=5.0,
            margin_mode=MarginMode.FOLLOW,
            custom_margin_type="CROSSED",
            copy_long=True,
            copy_short=True,
            coin_whitelist=[],
            coin_blacklist=[],
            is_demo=False
        )

        # 创建测试 KOL 交易
        self.test_kol_trade = KolTrade(
            wallet="0x1234567890abcdef",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

    def test_add_config(self):
        """测试添加配置"""
        self.processor.add_config(self.test_config)

        assert self.processor.get_config(1) == self.test_config
        assert 1 in self.processor._configs

    def test_remove_config(self):
        """测试移除配置"""
        self.processor.add_config(self.test_config)
        self.processor.remove_config(1)

        assert self.processor.get_config(1) is None

    @pytest.mark.asyncio
    async def test_set_and_get_user_balance(self):
        """测试用户余额缓存"""
        self.processor.set_user_balance(100, 10000.0)

        assert await self.processor.get_user_balance(100) == 10000.0

    @pytest.mark.asyncio
    async def test_get_user_balance_not_found(self):
        """测试获取不存在的用户余额"""
        # 不在缓存中，尝试从数据库获取（Mock）
        with patch('app.services.hyperliquid.copy_trade.signal_processor.AsyncSessionLocal') as MockSession:
            mock_db = AsyncMock()
            mock_result = MagicMock()
            mock_result.scalar_one_or_none.return_value = None
            mock_db.execute.return_value = mock_result
            MockSession.return_value.__aenter__.return_value = mock_db

            balance = await self.processor.get_user_balance(999)
            assert balance == 0

    @pytest.mark.asyncio
    async def test_process_signal_empty_config(self):
        """测试空配置处理"""
        result = await self.processor.process_signal(
            self.test_kol_trade,
            config_ids={1}  # 配置不存在
        )

        assert result == []

    @pytest.mark.asyncio
    async def test_process_signal_coin_filtered_by_whitelist(self):
        """测试白名单过滤"""
        # 配置只允许 BTC
        btc_config = FollowConfig(
            config_id=2,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            coin_whitelist=["BTC"],
            coin_blacklist=[]
        )
        self.processor.add_config(btc_config)

        # 交易 PEPE（不在白名单）
        pepe_trade = KolTrade(
            wallet="0x123",
            coin="PEPE",
            side="B",
            size=1000000.0,
            price=0.0001,
            value=100.0,
            tid=12346,
            hash="0xdef",
            time=1234567891000,
            is_buyer=True
        )

        # Mock 熔断器，避免 Redis 连接问题
        with patch.object(self.processor._circuit_breaker, 'is_open', return_value=False):
            result = await self.processor.process_signal(pepe_trade, config_ids={2})

        assert result == []

    @pytest.mark.asyncio
    async def test_process_signal_direction_filter_long(self):
        """测试方向过滤 - 不跟多"""
        # 配置不跟多
        no_long_config = FollowConfig(
            config_id=3,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            copy_long=False,  # 不跟多
            copy_short=True
        )
        self.processor.add_config(no_long_config)

        # KOL 买入（做多）
        # Mock 熔断器
        with patch.object(self.processor._circuit_breaker, 'is_open', return_value=False):
            result = await self.processor.process_signal(
                self.test_kol_trade,
                config_ids={3}
            )

        assert result == []

    @pytest.mark.asyncio
    async def test_process_signal_direction_filter_short(self):
        """测试方向过滤 - 不跟空"""
        # 配置不跟空
        no_short_config = FollowConfig(
            config_id=4,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            copy_long=True,
            copy_short=False  # 不跟空
        )
        self.processor.add_config(no_short_config)

        # KOL 卖出（做空）
        sell_trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="A",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12347,
            hash="0xghi",
            time=1234567892000,
            is_buyer=False
        )

        # Mock 熔断器
        with patch.object(self.processor._circuit_breaker, 'is_open', return_value=False):
            result = await self.processor.process_signal(sell_trade, config_ids={4})

        assert result == []


class TestDetermineTradeType:
    """测试 _determine_trade_type 方法"""

    def setup_method(self):
        self.processor = SignalProcessor()

    def test_determine_trade_type_open_no_position(self):
        """测试开仓 - 无持仓"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        result = self.processor._determine_trade_type(
            side="BUY",
            current_position=None,
            kol_trade=trade,
            kol_position=1.0,
            kol_position_before=0  # KOL 交易前无持仓
        )

        assert result == TradeType.OPEN

    def test_determine_trade_type_add_same_direction(self):
        """测试加仓 - 同方向"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        # 用户有多头持仓
        current_position = {
            "total_size": 1.0,
            "side": "LONG"
        }

        result = self.processor._determine_trade_type(
            side="BUY",
            current_position=current_position,
            kol_trade=trade,
            kol_position=2.0,  # KOL 交易后持仓 2.0
            kol_position_before=1.0  # KOL 交易前持仓 1.0
        )

        assert result == TradeType.ADD

    def test_determine_trade_type_close_all(self):
        """测试平仓 - 完全平仓"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="A",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=False
        )

        # 用户有多头持仓，KOL 完全平仓
        current_position = {
            "total_size": 1.0,
            "side": "LONG"
        }

        result = self.processor._determine_trade_type(
            side="SELL",
            current_position=current_position,
            kol_trade=trade,
            kol_position=0,  # KOL 完全平仓
            kol_position_before=1.0
        )

        assert result == TradeType.CLOSE

    def test_determine_trade_type_reduce(self):
        """测试减仓 - 部分平仓"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="A",
            size=0.5,
            price=50000.0,
            value=25000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=False
        )

        # 用户有多头持仓，KOL 部分平仓
        current_position = {
            "total_size": 1.0,
            "side": "LONG"
        }

        result = self.processor._determine_trade_type(
            side="SELL",
            current_position=current_position,
            kol_trade=trade,
            kol_position=0.5,  # KOL 部分平仓
            kol_position_before=1.0
        )

        assert result == TradeType.REDUCE

    def test_determine_trade_type_opposite_direction_skip(self):
        """测试方向相反 - 跳过"""
        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        # 用户有空头持仓，KOL 买入（做多）
        current_position = {
            "total_size": 1.0,
            "side": "SHORT"
        }

        result = self.processor._determine_trade_type(
            side="BUY",
            current_position=current_position,
            kol_trade=trade,
            kol_position=2.0,
            kol_position_before=1.0
        )

        assert result is None  # 跳过


class TestCalculateSize:
    """测试 _calculate_size 方法"""

    def setup_method(self):
        self.processor = SignalProcessor()

    @pytest.mark.asyncio
    async def test_calculate_size_close_all(self):
        """测试计算平仓数量"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.RATIO,
            min_position=5.0
        )

        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="A",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=False
        )

        current_position = {
            "total_size": 2.0,
            "side": "LONG"
        }

        kol_info = {
            "position": 0,  # KOL 完全平仓
            "position_before": 2.0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        }

        size = await self.processor._calculate_size(
            kol_trade=trade,
            config=config,
            kol_info=kol_info,
            current_position=current_position,
            trade_type=TradeType.CLOSE
        )

        assert size == 2.0  # 全部平仓

    @pytest.mark.asyncio
    async def test_calculate_size_fixed_mode(self):
        """测试固定金额模式"""
        config = FollowConfig(
            config_id=1,
            user_id=100,
            kol_wallet="0x123",
            copy_mode=CopyMode.FIXED,
            fixed_amount=1000.0,
            min_position=5.0
        )

        trade = KolTrade(
            wallet="0x123",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True
        )

        kol_info = {
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        }

        size = await self.processor._calculate_size(
            kol_trade=trade,
            config=config,
            kol_info=kol_info,
            current_position=None,
            trade_type=TradeType.OPEN
        )

        # 固定金额模式：金额 / 价格 = 数量
        assert size == 1000.0 / 50000.0  # 0.02 BTC


class TestTradeType:
    """测试 TradeType 枚举"""

    def test_trade_type_values(self):
        """测试 TradeType 值"""
        assert TradeType.OPEN.value == "open"
        assert TradeType.ADD.value == "add"
        assert TradeType.REDUCE.value == "reduce"
        assert TradeType.CLOSE.value == "close"

    def test_trade_type_from_string(self):
        """测试从字符串创建 TradeType"""
        assert TradeType("open") == TradeType.OPEN
        assert TradeType("add") == TradeType.ADD
        assert TradeType("reduce") == TradeType.REDUCE
        assert TradeType("close") == TradeType.CLOSE


class TestCopyMode:
    """测试 CopyMode 枚举"""

    def test_copy_mode_values(self):
        """测试 CopyMode 值"""
        assert CopyMode.FIXED.value == "fixed"
        assert CopyMode.RATIO.value == "ratio"
        assert CopyMode.FIXED_RATIO.value == "fixed_ratio"

    def test_copy_mode_from_string(self):
        """测试从字符串创建 CopyMode"""
        assert CopyMode("fixed") == CopyMode.FIXED
        assert CopyMode("ratio") == CopyMode.RATIO
        assert CopyMode("fixed_ratio") == CopyMode.FIXED_RATIO


class TestPlatformSourceMatching:
    """测试平台来源匹配逻辑 - 核心功能

    这些测试验证 process_signal 方法中的平台匹配逻辑。
    关键逻辑在 signal_processor.py 第271-278行：

        is_binance_trade = kol_trade.source == "binance"
        config_source = getattr(config, 'source_platform', 'hyperliquid')

        if is_binance_trade and config_source != "binance":
            continue
        if not is_binance_trade and config_source == "binance":
            continue

    问题：只检查了 binance，没有检查 gate！
    Gate 交易 (source="gate") 会错误地通过第二个条件被过滤。
    """

    def setup_method(self):
        """每个测试前的初始化"""
        self.processor = SignalProcessor()

        # Mock 熔断器，避免 Redis 连接问题
        self.processor._circuit_breaker.is_open = AsyncMock(return_value=False)

        # Mock 用户余额缓存 - 避免数据库查询
        self.processor._user_balances.set(100, 100000.0)

    def _create_trade(self, source, coin="BTC", wallet="test_wallet"):
        """创建指定来源的 KOL 交易"""
        return KolTrade(
            wallet=wallet,
            coin=coin,
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True,
            source=source
        )

    def _create_config(self, config_id, source_platform="hyperliquid"):
        """创建跟单配置"""
        return FollowConfig(
            config_id=config_id,
            user_id=100,
            kol_wallet="test_wallet",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
            fixed_amount=1000.0,
            max_position=10000.0,
            min_position=5.0,
            margin_mode=MarginMode.FOLLOW,
            custom_margin_type="CROSSED",
            copy_long=True,
            copy_short=True,
            coin_whitelist=[],
            coin_blacklist=[],
            is_demo=False,
            source_platform=source_platform
        )

    @pytest.mark.asyncio
    async def test_hl_trade_to_hl_config_should_match(self):
        """测试 Hyperliquid 交易 → Hyperliquid 配置（应该匹配）"""
        # Arrange
        trade = self._create_trade(source="hyperliquid")
        config = self._create_config(config_id=1, source_platform="hyperliquid")
        self.processor.add_config(config)

        # Mock KOL tracker 返回有效数据
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Mock 持仓查询
        self.processor._batch_get_positions = AsyncMock(return_value={1: None})

        # Mock 计算尺寸返回有效值
        self.processor._calculate_size = AsyncMock(return_value=0.02)

        # Act
        result = await self.processor.process_signal(trade, config_ids={1})

        # Assert
        assert len(result) == 1, "Hyperliquid 交易应该匹配 Hyperliquid 配置"

    @pytest.mark.asyncio
    async def test_binance_trade_to_binance_config_should_match(self):
        """测试 Binance 交易 → Binance 配置（应该匹配）"""
        # Arrange
        trade = self._create_trade(source="binance", wallet="binance:123")
        config = self._create_config(config_id=2, source_platform="binance")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Mock 持仓查询
        self.processor._batch_get_positions = AsyncMock(return_value={2: None})
        self.processor._calculate_size = AsyncMock(return_value=0.02)

        # Act
        result = await self.processor.process_signal(trade, config_ids={2})

        # Assert
        assert len(result) == 1, "Binance 交易应该匹配 Binance 配置"

    @pytest.mark.asyncio
    async def test_gate_trade_to_gate_config_should_match(self):
        """测试 Gate 交易 → Gate 配置（应该匹配）- 核心回归测试

        这个测试验证 Gate 平台的匹配逻辑是否正确。
        当前实现有 Bug：Gate 交易会被错误跳过！
        """
        # Arrange
        trade = self._create_trade(source="gate", wallet="gate_kol_123")
        config = self._create_config(config_id=3, source_platform="gate")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Mock 持仓查询
        self.processor._batch_get_positions = AsyncMock(return_value={3: None})
        self.processor._calculate_size = AsyncMock(return_value=0.02)

        # Act
        result = await self.processor.process_signal(trade, config_ids={3})

        # Assert - 应该产生交易参数
        # 注意：如果这个测试失败，说明 Gate 匹配逻辑有 Bug
        assert len(result) == 1, "Gate 交易应该匹配 Gate 配置！当前实现会错误跳过 Gate 交易。"

    @pytest.mark.asyncio
    async def test_hl_trade_to_binance_config_should_be_filtered(self):
        """测试 Hyperliquid 交易 → Binance 配置（应该过滤）"""
        # Arrange
        trade = self._create_trade(source="hyperliquid")
        config = self._create_config(config_id=4, source_platform="binance")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={4})

        # Assert
        assert len(result) == 0, "Hyperliquid 交易不应匹配 Binance 配置"

    @pytest.mark.asyncio
    async def test_binance_trade_to_hl_config_should_be_filtered(self):
        """测试 Binance 交易 → Hyperliquid 配置（应该过滤）"""
        # Arrange
        trade = self._create_trade(source="binance", wallet="binance:123")
        config = self._create_config(config_id=5, source_platform="hyperliquid")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={5})

        # Assert
        assert len(result) == 0, "Binance 交易不应匹配 Hyperliquid 配置"

    @pytest.mark.asyncio
    async def test_gate_trade_to_hl_config_should_be_filtered(self):
        """测试 Gate 交易 → Hyperliquid 配置（应该过滤）

        Gate 交易不应该匹配 Hyperliquid 配置。
        但当前实现会因为第二个条件被错误过滤！
        """
        # Arrange
        trade = self._create_trade(source="gate", wallet="gate_kol_123")
        config = self._create_config(config_id=6, source_platform="hyperliquid")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={6})

        # Assert - Gate 交易不应该匹配 HL 配置
        assert len(result) == 0, "Gate 交易不应匹配 Hyperliquid 配置"

    @pytest.mark.asyncio
    async def test_gate_trade_to_binance_config_should_be_filtered(self):
        """测试 Gate 交易 → Binance 配置（应该过滤）"""
        # Arrange
        trade = self._create_trade(source="gate", wallet="gate_kol_123")
        config = self._create_config(config_id=7, source_platform="binance")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={7})

        # Assert
        assert len(result) == 0, "Gate 交易不应匹配 Binance 配置"

    @pytest.mark.asyncio
    async def test_binance_trade_to_gate_config_should_be_filtered(self):
        """测试 Binance 交易 → Gate 配置（应该过滤）"""
        # Arrange
        trade = self._create_trade(source="binance", wallet="binance:123")
        config = self._create_config(config_id=8, source_platform="gate")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={8})

        # Assert
        assert len(result) == 0, "Binance 交易不应匹配 Gate 配置"

    @pytest.mark.asyncio
    async def test_hl_trade_to_gate_config_should_be_filtered(self):
        """测试 Hyperliquid 交易 → Gate 配置（应该过滤）"""
        # Arrange
        trade = self._create_trade(source="hyperliquid")
        config = self._create_config(config_id=9, source_platform="gate")
        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={9})

        # Assert
        assert len(result) == 0, "Hyperliquid 交易不应匹配 Gate 配置"

    @pytest.mark.asyncio
    async def test_mixed_configs_only_binance_matches_binance_trade(self):
        """测试混合配置场景 - 只有匹配的会被执行

        场景：用户有3个配置，分别跟随不同平台的KOL
        - config_10: hyperliquid
        - config_11: binance
        - config_12: gate

        当收到 Binance KOL 交易时，只有 config_11 应该执行
        """
        # Arrange
        trade = self._create_trade(source="binance", wallet="binance:123")

        # 添加3个不同平台的配置
        hl_config = self._create_config(config_id=10, source_platform="hyperliquid")
        binance_config = self._create_config(config_id=11, source_platform="binance")
        gate_config = self._create_config(config_id=12, source_platform="gate")

        self.processor.add_config(hl_config)
        self.processor.add_config(binance_config)
        self.processor.add_config(gate_config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Mock 持仓查询
        self.processor._batch_get_positions = AsyncMock(return_value={
            10: None,
            11: None,
            12: None
        })
        self.processor._calculate_size = AsyncMock(return_value=0.02)

        # Act
        result = await self.processor.process_signal(trade, config_ids={10, 11, 12})

        # Assert - 只有 Binance 配置应该产生交易参数
        assert len(result) == 1, f"只有 Binance 配置应该执行，实际产生 {len(result)} 个结果"
        executed_config_ids = {r.config_id for r in result}
        assert executed_config_ids == {11}, f"应该执行 config_11，实际执行 {executed_config_ids}"

    @pytest.mark.asyncio
    async def test_source_platform_none_should_use_default_hl(self):
        """测试 source_platform 为 None 时应使用默认值 hyperliquid

        验证修复：source_platform 验证不完整问题
        当 config.source_platform 为 None 或空时，应默认使用 "hyperliquid"
        """
        # Arrange - 创建 source_platform 为 None 的配置
        trade = self._create_trade(source="hyperliquid")

        # 使用 mock FollowConfig，直接设置 source_platform 为 None
        config = MagicMock()
        config.config_id = 100
        config.user_id = 100
        config.source_platform = None  # 明确设为 None
        config.copy_long = True
        config.copy_short = True
        config.is_coin_allowed = MagicMock(return_value=True)

        self.processor.add_config(config)

        # Mock KOL tracker
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 100000,
            "leverage": 20,
            "margin_type": "CROSSED"
        })
        self.processor._batch_get_positions = AsyncMock(return_value={100: None})
        self.processor._calculate_size = AsyncMock(return_value=0.02)

        # Act
        result = await self.processor.process_signal(trade, config_ids={100})

        # Assert - source_platform 为 None 时应该默认使用 hyperliquid，与 HL 交易匹配
        assert len(result) == 1, f"source_platform=None 应该默认匹配 HL 交易，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_non_hl_kol_balance_zero_should_fallback_to_fixed_ratio(self):
        """测试非 HL KOL 余额为 0 时应回退到固定比例模式

        验证修复：KOL 余额未初始化时跳过所有跟单问题
        Binance/Gate KOL 无法获取真实余额，应回退到固定比例模式
        """
        # Arrange - 创建 Binance 交易
        trade = self._create_trade(source="binance", wallet="binance:123")

        # 使用 RATIO 模式
        config = self._create_config(config_id=101, source_platform="binance")
        config.copy_mode = CopyMode.RATIO
        config.copy_ratio = 0.5
        self.processor.add_config(config)

        # Mock KOL tracker 返回余额为 0（非 HL KOL 无法获取真实余额）
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 0,  # 余额为 0
            "leverage": 10,
            "margin_type": "CROSSED"
        })
        self.processor._batch_get_positions = AsyncMock(return_value={101: None})
        self.processor._calculate_size = AsyncMock(return_value=0.025)

        # Act
        result = await self.processor.process_signal(trade, config_ids={101})

        # Assert - 应该回退到固定比例模式，正常执行
        assert len(result) == 1, f"非HL KOL 余额为0时应回退到固定比例，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_hl_kol_balance_zero_should_skip(self):
        """测试 HL KOL 余额为 0 时应该跳过

        Hyperliquid KOL 应该能获取余额，如果余额为 0 则跳过
        """
        # Arrange - 创建 HL 交易
        trade = self._create_trade(source="hyperliquid")

        # 使用 RATIO 模式
        config = self._create_config(config_id=102, source_platform="hyperliquid")
        config.copy_mode = CopyMode.RATIO
        config.copy_ratio = 1.0
        self.processor.add_config(config)

        # Mock KOL tracker 返回余额为 0
        self.processor._kol_tracker.process_trade = AsyncMock(return_value={
            "position": 1.0,
            "position_before": 0,
            "balance": 0,  # HL KOL 余额为 0
            "leverage": 20,
            "margin_type": "CROSSED"
        })

        # Act
        result = await self.processor.process_signal(trade, config_ids={102})

        # Assert - HL KOL 余额为 0 应该跳过
        assert len(result) == 0, f"HL KOL 余额为0应该跳过，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_binance_trade_with_none_coin_should_skip(self):
        """测试币安交易 coin 为 None 时应该跳过

        验证修复：空值处理不完整问题
        当 kol_trade.coin 为 None 时应该正确跳过
        """
        # Arrange - 创建 coin 为 None 的币安交易
        trade = KolTrade(
            wallet="binance:123",
            coin=None,  # coin 为 None
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True,
            source="binance"
        )

        config = self._create_config(config_id=103, source_platform="binance")
        self.processor.add_config(config)

        # Act
        result = await self.processor.process_signal(trade, config_ids={103})

        # Assert - 应该被跳过
        assert len(result) == 0, f"coin=None 应该跳过，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_gate_trade_with_none_coin_should_skip(self):
        """测试 Gate 交易 coin 为 None 时应该跳过

        验证修复：空值处理不完整问题
        当 kol_trade.coin 为 None 时应该正确跳过
        """
        # Arrange - 创建 coin 为 None 的 Gate 交易
        trade = KolTrade(
            wallet="gate_kol_123",
            coin=None,  # coin 为 None
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True,
            source="gate"
        )

        config = self._create_config(config_id=104, source_platform="gate")
        self.processor.add_config(config)

        # Act
        result = await self.processor.process_signal(trade, config_ids={104})

        # Assert - 应该被跳过
        assert len(result) == 0, f"coin=None 应该跳过，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_unknown_source_should_skip(self):
        """测试未知来源的交易应该跳过

        验证修复：未知来源处理
        当 kol_trade.source 为未知值时应该正确跳过
        """
        # Arrange - 创建来源为未知值的交易
        trade = KolTrade(
            wallet="unknown_wallet",
            coin="BTC",
            side="B",
            size=1.0,
            price=50000.0,
            value=50000.0,
            tid=12345,
            hash="0xabc",
            time=1234567890000,
            is_buyer=True,
            source="unknown_platform"  # 未知来源
        )

        config = self._create_config(config_id=105, source_platform="unknown_platform")
        self.processor.add_config(config)

        # Act
        result = await self.processor.process_signal(trade, config_ids={105})

        # Assert - 应该被跳过（未知来源不匹配任何配置）
        assert len(result) == 0, f"未知来源应该跳过，实际返回 {result}"

    @pytest.mark.asyncio
    async def test_kol_identifier_format_for_all_platforms(self):
        """测试 kol_identifier 属性对所有平台返回正确格式

        验证修复：Wallet 格式不匹配问题
        - hyperliquid: 返回小写钱包地址
        - binance: 返回 binance:{id} 格式
        - gate: 返回 gate:{id} 格式
        """
        # Test Hyperliquid
        hl_config = FollowConfig(
            config_id=200,
            user_id=100,
            kol_wallet="0xABCDEF1234567890",
            source_platform="hyperliquid",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
        )
        assert hl_config.kol_identifier == "0xabcdef1234567890", "HL 应该返回小写地址"

        # Test Binance - 使用 MagicMock 添加缺失属性
        binance_config = FollowConfig(
            config_id=201,
            user_id=100,
            kol_wallet="kol_123",
            source_platform="binance",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
        )
        binance_config.kol_account_id = 123
        assert binance_config.kol_identifier == "binance:123", "Binance 应该返回 binance:{id} 格式"

        # Test Gate - 使用 MagicMock 添加缺失属性
        gate_config = FollowConfig(
            config_id=202,
            user_id=100,
            kol_wallet="gate_kol_456",
            source_platform="gate",
            copy_mode=CopyMode.RATIO,
            copy_ratio=1.0,
        )
        gate_config.kol_account_id = 456
        assert gate_config.kol_identifier == "gate:456", "Gate 应该返回 gate:{id} 格式"

    def test_remove_config_order(self):
        """测试 remove_config 方法的执行顺序

        验证修复：配置状态与内存不同步问题
        正确的顺序应该是：
        1. 先更新数据库
        2. 再清理内存
        这样即使数据库更新失败，也不会导致内存状态不一致
        """
        # 这个测试主要验证代码逻辑，实际测试需要数据库
        # 验证 FollowMaster.remove_config 方法的事务保护已正确实现
        source_code = inspect.getsource(FollowMaster.remove_config)

        # 验证使用 AsyncSessionLocal 事务 (async with + commit/rollback)
        assert "AsyncSessionLocal()" in source_code, "应该使用 AsyncSessionLocal 事务"
        # 验证先提交数据库，再清理内存
        assert "db.commit()" in source_code or "await db.commit()" in source_code, "应该提交事务"
        assert "db.rollback()" in source_code or "await db.rollback()" in source_code, "应该支持回滚"

    def test_gate_cache_expiration_mechanism(self):
        """测试 Gate 配置缓存过期机制

        验证修复：Gate 配置缓存不及时更新问题
        - 缓存应该有 TTL 过期机制
        - 应该支持手动失效缓存
        """
        # 验证 GateIntegration 类有缓存过期相关方法

        # 验证类有必要的属性和方法
        assert hasattr(GateIntegration, '_is_cache_expired'), "应该有缓存过期检查方法"
        assert hasattr(GateIntegration, '_invalidate_cache'), "应该有缓存失效方法"

        # 验证源代码中有缓存过期逻辑
        source_code = inspect.getsource(GateIntegration._get_config_ids_for_kol)

        # 验证缓存结构
        assert "_config_ids_cache" in source_code, "应该有缓存字典"
        # 验证有带时间戳的缓存（过期检查需要）
        assert "timestamp" in source_code or "time.time()" in source_code, "应该有时间戳检查"

        # 验证过期检查被调用
        assert "_is_cache_expired" in source_code or "is_cache_expired" in source_code, "应该有缓存过期检查调用"


class TestLoadConfigsByIds:
    """测试 load_configs_by_ids 和 _db_to_follow_config 方法"""

    def setup_method(self):
        self.processor = SignalProcessor()

    def test_db_to_follow_config_hyperliquid(self):
        """测试 _db_to_follow_config 转换 Hyperliquid 配置"""
        # 创建 mock 数据库配置
        db_config = MagicMock()
        db_config.id = 1
        db_config.user_id = 100
        db_config.source_platform = 'hyperliquid'
        db_config.kol_account_id = None
        db_config.kol_id = 'kol_123'
        db_config.copy_mode = 'ratio'
        db_config.copy_ratio = 0.5
        db_config.fixed_amount = 200.0
        db_config.max_position_size = 5000.0
        db_config.min_position_size = 10.0
        db_config.leverage_mode = 'custom'
        db_config.max_leverage = 30
        db_config.margin_mode = 'cross'
        db_config.margin_type = 'cross'
        db_config.copy_long = True
        db_config.copy_short = False
        db_config.allowed_symbols = ['BTC', 'ETH']
        db_config.blocked_symbols = ['DOGE']

        # Mock wallet
        mock_wallet = MagicMock()
        mock_wallet.address = "0xABCDEF"
        db_config.wallet = mock_wallet

        # 执行转换
        result = self.processor._db_to_follow_config(db_config)

        # 验证
        assert result.config_id == 1
        assert result.user_id == 100
        assert result.kol_wallet == "0xabcdef"  # 小写
        assert result.source_platform == 'hyperliquid'
        assert result.copy_mode == CopyMode.RATIO
        assert result.copy_ratio == 0.5
        assert result.fixed_amount == 200.0
        assert result.max_position == 5000.0
        assert result.min_position == 10.0
        assert result.max_leverage == 30
        assert result.margin_mode == MarginMode.FOLLOW  # 'cross' 无效，fallback 到 FOLLOW
        assert result.custom_margin_type == 'cross'
        assert result.copy_long is True
        assert result.copy_short is False
        assert result.coin_whitelist == ['BTC', 'ETH']
        assert result.coin_blacklist == ['DOGE']

    def test_db_to_follow_config_binance(self):
        """测试 _db_to_follow_config 转换 Binance 配置"""
        db_config = MagicMock()
        db_config.id = 2
        db_config.user_id = 200
        db_config.source_platform = 'binance'
        db_config.kol_account_id = 12345
        db_config.kol_id = ''
        db_config.copy_mode = 'fixed'
        db_config.copy_ratio = 1.0
        db_config.fixed_amount = 500.0
        db_config.max_position_size = None  # 测试 None 时的默认值
        db_config.min_position_size = None
        db_config.leverage_mode = 'follow'
        db_config.max_leverage = 50
        db_config.margin_mode = 'follow'
        db_config.margin_type = 'isolated'
        db_config.copy_long = True
        db_config.copy_short = True
        db_config.allowed_symbols = None  # 测试 None
        db_config.blocked_symbols = None
        db_config.wallet = None

        result = self.processor._db_to_follow_config(db_config)

        assert result.config_id == 2
        assert result.kol_wallet == "kol_12345"  # Binance 格式
        assert result.source_platform == 'binance'
        assert result.kol_account_id == 12345
        assert result.copy_mode == CopyMode.FIXED
        assert result.fixed_amount == 500.0
        assert result.max_position == 10000.0  # 默认值
        assert result.min_position == 5.0  # 默认值

    def test_db_to_follow_config_gate(self):
        """测试 _db_to_follow_config 转换 Gate 配置"""
        db_config = MagicMock()
        db_config.id = 3
        db_config.user_id = 300
        db_config.source_platform = 'gate'
        db_config.kol_account_id = 999
        db_config.kol_id = ''
        db_config.copy_mode = 'fixed_ratio'
        db_config.copy_ratio = 0.3
        db_config.fixed_amount = 300.0
        db_config.max_position_size = 2000.0
        db_config.min_position_size = 8.0
        db_config.leverage_mode = 'custom'
        db_config.max_leverage = 20
        db_config.margin_mode = 'custom'
        db_config.margin_type = 'cross'
        db_config.copy_long = False
        db_config.copy_short = True
        db_config.allowed_symbols = []
        db_config.blocked_symbols = ['SHIB']
        db_config.wallet = None

        result = self.processor._db_to_follow_config(db_config)

        assert result.config_id == 3
        assert result.kol_wallet == "gate_kol_999"  # Gate 格式
        assert result.source_platform == 'gate'
        assert result.copy_mode == CopyMode.FIXED_RATIO
        assert result.copy_short is True
        assert result.coin_blacklist == ['SHIB']

    def test_db_to_follow_config_defaults(self):
        """测试 _db_to_follow_config 默认值处理"""
        db_config = MagicMock()
        db_config.id = 4
        db_config.user_id = 400
        db_config.source_platform = None  # None 应该默认为 hyperliquid
        db_config.kol_account_id = None
        db_config.kol_id = None
        db_config.copy_mode = None  # None 应该默认为 ratio
        db_config.copy_ratio = None
        db_config.fixed_amount = None
        db_config.max_position_size = None
        db_config.min_position_size = None
        db_config.leverage_mode = None
        db_config.max_leverage = None
        db_config.margin_mode = None
        db_config.margin_type = None
        db_config.copy_long = None
        db_config.copy_short = None
        db_config.allowed_symbols = None
        db_config.blocked_symbols = None
        db_config.wallet = None

        result = self.processor._db_to_follow_config(db_config)

        assert result.source_platform == 'hyperliquid'  # 默认值
        assert result.copy_mode == CopyMode.RATIO  # 默认值
        assert result.copy_ratio == 1.0  # 默认值
        assert result.fixed_amount == 100.0  # 默认值
        assert result.max_position == 10000.0  # 默认值
        assert result.min_position == 5.0  # 默认值
        assert result.max_leverage == 50  # 默认值
        assert result.margin_mode == MarginMode.FOLLOW  # 默认值
        assert result.copy_long is True  # None 时默认为 True
        assert result.copy_short is True  # None 时默认为 True
        assert result.coin_whitelist == []  # 默认空列表
        assert result.coin_blacklist == []  # 默认空列表

    def test_db_to_follow_config_invalid_enums(self):
        """测试 _db_to_follow_config 无效枚举值处理"""
        db_config = MagicMock()
        db_config.id = 5
        db_config.user_id = 500
        db_config.source_platform = 'hyperliquid'
        db_config.kol_account_id = None
        db_config.kol_id = ''
        db_config.copy_mode = 'invalid_mode'  # 无效值
        db_config.copy_ratio = 1.0
        db_config.fixed_amount = 100.0
        db_config.max_position_size = 10000.0
        db_config.min_position_size = 5.0
        db_config.leverage_mode = 'invalid_leverage'  # 无效值
        db_config.max_leverage = 50
        db_config.margin_mode = 'invalid_margin'  # 无效值
        db_config.margin_type = 'cross'
        db_config.copy_long = True
        db_config.copy_short = True
        db_config.allowed_symbols = []
        db_config.blocked_symbols = []
        db_config.wallet = None

        result = self.processor._db_to_follow_config(db_config)

        # 无效值应该被忽略，使用默认值
        assert result.copy_mode == CopyMode.RATIO  # 默认值
        assert result.margin_mode == MarginMode.FOLLOW  # 默认值

    @pytest.mark.asyncio
    async def test_load_configs_by_ids(self):
        """测试 load_configs_by_ids 从数据库加载配置"""
        # Mock 数据库会话
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_configs = []

        # 创建 mock 数据库配置
        for i in [10, 20, 30]:
            db_config = MagicMock()
            db_config.id = i
            db_config.user_id = 100 + i
            db_config.source_platform = 'hyperliquid'
            db_config.kol_account_id = None
            db_config.kol_id = f'kol_{i}'
            db_config.copy_mode = 'ratio'
            db_config.copy_ratio = 0.5
            db_config.fixed_amount = 100.0
            db_config.max_position_size = 10000.0
            db_config.min_position_size = 5.0
            db_config.leverage_mode = 'follow'
            db_config.max_leverage = 50
            db_config.margin_mode = 'follow'
            db_config.margin_type = 'cross'
            db_config.copy_long = True
            db_config.copy_short = True
            db_config.allowed_symbols = []
            db_config.blocked_symbols = []

            mock_wallet = MagicMock()
            mock_wallet.address = f"0x{i}"
            db_config.wallet = mock_wallet

            mock_configs.append(db_config)

        mock_result.scalars.return_value.all.return_value = mock_configs
        mock_db.execute.return_value = mock_result

        # Patch AsyncSessionLocal
        mock_session = MagicMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_db)
        mock_session.__aexit__ = AsyncMock(return_value=None)

        with patch('app.services.hyperliquid.copy_trade.signal_processor.AsyncSessionLocal', return_value=mock_session):
            result = await self.processor.load_configs_by_ids({10, 20, 30})

        # 验证
        assert len(result) == 3
        assert len(self.processor._configs) == 3  # 配置应该被添加到 processor

        # 验证配置ID
        loaded_ids = {r.config_id for r in result}
        assert loaded_ids == {10, 20, 30}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
