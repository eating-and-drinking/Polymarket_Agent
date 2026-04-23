"""Gate 交易服务测试"""
import pytest
from unittest.mock import Mock, AsyncMock, patch

from app.services.gate.trading_service import (
    GateTradingService,
    GateFuturesPosition,
    GateAccountBalance,
    get_gate_trading_service,
)


class TestGateTradingService:
    """测试交易服务"""

    def test_init_production(self):
        """测试初始化生产环境"""
        service = GateTradingService(is_testnet=False)
        assert "api.gateio.ws" in service.base_url
        assert "fx-ws.gateio.live" in service.ws_url

    def test_init_testnet(self):
        """测试初始化测试网"""
        service = GateTradingService(is_testnet=True)
        assert "testnet.gateio.ws" in service.base_url
        assert "testnet.gateio.live" in service.ws_url


class TestGateTradingServiceSignature:
    """测试签名生成"""

    def test_generate_signature(self):
        """测试签名生成"""
        service = GateTradingService()

        # 模拟签名
        sign = service._generate_signature(
            method="GET",
            endpoint="/futures/USDT/positions",
            query_string="contract=BTC_USDT",
            api_secret="test_secret"
        )

        assert sign is not None
        assert len(sign) == 128  # SHA512 hex is 128 chars


class TestGateTradingServiceModels:
    """测试数据模型"""

    def test_position_model(self):
        """测试持仓模型"""
        position = GateFuturesPosition(
            size=1.5,
            contract="BTC_USDT",
            entry_price=49000.0,
            mark_price=50000.0,
            leverage=10,
            pnl=1500.0
        )

        assert position.size == 1.5
        assert position.contract == "BTC_USDT"

    def test_balance_model(self):
        """测试余额模型"""
        balance = GateAccountBalance(
            available=10000.0,
            locked=500.0,
            total=10500.0
        )

        assert balance.available == 10000.0
        assert balance.total == 10500.0


class TestGateTradingServiceEndpoints:
    """测试 API 端点"""

    def test_get_all_positions_endpoint(self):
        """测试获取所有持仓端点"""
        service = GateTradingService()
        endpoint = service.get_all_positions.__code__.co_varnames

        assert "api_key" in endpoint
        assert "api_secret" in endpoint
        assert "settle" in endpoint

    def test_get_balance_endpoint(self):
        """测试获取余额端点"""
        service = GateTradingService()
        endpoint = service.get_balance.__code__.co_varnames

        assert "api_key" in endpoint
        assert "api_secret" in endpoint

    def test_place_order_endpoint(self):
        """测试下单端点"""
        service = GateTradingService()
        endpoint = service.place_order.__code__.co_varnames

        assert "contract" in endpoint
        assert "side" in endpoint
        assert "size" in endpoint


class TestGateTradingServiceSingleton:
    """测试单例模式"""

    def test_singleton_production(self):
        """测试生产环境单例"""
        with patch('app.services.gate.trading_service._gate_trading_service', None):
            service1 = get_gate_trading_service(is_testnet=False)
            service2 = get_gate_trading_service(is_testnet=False)
            assert service1 is service2

    def test_singleton_testnet(self):
        """测试测试网单例"""
        with patch('app.services.gate.trading_service._gate_trading_service', None):
            service1 = get_gate_trading_service(is_testnet=True)
            service2 = get_gate_trading_service(is_testnet=True)
            assert service1 is service2

    def test_different_instances_for_different_networks(self):
        """测试不同网络创建不同实例"""
        with patch('app.services.gate.trading_service._gate_trading_service', None):
            service1 = get_gate_trading_service(is_testnet=False)
            service2 = get_gate_trading_service(is_testnet=True)
            assert service1 is not service2
            assert service1.is_testnet != service2.is_testnet


class TestGateTradingServiceHTTPMethods:
    """测试 HTTP 方法支持"""

    def test_supported_methods(self):
        """测试支持的 HTTP 方法"""
        service = GateTradingService()

        # 检查类属性
        assert hasattr(service, 'BASE_URL')
        assert hasattr(service, 'TESTNET_URL')
        assert hasattr(service, 'WS_URL')
        assert hasattr(service, 'WS_TESTNET_URL')

    def test_url_formats(self):
        """测试 URL 格式"""
        service = GateTradingService()

        assert service.BASE_URL.startswith("https://")
        assert service.WS_URL.startswith("wss://")


class TestGateTradingServiceAPIFormat:
    """测试 API 格式"""

    def test_futures_endpoint_format(self):
        """测试期货端点格式"""
        service = GateTradingService()

        # 检查端点是否正确（BASE_URL 是基础 URL，完整端点会拼接）
        # https://api.gateio.ws/api/v4/futures/USDT/positions
        assert service.BASE_URL == "https://api.gateio.ws/api/v4"
        assert "/api/v4" in service.BASE_URL
