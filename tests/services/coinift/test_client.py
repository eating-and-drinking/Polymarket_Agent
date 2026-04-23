"""Coinift 服务单元测试"""

import pytest
import asyncio
import httpx
from unittest.mock import AsyncMock, patch, MagicMock
from datetime import datetime, timedelta

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.coinift.client import CoiniftService, get_coinift_service
import app.services.coinift.client as client_module


class TestCoiniftService:
    """测试 CoiniftService 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()


    def test_base_url(self):
        """测试基础 URL"""
        assert self.service.BASE_URL == "https://coinift.net"
        assert self.service.LOGIN_URL == "https://coinift.net/api/auth/sign-in/email"

    def test_get_headers(self):
        """测试通用请求头"""
        headers = self.service._get_headers()

        assert headers["Accept"] == "*/*"
        assert headers["Origin"] == "https://coinift.net"
        assert "Mozilla/5.0" in headers["User-Agent"]
        assert headers["Origin"] == "https://coinift.net"

    @pytest.mark.asyncio
    async def test_ensure_cookies_when_none(self):
        """测试有 cookie 时不重新登录"""
        # 设置有效的 cookie
        self.service._cookies = {"test": "cookie"}
        self.service._cookie_expires = datetime.now() + timedelta(days=1)

        result = await self.service._ensure_cookies()

        assert result == {"test": "cookie"}

    @pytest.mark.asyncio
    async def test_ensure_cookies_expired(self):
        """测试 cookie 过期时重新登录"""
        with patch.object(self.service, '_login', new_callable=AsyncMock) as mock_login:
            mock_login.return_value = None
            self.service._cookies = {"test": "cookie"}
            self.service._cookie_expires = datetime.now() - timedelta(hours=1)  # 已过期

            result = await self.service._ensure_cookies()

            assert result == {"test": "cookie"}
            mock_login.assert_called_once()

    @pytest.mark.asyncio
    async def test_ensure_cookies_valid(self):
        """测试有效 cookie 不重新登录"""
        with patch.object(self.service, '_login', new_callable=AsyncMock) as mock_login:
            self.service._cookies = {"test": "cookie"}
            self.service._cookie_expires = datetime.now() + timedelta(days=1)  # 有效

            result = await self.service._ensure_cookies()

            assert result == {"test": "cookie"}
            mock_login.assert_not_called()

    @pytest.mark.asyncio
    async def test_login_success(self):
        """测试登录成功"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "__Secure-better-auth.session_token=test_token_123; Path=/; HttpOnly; Secure; SameSite=Lax"
        }
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service._login()

            assert self.service._cookies == {"__Secure-better-auth.session_token": "test_token_123"}
            assert self.service._cookie_expires is not None

    @pytest.mark.asyncio
    async def test_login_no_cookie(self):
        """测试登录未返回 cookie"""
        mock_response = MagicMock()
        mock_response.headers = {}  # 无 set-cookie
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            with pytest.raises(Exception) as exc_info:
                await self.service._login()

            assert "未获取到 cookie" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_banker_success(self):
        """测试获取交易员数据"""
        expected_response = {"data": {"traders": []}}

        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = expected_response
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                result = await self.service.get_banker(coinSymbol="BTC", tradingType="realtime")

                assert result == expected_response

    @pytest.mark.asyncio
    async def test_get_banker_request_payload(self):
        """测试获取交易员数据的请求载荷"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_banker(coinSymbol="BTC", tradingType="realtime")

                # 验证请求内容
                call_args = mock_client.post.call_args
                payload = call_args.kwargs.get('json') or call_args[1].get('json')
                assert payload["coinSymbol"] == "BTC"
                assert payload["tradingType"] == "realtime"

    @pytest.mark.asyncio
    async def test_get_alerts_success(self):
        """测试获取报警列表"""
        expected_response = {"data": {"alerts": []}}

        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = expected_response
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                result = await self.service.get_alerts(page=1, pageSize=20)

                assert result == expected_response

    @pytest.mark.asyncio
    async def test_get_alerts_request_params(self):
        """测试获取报警列表的请求参数"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts(page=2, pageSize=50)

                # 验证请求参数
                call_args = mock_client.get.call_args
                params = call_args.kwargs.get('params') or call_args[1].get('params')
                assert params["page"] == 2
                assert params["pageSize"] == 50

    @pytest.mark.asyncio
    async def test_get_alerts_with_alert_type(self):
        """测试获取报警列表带 alertType 参数"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts(page=1, pageSize=20, alertType="long")

                # 验证请求参数包含 alertType
                call_args = mock_client.get.call_args
                params = call_args.kwargs.get('params') or call_args[1].get('params')
                assert params["alertType"] == "long"
                assert params["page"] == 1

    @pytest.mark.asyncio
    async def test_get_alerts_with_coin_symbol(self):
        """测试获取报警列表带 coinSymbol 参数"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts(page=1, pageSize=20, coinSymbol="BTC")

                # 验证请求参数包含 coinSymbol
                call_args = mock_client.get.call_args
                params = call_args.kwargs.get('params') or call_args[1].get('params')
                assert params["coinSymbol"] == "BTC"
                assert params["page"] == 1

    @pytest.mark.asyncio
    async def test_get_alerts_with_all_params(self):
        """测试获取报警列表带所有参数"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts(
                    page=1,
                    pageSize=20,
                    alertType="short",
                    coinSymbol="ETH"
                )

                # 验证请求参数包含所有参数
                call_args = mock_client.get.call_args
                params = call_args.kwargs.get('params') or call_args[1].get('params')
                assert params["page"] == 1
                assert params["pageSize"] == 20
                assert params["alertType"] == "short"
                assert params["coinSymbol"] == "ETH"

    @pytest.mark.asyncio
    async def test_get_war_room_success(self):
        """测试获取战斗室数据"""
        expected_response = {"data": {"room": {}}}

        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = expected_response
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                result = await self.service.get_war_room(coinSymbol="BTC", timeframe="15min")

                assert result == expected_response

    @pytest.mark.asyncio
    async def test_get_war_room_request_payload(self):
        """测试获取战斗室数据的请求载荷"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_war_room(coinSymbol="ETH", timeframe="1h")

                # 验证请求内容
                call_args = mock_client.post.call_args
                payload = call_args.kwargs.get('json') or call_args[1].get('json')
                assert payload["coinSymbol"] == "ETH"
                assert payload["timeframe"] == "1h"

    @pytest.mark.asyncio
    async def test_api_request_error(self):
        """测试 API 请求错误处理"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.side_effect = httpx.RequestError("Connection failed")
                MockClient.return_value.__aenter__.return_value = mock_client

                with pytest.raises(httpx.RequestError):
                    await self.service.get_banker(coinSymbol="BTC")

    @pytest.mark.asyncio
    async def test_api_http_error(self):
        """测试 API HTTP 错误"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.side_effect = httpx.HTTPStatusError(
                    "Error",
                    request=MagicMock(),
                    response=MagicMock(status_code=500)
                )
                MockClient.return_value.__aenter__.return_value = mock_client

                with pytest.raises(httpx.HTTPStatusError):
                    await self.service.get_banker(coinSymbol="BTC")


