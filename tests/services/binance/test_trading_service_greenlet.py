"""
测试 binance trading_service.py 中的 MissingGreenlet 修复

验证 async 函数中使用 SessionLocal() 不会导致 MissingGreenlet 错误
"""

import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import os

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.binance.trading_service import BinanceAPIError, BinanceService


class TestBinanceServiceGreenletFix:
    """测试 BinanceService 的 greenlet 修复"""

    @pytest.fixture
    def service(self):
        """创建服务实例"""
        return BinanceService()

    @pytest.mark.asyncio
    async def test_get_api_timeout_no_greenlet_error(self, service):
        """
        测试 get_api_timeout 不会抛出 MissingGreenlet 错误

        验证点：
        1. 函数能正常执行完成
        2. 返回值是整数类型
        3. 不会抛出 MissingGreenlet 错误
        """
        async_to_thread = AsyncMock(side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs))

        with patch('app.services.binance.trading_service.SessionLocal') as mock_session_local, patch(
            'app.services.binance.trading_service.asyncio.to_thread',
            async_to_thread,
        ):
            mock_db = MagicMock()
            mock_session_local.return_value = mock_db

            # 模拟查询无结果
            mock_query = MagicMock()
            mock_db.query.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.first.return_value = None

            result = await service.get_api_timeout()

            assert isinstance(result, int)
            # 应该是默认值，因为没有配置
            assert result == service.api_timeout
            async_to_thread.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_api_timeout_with_config(self, service):
        """测试有配置时的 get_api_timeout"""
        async_to_thread = AsyncMock(side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs))

        with patch('app.services.binance.trading_service.SessionLocal') as mock_session_local, patch(
            'app.services.binance.trading_service.asyncio.to_thread',
            async_to_thread,
        ):
            mock_db = MagicMock()
            mock_session_local.return_value = mock_db

            # 模拟查询到配置
            mock_config = MagicMock()
            mock_config.config_value = "30"

            mock_query = MagicMock()
            mock_db.query.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.first.return_value = mock_config

            result = await service.get_api_timeout()

            assert result == 30
            assert service.api_timeout == 30
            async_to_thread.assert_awaited_once()


