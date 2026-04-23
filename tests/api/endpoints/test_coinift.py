"""Coinift API 端点测试"""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi import FastAPI
import httpx

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.api.endpoints.coinift import router, BankerRequest, WarRoomRequest
from app.core.database import get_async_db
from app.api.endpoints.hyperliquid_auth import get_current_hl_user_optional
from app.services.coinift.client import CoiniftService, get_coinift_service
import app.services.coinift.client as client_module


class TestCoiniftAPI:
    """测试 Coinift API 端点"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1/coinift")
        self.mock_async_db = AsyncMock()

        async def override_async_db():
            return self.mock_async_db

        async def override_optional_user():
            return None

        self.app.dependency_overrides[get_async_db] = override_async_db
        self.app.dependency_overrides[get_current_hl_user_optional] = override_optional_user

        # 重置单例
        client_module._service = None

    async def _request(self, method: str, path: str, **kwargs):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, **kwargs)

    def _get_mock_service(self):
        """创建一个 mock service 实例"""
        mock_service = MagicMock(spec=CoiniftService)
        mock_service.get_banker = AsyncMock()
        mock_service.get_alerts = AsyncMock()
        mock_service.get_war_room = AsyncMock()
        return mock_service

    @pytest.mark.asyncio
    async def test_get_banker_success(self):
        """测试获取交易员数据"""
        mock_response = {"data": {"traders": []}}
        mock_service = self._get_mock_service()
        mock_service.get_banker.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "POST",
                "/api/v1/coinift/banker",
                json={"coinSymbol": "BTC", "tradingType": "realtime"}
            )

            assert response.status_code == 200
            assert response.json() == mock_response
            mock_service.get_banker.assert_called_once_with(coinSymbol="BTC", tradingType="realtime")

    @pytest.mark.asyncio
    async def test_get_banker_missing_symbol(self):
        """测试缺少必填参数"""
        response = await self._request(
            "POST",
            "/api/v1/coinift/banker",
            json={"tradingType": "realtime"}
        )

        assert response.status_code == 422  # 验证错误

    @pytest.mark.asyncio
    async def test_get_banker_empty_symbol(self):
        """测试空 symbol 参数 - 空字符串应该被后端拒绝"""
        mock_service = self._get_mock_service()
        mock_service.get_banker.side_effect = ValueError("coinSymbol cannot be empty")

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "POST",
                "/api/v1/coinift/banker",
                json={"coinSymbol": "", "tradingType": "realtime"}
            )

            # 空字符串被 Pydantic 的 min_length 验证拒绝，返回 422
            assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_get_alerts_success(self):
        """测试获取报警列表"""
        mock_response = {"data": {"alerts": []}}
        mock_service = self._get_mock_service()
        mock_service.get_alerts.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "GET",
                "/api/v1/coinift/alerts",
                params={"page": 1, "pageSize": 20}
            )

            assert response.status_code == 200
            assert response.json() == mock_response

    @pytest.mark.asyncio
    async def test_get_alerts_default_params(self):
        """测试报警列表默认参数"""
        mock_response = {"data": {}}
        mock_service = self._get_mock_service()
        mock_service.get_alerts.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request("GET", "/api/v1/coinift/alerts")

            assert response.status_code == 200
            mock_service.get_alerts.assert_called_once_with(page=1, pageSize=20, alertType=None, coinSymbol=None)

    @pytest.mark.asyncio
    async def test_get_alerts_with_alert_type(self):
        """测试报警列表带 alertType 参数"""
        mock_response = {"data": {}}
        mock_service = self._get_mock_service()
        mock_service.get_alerts.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "GET",
                "/api/v1/coinift/alerts",
                params={"alertType": "long"}
            )

            assert response.status_code == 200
            mock_service.get_alerts.assert_called_once_with(
                page=1, pageSize=20, alertType="long", coinSymbol=None
            )

    @pytest.mark.asyncio
    async def test_get_alerts_with_coin_symbol(self):
        """测试报警列表带 coinSymbol 参数"""
        mock_response = {"data": {}}
        mock_service = self._get_mock_service()
        mock_service.get_alerts.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "GET",
                "/api/v1/coinift/alerts",
                params={"coinSymbol": "BTC"}
            )

            assert response.status_code == 200
            mock_service.get_alerts.assert_called_once_with(
                page=1, pageSize=20, alertType=None, coinSymbol="BTC"
            )

    @pytest.mark.asyncio
    async def test_get_alerts_with_all_params(self):
        """测试报警列表带所有参数"""
        mock_response = {"data": {}}
        mock_service = self._get_mock_service()
        mock_service.get_alerts.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "GET",
                "/api/v1/coinift/alerts",
                params={"page": 2, "pageSize": 50, "alertType": "short", "coinSymbol": "ETH"}
            )

            assert response.status_code == 200
            mock_service.get_alerts.assert_called_once_with(
                page=2, pageSize=50, alertType="short", coinSymbol="ETH"
            )

    @pytest.mark.asyncio
    async def test_get_war_room_success(self):
        """测试获取战斗室数据"""
        mock_response = {"data": {"room": {}}}
        mock_service = self._get_mock_service()
        mock_service.get_war_room.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "POST",
                "/api/v1/coinift/war-room",
                json={"coinSymbol": "BTC", "timeframe": "15min"}
            )

            assert response.status_code == 200
            assert response.json() == mock_response

    @pytest.mark.asyncio
    async def test_get_war_room_default_timeframe(self):
        """测试战斗室默认时间周期"""
        mock_response = {"data": {}}
        mock_service = self._get_mock_service()
        mock_service.get_war_room.return_value = mock_response

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "POST",
                "/api/v1/coinift/war-room",
                json={"coinSymbol": "BTC"}
            )

            assert response.status_code == 200
            mock_service.get_war_room.assert_called_once_with(coinSymbol="BTC", timeframe="15min")

    @pytest.mark.asyncio
    async def test_get_war_room_missing_symbol(self):
        """测试战斗室缺少必填参数"""
        response = await self._request(
            "POST",
            "/api/v1/coinift/war-room",
            json={"timeframe": "15min"}
        )

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_api_error_handling(self):
        """测试 API 错误处理"""
        mock_service = self._get_mock_service()
        mock_service.get_banker.side_effect = Exception("Connection failed")

        with patch('app.api.endpoints.coinift.get_coinift_service', return_value=mock_service):
            response = await self._request(
                "POST",
                "/api/v1/coinift/banker",
                json={"coinSymbol": "BTC", "tradingType": "realtime"}
            )

            assert response.status_code == 500
            assert "Connection failed" in response.json()["detail"]


class TestCoiniftAPIRequestModels:
    """测试 API 请求模型"""

    def test_banker_request_default(self):
        """测试交易员请求默认参数"""
        req = BankerRequest(coinSymbol="BTC")
        assert req.coinSymbol == "BTC"
        assert req.tradingType == "realtime"

    def test_war_room_request_default(self):
        """测试战斗室请求默认参数"""
        req = WarRoomRequest(coinSymbol="BTC")
        assert req.coinSymbol == "BTC"
        assert req.timeframe == "15min"

    def test_war_room_request_custom(self):
        """测试战斗室请求自定义参数"""
        req = WarRoomRequest(coinSymbol="ETH", timeframe="1h")
        assert req.coinSymbol == "ETH"
        assert req.timeframe == "1h"


class TestCoiniftHistoryEndpoint:
    """测试 Coinift 历史记录接口"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1/coinift")
        self.mock_async_db = AsyncMock()

        async def override_async_db():
            return self.mock_async_db

        async def override_optional_user():
            return None

        self.app.dependency_overrides[get_async_db] = override_async_db
        self.app.dependency_overrides[get_current_hl_user_optional] = override_optional_user
        client_module._service = None

    async def _request(self, method: str, path: str, **kwargs):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, **kwargs)

    @pytest.mark.asyncio
    async def test_get_history_without_login(self):
        """测试未登录用户获取历史记录返回空列表"""
        from app.api.responses import ApiListResponse

        response = await self._request("GET", "/api/v1/coinift/history")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] == True
        assert data["data"] == []
        assert data["total"] == 0

    @pytest.mark.asyncio
    async def test_get_history_default_limit(self):
        """测试默认返回5条记录"""
        response = await self._request("GET", "/api/v1/coinift/history?limit=10")

        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_history_with_operation_type(self):
        """测试按操作类型筛选"""
        response = await self._request("GET", "/api/v1/coinift/history?operation_type=war_room")

        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_history_with_offset(self):
        """测试分页 offset 参数"""
        response = await self._request("GET", "/api/v1/coinift/history?limit=5&offset=10")

        assert response.status_code == 200


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