class TestCoiniftServiceRequestHeaders:
    """测试 CoiniftService 请求头"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_banker_request_headers(self):
        """测试交易员请求头"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_banker(coinSymbol="BTC")

                call_args = mock_client.post.call_args
                headers = call_args.kwargs.get('headers') or call_args[1].get('headers')
                assert headers["Content-Type"] == "text/plain;charset=UTF-8"
                assert "dashboard" in headers["Referer"]

    @pytest.mark.asyncio
    async def test_alerts_request_headers(self):
        """测试报警列表请求头"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts()

                call_args = mock_client.get.call_args
                headers = call_args.kwargs.get('headers') or call_args[1].get('headers')
                assert "radar" in headers["Referer"]

    @pytest.mark.asyncio
    async def test_war_room_request_headers(self):
        """测试战斗室请求头"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_war_room(coinSymbol="BTC")

                call_args = mock_client.post.call_args
                headers = call_args.kwargs.get('headers') or call_args[1].get('headers')
                assert headers["Content-Type"] == "application/json"
                assert "war-room" in headers["Referer"]


class TestCoiniftServiceCookies:
    """测试 Cookie 处理"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_cookies_passed_to_requests(self):
        """测试 cookie 传递给请求"""
        # 直接设置 _cookies
        self.service._cookies = {"__Secure-better-auth.session_token": "test_token_abc"}
        self.service._cookie_expires = datetime.now() + timedelta(days=1)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service.get_banker(coinSymbol="BTC")

            call_args = mock_client.post.call_args
            cookies = call_args.kwargs.get('cookies')
            assert cookies == {"__Secure-better-auth.session_token": "test_token_abc"}

    @pytest.mark.asyncio
    async def test_cookie_extraction(self):
        """测试 cookie 提取"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "__Secure-better-auth.session_token=extracted_token; Path=/; Max-Age=604800; HttpOnly; Secure; SameSite=Lax"
        }
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service._login()

            # 验证提取的 cookie 值（不含等号后面的部分）
            assert self.service._cookies == {"__Secure-better-auth.session_token": "extracted_token"}

    @pytest.mark.asyncio
    async def test_cookie_expiration_set(self):
        """测试 cookie 过期时间设置"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "__Secure-better-auth.session_token=test; Path=/; HttpOnly; Secure"
        }
        mock_response.raise_for_status = MagicMock()

        before_login = datetime.now()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service._login()

            # 验证过期时间在 6 天左右
            expected_min = before_login + timedelta(days=6) - timedelta(minutes=1)
            expected_max = before_login + timedelta(days=6) + timedelta(minutes=1)

            assert self.service._cookie_expires is not None
            assert expected_min < self.service._cookie_expires < expected_max


class TestCoiniftServiceConcurrency:
    """测试并发登录保护"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_concurrent_login_same_time(self):
        """测试并发请求同时登录只触发一次登录"""
        login_count = 0

        async def mock_login():
            nonlocal login_count
            login_count += 1
            # 模拟真实登录：设置 cookie
            self.service._cookies = {"__Secure-better-auth.session_token": f"token_{login_count}"}
            self.service._cookie_expires = datetime.now() + timedelta(days=1)

        with patch.object(self.service, '_login', side_effect=mock_login):
            # 设置已过期的 cookie
            self.service._cookies = {"test": "cookie"}
            self.service._cookie_expires = datetime.now() - timedelta(hours=1)

            # 并发执行多个请求
            tasks = [
                self.service._ensure_cookies()
                for _ in range(5)
            ]
            results = await asyncio.gather(*tasks)

            # 所有请求都应返回相同的 cookies (第一个登录设置的)
            assert all(r == {"__Secure-better-auth.session_token": "token_1"} for r in results)
            # 登录应该只被调用一次
            assert login_count == 1

    @pytest.mark.asyncio
    async def test_lock_acquired_before_login(self):
        """测试获取锁后才登录"""
        with patch.object(self.service, '_login', new_callable=AsyncMock) as mock_login:
            mock_login.return_value = None
            # 设置已过期的 cookie
            self.service._cookies = {"test": "cookie"}
            self.service._cookie_expires = datetime.now() - timedelta(hours=1)

            await self.service._ensure_cookies()

            # 验证登录被调用
            assert mock_login.call_count == 1