class TestBinanceServiceCore:
    """测试 BinanceService 核心功能"""

    @pytest.fixture
    def service(self):
        """创建服务实例"""
        return BinanceService()

    def test_service_initialization(self):
        """测试服务初始化"""
        service = BinanceService()
        assert service.session is None
        assert service.api_timeout == 60  # 默认超时

    @pytest.mark.asyncio
    async def test_initialize_already_initialized(self, service):
        """测试重复初始化不会重复创建 session"""
        service.session = MagicMock()
        service.session.closed = False

        await service.initialize()

        # 不应该创建新的 session
        assert service.session is not None

    @pytest.mark.asyncio
    async def test_initialize_ignores_env_proxy_for_binance_requests(self, service):
        """测试 Binance 请求不会继承系统代理环境变量，避免打乱 API 白名单 IP"""
        mock_session = MagicMock()
        mock_session.closed = False

        with patch.object(service, "get_api_timeout", AsyncMock(return_value=60)), patch.object(
            service, "_sync_server_time", AsyncMock()
        ), patch(
            "app.services.binance.trading_service.aiohttp.ClientSession",
            return_value=mock_session,
        ) as mock_client_session, patch.dict(
            os.environ, {"HTTP_PROXY": "http://127.0.0.1:7897"}, clear=False
        ):
            await service.initialize()

        assert service.session is mock_session
        assert mock_client_session.call_args.kwargs["trust_env"] is False

    @pytest.mark.asyncio
    async def test_make_request_logs_business_error_without_double_braces(self, service):
        """测试业务错误日志保留原始 JSON 花括号，不再输出双大括号"""

        class MockResponse:
            status = 400

            async def json(self):
                return {"code": -2015, "msg": "Invalid API-key"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class MockSession:
            closed = False

            def request(self, **kwargs):
                return MockResponse()

        service.session = MockSession()

        with patch("app.services.binance.trading_service.logger") as mock_logger, patch(
            "app.services.binance.trading_service.get_binance_logger", return_value=MagicMock()
        ):
            with pytest.raises(BinanceAPIError):
                await service._make_request(
                    "GET",
                    "/fapi/v1/userTrades",
                    params={"symbol": "BTCUSDT"},
                    signed=True,
                    api_key="key",
                    secret_key="secret",
                )

        error_message = mock_logger.error.call_args[0][0]
        assert "{{" not in error_message
        assert "}}" not in error_message
        assert "{'code': -2015, 'msg': 'Invalid API-key'}" in error_message

    @pytest.mark.asyncio
    async def test_make_request_timeout_uses_concise_error_logging(self, service):
        """测试超时重试耗尽时记录简洁错误，不打印 exception traceback。"""

        class MockSession:
            closed = False

            def request(self, **kwargs):
                raise asyncio.TimeoutError()

        service.session = MockSession()

        with patch("app.services.binance.trading_service.logger") as mock_logger, patch(
            "app.services.binance.trading_service.get_binance_logger", return_value=MagicMock()
        ), patch("app.services.binance.trading_service.asyncio.sleep", AsyncMock()):
            with pytest.raises(BinanceAPIError, match="请求超时"):
                await service._make_request(
                    "GET",
                    "/fapi/v1/userTrades",
                    params={"symbol": "BTCUSDT"},
                    signed=True,
                    api_key="key",
                    secret_key="secret",
                )

        mock_logger.exception.assert_not_called()
        error_message = mock_logger.error.call_args[0][0]
        assert "请求超时" in error_message
        assert "GET /fapi/v1/userTrades" in error_message

    @pytest.mark.asyncio
    async def test_make_request_retry_warning_includes_timeout_type(self, service):
        """测试重试 warning 在 TimeoutError 无消息时仍会输出异常类型。"""

        attempts = {"count": 0}

        class MockResponse:
            status = 200

            async def json(self):
                return {"ok": True}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class MockSession:
            closed = False

            def request(self, **kwargs):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise asyncio.TimeoutError()
                return MockResponse()

        service.session = MockSession()

        with patch("app.services.binance.trading_service.logger") as mock_logger, patch(
            "app.services.binance.trading_service.get_binance_logger", return_value=MagicMock()
        ), patch("app.services.binance.trading_service.asyncio.sleep", AsyncMock()):
            result = await service._make_request(
                "GET",
                "/fapi/v1/userTrades",
                params={"symbol": "BTCUSDT", "limit": 500, "fromId": 123},
                signed=True,
                api_key="key",
                secret_key="secret",
            )

        assert result == {"ok": True}
        warning_message = mock_logger.warning.call_args[0][0]
        assert "第1次重试" in warning_message
        assert "TimeoutError" in warning_message
        assert "GET /fapi/v1/userTrades" in warning_message
        assert "url=https://fapi.binance.com/fapi/v1/userTrades" in warning_message
        assert "network=prod" in warning_message
        assert "symbol=BTCUSDT" in warning_message
        assert "limit=500" in warning_message
        assert "fromId=123" in warning_message
        assert "api_key=key***" in warning_message
        assert "timeout=60s" in warning_message

    @pytest.mark.asyncio
    async def test_make_request_cancelled_error_passthrough(self, service):
        """测试任务取消时直接向上抛出 CancelledError，不包装成 BinanceAPIError。"""

        class MockSession:
            closed = False

            def request(self, **kwargs):
                raise asyncio.CancelledError()

        service.session = MockSession()

        with patch("app.services.binance.trading_service.logger") as mock_logger, patch(
            "app.services.binance.trading_service.get_binance_logger", return_value=MagicMock()
        ):
            with pytest.raises(asyncio.CancelledError):
                await service._make_request(
                    "GET",
                    "/fapi/v1/userTrades",
                    params={"symbol": "BTCUSDT"},
                    signed=True,
                    api_key="key",
                    secret_key="secret",
                )

        mock_logger.error.assert_not_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
