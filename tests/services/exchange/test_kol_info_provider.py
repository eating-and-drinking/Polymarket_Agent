"""KolInfoProvider 单元测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from dataclasses import asdict


class TestKolInfo:
    """KolInfo 数据类测试"""

    def test_kol_info_creation(self):
        """测试 KolInfo 创建"""
        from app.services.kol_info_provider import KolInfo, KolSource

        info = KolInfo(
            wallet="0x123",
            source=KolSource.HYPERLIQUID,
            balance=1000.0,
            leverage=10,
            margin_type="cross",
            position=1.5,
            position_before=1.0,
            available=True
        )

        assert info.wallet == "0x123"
        assert info.source == KolSource.HYPERLIQUID
        assert info.balance == 1000.0
        assert info.leverage == 10
        assert info.margin_type == "cross"
        assert info.position == 1.5
        assert info.position_before == 1.0
        assert info.available is True
        assert info.error is None

    def test_kol_info_with_error(self):
        """测试带错误的 KolInfo"""
        from app.services.kol_info_provider import KolInfo, KolSource

        info = KolInfo(
            wallet="0x456",
            source=KolSource.BINANCE,
            available=False,
            error="API timeout"
        )

        assert info.available is False
        assert info.error == "API timeout"


class TestKolSource:
    """KolSource 枚举测试"""

    def test_kol_source_values(self):
        """测试 KolSource 枚举值"""
        from app.services.kol_info_provider import KolSource

        assert KolSource.HYPERLIQUID.value == "hyperliquid"
        assert KolSource.BINANCE.value == "binance"
        assert KolSource.GATE.value == "gate"


class MockPosition:
    """模拟持仓数据"""
    def __init__(self, size, leverage, leverage_type):
        self.size = size
        self.leverage = leverage
        self.leverage_type = leverage_type


class MockKolState:
    """模拟 KolState"""
    def __init__(self, account_value, positions):
        self.account_value = account_value
        self.positions = positions


class TestKolInfoProviderHyperliquid:
    """KolInfoProvider Hyperliquid 测试"""

    @pytest.fixture
    def provider(self):
        """创建 KolInfoProvider 实例"""
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    @pytest.mark.asyncio
    async def test_get_hyperliquid_kol_info_success(self, provider):
        """测试成功获取 HL KOL 信息"""
        mock_state = MockKolState(
            account_value=5000.0,
            positions={"BTC": MockPosition(size=1.5, leverage=10, leverage_type="cross")}
        )

        with patch('app.services.hyperliquid.trading.kol_state_cache.get_kol_state_cache') as mock_get_cache:
            mock_cache = MagicMock()
            mock_cache.get_state = AsyncMock(return_value=mock_state)
            mock_get_cache.return_value = mock_cache

            result = await provider.get_kol_info(
                wallet="0x123",
                coin="BTC",
                source="hyperliquid"
            )

            assert result.wallet == "0x123"
            assert result.source.value == "hyperliquid"
            assert result.balance == 5000.0
            assert result.position == 1.5
            assert result.leverage == 10
            assert result.available is True

    @pytest.mark.asyncio
    async def test_get_hyperliquid_kol_info_no_state(self, provider):
        """测试 HL KOL 状态未获取"""
        with patch('app.services.hyperliquid.trading.kol_state_cache.get_kol_state_cache') as mock_get_cache:
            mock_cache = MagicMock()
            mock_cache.get_state = AsyncMock(return_value=None)
            mock_get_cache.return_value = mock_cache

            result = await provider.get_kol_info(
                wallet="0x123",
                coin="BTC",
                source="hyperliquid"
            )

            assert result.available is False
            assert result.error is not None

    @pytest.mark.asyncio
    async def test_get_hyperliquid_kol_info_exception(self, provider):
        """测试 HL KOL 信息获取异常"""
        with patch('app.services.hyperliquid.trading.kol_state_cache.get_kol_state_cache') as mock_get_cache:
            mock_cache = MagicMock()
            mock_cache.get_state = AsyncMock(side_effect=Exception("Redis error"))
            mock_get_cache.return_value = mock_cache

            result = await provider.get_kol_info(
                wallet="0x123",
                coin="BTC",
                source="hyperliquid"
            )

            assert result.available is False
            assert "Redis error" in result.error


class TestKolInfoProviderBinance:
    """KolInfoProvider Binance 测试"""

    @pytest.fixture
    def provider(self):
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    @pytest.fixture
    def mock_adapter(self):
        adapter = MagicMock()
        adapter.get_balance = AsyncMock(return_value=2000.0)
        adapter.get_positions = AsyncMock(return_value=[
            {'symbol': 'BTCUSDT', 'size': 1.5, 'leverage': 10},
            {'symbol': 'ETHUSDT', 'size': 0.0, 'leverage': 5}
        ])
        return adapter

    @pytest.mark.asyncio
    async def test_get_binance_kol_info_success(self, provider, mock_adapter):
        """测试成功获取 Binance KOL 信息"""
        with patch.object(provider, '_get_adapter', AsyncMock(return_value=mock_adapter)):
            result = await provider.get_kol_info(
                wallet="binance_user",
                coin="BTC",
                source="binance",
                api_key="test_key",
                api_secret="test_secret",
                is_testnet=True
            )

            assert result.wallet == "binance_user"
            assert result.source.value == "binance"
            assert result.balance == 2000.0
            assert result.position == 1.5
            assert result.leverage == 10
            assert result.available is True

    @pytest.mark.asyncio
    async def test_get_binance_kol_info_no_keys(self, provider):
        """测试 Binance KOL 缺少 API 密钥"""
        result = await provider.get_kol_info(
            wallet="binance_user",
            coin="BTC",
            source="binance"
        )

        assert result.available is False
        assert "fallback" in result.error.lower() or result.error is not None

    @pytest.mark.asyncio
    async def test_get_binance_kol_info_exception(self, provider):
        """测试 Binance KOL 信息获取异常"""
        mock_adapter = MagicMock()
        mock_adapter.get_balance = AsyncMock(side_effect=Exception("Binance API error"))
        mock_adapter.get_positions = AsyncMock(return_value=[])

        with patch.object(provider, '_get_adapter', AsyncMock(return_value=mock_adapter)):
            result = await provider.get_kol_info(
                wallet="binance_user",
                coin="BTC",
                source="binance",
                api_key="test_key",
                api_secret="test_secret",
                is_testnet=True
            )

            assert result.available is False
            assert "Binance API error" in result.error


class TestKolInfoProviderGate:
    """KolInfoProvider Gate 测试"""

    @pytest.fixture
    def provider(self):
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    @pytest.fixture
    def mock_adapter(self):
        adapter = MagicMock()
        adapter.get_balance = AsyncMock(return_value=3000.0)
        adapter.get_positions = AsyncMock(return_value=[
            {'symbol': 'BTCUSDT', 'size': 2.0, 'leverage': 20}
        ])
        return adapter

    @pytest.mark.asyncio
    async def test_get_gate_kol_info_success(self, provider, mock_adapter):
        """测试成功获取 Gate KOL 信息"""
        with patch.object(provider, '_get_adapter', AsyncMock(return_value=mock_adapter)):
            result = await provider.get_kol_info(
                wallet="gate_user",
                coin="BTC",
                source="gate",
                api_key="test_key",
                api_secret="test_secret",
                is_testnet=False
            )

            assert result.wallet == "gate_user"
            assert result.source.value == "gate"
            assert result.balance == 3000.0
            assert result.position == 2.0
            assert result.leverage == 20
            assert result.available is True

    @pytest.mark.asyncio
    async def test_get_gate_kol_info_no_keys(self, provider):
        """测试 Gate KOL 缺少 API 密钥"""
        result = await provider.get_kol_info(
            wallet="gate_user",
            coin="BTC",
            source="gate"
        )

        assert result.available is False


class TestKolInfoProviderFallback:
    """KolInfoProvider 回退信息测试"""

    @pytest.fixture
    def provider(self):
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    def test_fallback_info_hyperliquid(self, provider):
        """测试 Hyperliquid 回退信息"""
        result = provider._get_fallback_info("0x123", "hyperliquid")

        assert result.wallet == "0x123"
        assert result.source.value == "hyperliquid"
        assert result.balance == 0
        assert result.leverage == 10
        assert result.available is False

    def test_fallback_info_unknown_source(self, provider):
        """测试未知来源的回退信息"""
        result = provider._get_fallback_info("0x456", "unknown")

        # 未知来源默认使用 Hyperliquid
        assert result.source.value == "hyperliquid"
        assert result.available is False


class TestKolInfoProviderUnsupported:
    """KolInfoProvider 不支持来源测试"""

    @pytest.fixture
    def provider(self):
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    @pytest.mark.asyncio
    async def test_unsupported_source(self, provider):
        """测试不支持的来源"""
        result = await provider.get_kol_info(
            wallet="0x123",
            coin="BTC",
            source="unsupported"
        )

        assert result.available is False
        assert result.source.value == "hyperliquid"  # 默认回退


class TestKolInfoProviderAdapterCaching:
    """KolInfoProvider 适配器缓存测试"""

    @pytest.fixture
    def provider(self):
        from app.services.kol_info_provider import KolInfoProvider
        return KolInfoProvider()

    @pytest.mark.asyncio
    async def test_adapter_caching(self, provider):
        """测试适配器缓存"""
        from app.services.exchange.factory import ExchangeAdapterFactory

        with patch.object(ExchangeAdapterFactory, 'create_binance', wraps=ExchangeAdapterFactory.create_binance) as mock_create:
            adapter1 = await provider._get_adapter("binance", "key1", "secret1", True)
            adapter2 = await provider._get_adapter("binance", "key1", "secret1", True)
            adapter3 = await provider._get_adapter("binance", "key2", "secret2", True)

            # 相同 key 的适配器应该被缓存
            assert adapter1 is adapter2
            # 不同的 key 应该创建新的适配器
            assert adapter3 is not adapter1
            # create_binance 实际被调用次数（至少 2 次）
            assert mock_create.call_count >= 2


class TestGetKolInfoProviderSingleton:
    """KolInfoProvider 单例测试"""

    def test_get_kol_info_provider_returns_same_instance(self):
        """测试获取同一个单例"""
        from app.services.kol_info_provider import get_kol_info_provider

        provider1 = get_kol_info_provider()
        provider2 = get_kol_info_provider()

        assert provider1 is provider2