class TestCoiniftServiceCookieParsing:
    """测试 Cookie 解析"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_cookie_parsing_valid(self):
        """测试有效 cookie 解析"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "__Secure-better-auth.session_token=valid_token123; Path=/; HttpOnly; Secure; SameSite=Lax"
        }
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service._login()

            assert self.service._cookies == {"__Secure-better-auth.session_token": "valid_token123"}

    @pytest.mark.asyncio
    async def test_cookie_parsing_no_equals(self):
        """测试 cookie 不含等号的情况"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "__Secure-better-auth.session_token=; Path=/; HttpOnly; Secure"
        }
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            # 应该抛出异常，因为无法解析 cookie
            with pytest.raises(Exception) as exc_info:
                await self.service._login()

            assert "未获取到 cookie" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_cookie_parsing_multiple_cookies(self):
        """测试解析多个 cookie 的情况"""
        mock_response = MagicMock()
        mock_response.headers = {
            "set-cookie": "other_cookie=value; Path=/; HttpOnly, __Secure-better-auth.session_token=token123; Path=/; HttpOnly; Secure"
        }
        mock_response.raise_for_status = MagicMock()

        with patch('httpx.AsyncClient') as MockClient:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_response
            MockClient.return_value.__aenter__.return_value = mock_client

            await self.service._login()

            assert self.service._cookies == {"__Secure-better-auth.session_token": "token123"}


class TestCoiniftServiceValidation:
    """测试参数验证"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_get_banker_empty_coin_symbol(self):
        """测试交易员数据 coinSymbol 为空"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_banker(coinSymbol="")

        assert "coinSymbol 不能为空" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_banker_empty_coin_symbol_whitespace(self):
        """测试交易员数据 coinSymbol 为空白"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_banker(coinSymbol="   ")

        assert "coinSymbol 不能为空" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_banker_invalid_trading_type(self):
        """测试交易员数据 tradingType 无效"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_banker(coinSymbol="BTC", tradingType="invalid")

        assert "tradingType 无效" in str(exc_info.value)
        assert "realtime" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_alerts_page_less_than_1(self):
        """测试报警列表 page 小于 1"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_alerts(page=0)

        assert "page 必须大于等于 1" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_alerts_page_negative(self):
        """测试报警列表 page 为负数"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_alerts(page=-1)

        assert "page 必须大于等于 1" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_alerts_page_size_too_large(self):
        """测试报警列表 pageSize 超过 100"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_alerts(pageSize=101)

        assert "pageSize 必须在 1-100 之间" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_alerts_page_size_zero(self):
        """测试报警列表 pageSize 为 0"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_alerts(pageSize=0)

        assert "pageSize 必须在 1-100 之间" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_alerts_invalid_alert_type(self):
        """测试报警列表 alertType 无效"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_alerts(alertType="invalid")

        assert "alertType 无效" in str(exc_info.value)
        assert "long" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_war_room_empty_coin_symbol(self):
        """测试战斗室 coinSymbol 为空"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_war_room(coinSymbol="")

        assert "coinSymbol 不能为空" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_war_room_invalid_timeframe(self):
        """测试战斗室 timeframe 无效"""
        with pytest.raises(ValueError) as exc_info:
            await self.service.get_war_room(coinSymbol="BTC", timeframe="invalid")

        assert "timeframe 无效" in str(exc_info.value)
        assert "15min" in str(exc_info.value)


class TestCoiniftServiceValidationCoinSymbolNormalization:
    """测试 coinSymbol 规范化"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.service = CoiniftService()

    @pytest.mark.asyncio
    async def test_get_banker_coin_symbol_uppercase(self):
        """测试交易员数据 coinSymbol 转大写"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_banker(coinSymbol="btc")

                call_args = mock_client.post.call_args
                payload = call_args.kwargs.get('json') or call_args[1].get('json')
                assert payload["coinSymbol"] == "BTC"

    @pytest.mark.asyncio
    async def test_get_alerts_coin_symbol_uppercase(self):
        """测试报警列表 coinSymbol 转大写"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.get.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_alerts(coinSymbol="eth")

                call_args = mock_client.get.call_args
                params = call_args.kwargs.get('params') or call_args[1].get('params')
                assert params["coinSymbol"] == "ETH"

    @pytest.mark.asyncio
    async def test_get_war_room_coin_symbol_uppercase(self):
        """测试战斗室 coinSymbol 转大写"""
        with patch.object(self.service, '_ensure_cookies', new_callable=AsyncMock) as mock_ensure:
            mock_ensure.return_value = {"__Secure-better-auth.session_token": "test_token"}

            mock_response = MagicMock()
            mock_response.json.return_value = {}
            mock_response.raise_for_status = MagicMock()

            with patch('httpx.AsyncClient') as MockClient:
                mock_client = AsyncMock()
                mock_client.post.return_value = mock_response
                MockClient.return_value.__aenter__.return_value = mock_client

                await self.service.get_war_room(coinSymbol="sol")

                call_args = mock_client.post.call_args
                payload = call_args.kwargs.get('json') or call_args[1].get('json')
                assert payload["coinSymbol"] == "SOL"


class TestCoiniftServiceSingleton:
    """测试单例模式"""

    def setup_method(self):
        """每个测试前的初始化"""
        # 重置单例
        client_module._service = None

    def test_get_service_returns_singleton(self):
        """测试获取同一服务实例"""
        service1 = get_coinift_service()
        service2 = get_coinift_service()

        assert service1 is service2

    def test_get_service_type(self):
        """测试服务类型"""
        service = get_coinift_service()
        assert isinstance(service, CoiniftService)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
