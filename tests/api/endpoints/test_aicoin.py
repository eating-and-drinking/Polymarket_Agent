"""Aicoin API 端点测试"""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi import FastAPI
import httpx

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.api.endpoints.aicoin import router, WhaleStatsRequest, ExchangeBalancesRequest, WhaleEventsRequest, SmartMoneyPositionsRequest
from app.api.endpoints.hyperliquid_auth import get_current_hl_user
from app.core.database import get_async_db
from app.services.aicoin.client import AicoinService, get_aicoin_service
import app.services.aicoin.client as aicoin_client_module


class TestAicoinAPI:
    """测试 Aicoin API 端点"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1/aicoin")
        self.mock_async_db = AsyncMock()

        async def override_async_db():
            return self.mock_async_db

        self.app.dependency_overrides[get_async_db] = override_async_db

        # 重置单例
        aicoin_client_module._service = None

    async def _post(self, path: str, json: dict):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(path, json=json)

    def _get_mock_service(self):
        """创建一个 mock service 实例"""
        mock_service = MagicMock(spec=AicoinService)
        mock_service.get_whale_stats = AsyncMock()
        mock_service.get_exchange_btc_balances = AsyncMock()
        mock_service.get_whale_events = AsyncMock()
        mock_service.get_smart_money_positions = AsyncMock()
        return mock_service

    def _mock_membership_service(self):
        mock = MagicMock()
        mock.check_feature_access = AsyncMock(return_value=(True, -1))
        return mock

    def _mock_user(self):
        from app.models.hyperliquid_models import HLUser
        return HLUser(id=1, username="test", email="test@test.com",
                      hashed_password="hash", is_premium=False,
                      membership_level="free", membership_started_at=None)

    async def _mock_current_user(self):
        return self._mock_user()

    @pytest.mark.asyncio
    async def test_get_whale_stats_success(self):
        """测试获取主力总持"""
        # service 返回完整响应，包含计算 ROE 所需的字段
        mock_response = {
            "data": {
                "totalPosition": 1000000,
                "longPosition": 600000,
                "shortPosition": 400000,
                "totalMargin": 100000,
                "longMargin": 60000,
                "shortMargin": 40000,
                "totalPnl": 20000,
                "longPnl": 10000,
                "shortPnl": 10000,
                "totalFunding": -1000,
                "longFunding": 500,
                "shortFunding": -1500,
                "longRate": 0.6,
                "shortRate": 0.4,
                "longMarginRate": 0.6,
                "shortMarginRate": 0.4,
                "timestamp": 123456
            }
        }
        mock_service = self._get_mock_service()
        mock_service.get_whale_stats.return_value = mock_response

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post("/api/v1/aicoin/whale/stats", json={})

                assert response.status_code == 200
                data = response.json()["data"]
                # 验证基本字段
                assert data["totalPosition"] == 1000000
                assert data["longPosition"] == 600000
                # 验证 ROE 计算字段
                assert "totalRoe" in data
                assert "longRoe" in data
                assert "shortRoe" in data
                assert data["totalRoe"] == pytest.approx(0.2, rel=1e-3)  # 20000/100000
                assert data["longRoe"] == pytest.approx(0.1667, rel=1e-3)  # 10000/60000
                assert data["shortRoe"] == pytest.approx(0.25, rel=1e-3)  # 10000/40000
                mock_service.get_whale_stats.assert_called_once_with(lan="cn")

    @pytest.mark.asyncio
    async def test_get_exchange_btc_balances_success(self):
        """测试获取交易所资金流向"""
        mock_response = {"data": {"timestamp": 123456, "exchanges": []}}
        mock_service = self._get_mock_service()
        mock_service.get_exchange_btc_balances.return_value = mock_response

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post("/api/v1/aicoin/exchange/balances", json={})

            assert response.status_code == 200
            assert response.json() == {"success": True, "data": {"timestamp": 123456, "exchanges": []}}
            mock_service.get_exchange_btc_balances.assert_called_once_with(lan="cn")

    @pytest.mark.asyncio
    async def test_get_whale_events_success(self):
        """测试获取鲸鱼动态"""
        mock_response = {"data": [{"userId": "0x123", "coin": "BTC"}]}
        mock_service = self._get_mock_service()
        mock_service.get_whale_events.return_value = mock_response
        mock_hl_client = MagicMock()
        mock_hl_client.get_user_portfolio = AsyncMock(return_value=[])

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                with patch(
                    'app.services.hyperliquid.api.hyperliquid_api_client.get_hyperliquid_client',
                    return_value=mock_hl_client
                ):
                    response = await self._post("/api/v1/aicoin/whale/events", json={})

            assert response.status_code == 200
            # 验证响应包含 monthPnl 和 totalRoe 字段
            result = response.json()
            assert result["success"] is True
            assert len(result["data"]) == 1
            assert result["data"][0]["userId"] == "0x123"
            assert result["data"][0]["coin"] == "BTC"
            assert "monthPnl" in result["data"][0]
            assert "totalRoe" in result["data"][0]
            mock_service.get_whale_events.assert_called_once_with(lan="cn")

    @pytest.mark.asyncio
    async def test_get_smart_money_positions_default(self):
        """测试获取最赚钱仓位榜默认参数"""
        mock_response = {"data": {"page": 1, "pageSize": 20, "total": 100, "rows": []}}
        mock_service = self._get_mock_service()
        mock_service.get_smart_money_positions.return_value = mock_response

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post("/api/v1/aicoin/smart-money/positions", json={})

            assert response.status_code == 200
            assert response.json() == {"success": True, "data": {"page": 1, "pageSize": 20, "total": 100, "rows": []}}
            mock_service.get_smart_money_positions.assert_called_once_with(
                lan="cn", page=1, page_size=20, sort="positionValue", order="desc"
            )

    @pytest.mark.asyncio
    async def test_get_smart_money_positions_custom_params(self):
        """测试获取最赚钱仓位榜自定义参数"""
        mock_response = {"data": {"page": 2, "pageSize": 50, "total": 100, "rows": []}}
        mock_service = self._get_mock_service()
        mock_service.get_smart_money_positions.return_value = mock_response

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post(
                    "/api/v1/aicoin/smart-money/positions",
                    json={"page": 2, "page_size": 50, "sort": "floatingPnl", "order": "asc"}
                )

            assert response.status_code == 200
            assert response.json() == {"success": True, "data": {"page": 2, "pageSize": 50, "total": 100, "rows": []}}
            mock_service.get_smart_money_positions.assert_called_once_with(
                lan="cn", page=2, page_size=50, sort="floatingPnl", order="asc"
            )

    @pytest.mark.asyncio
    async def test_get_smart_money_positions_invalid_sort(self):
        """测试无效的 sort 参数"""
        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            response = await self._post(
                "/api/v1/aicoin/smart-money/positions",
                json={"sort": "invalid_sort"}
            )

            assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_get_smart_money_positions_invalid_order(self):
        """测试无效的 order 参数"""
        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            response = await self._post(
                "/api/v1/aicoin/smart-money/positions",
                json={"order": "invalid_order"}
            )

            assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_api_error_handling(self):
        """测试 API 错误处理"""
        mock_service = self._get_mock_service()
        mock_service.get_whale_stats.side_effect = Exception("Connection failed")

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post("/api/v1/aicoin/whale/stats", json={})

            assert response.status_code == 500
            assert "Connection failed" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_service_value_error_handling(self):
        """测试服务层 ValueError 错误处理"""
        mock_service = self._get_mock_service()
        mock_service.get_smart_money_positions.side_effect = ValueError("排序字段无效")

        self.app.dependency_overrides[get_current_hl_user] = self._mock_current_user
        with patch('app.api.endpoints.aicoin.get_membership_service', return_value=self._mock_membership_service()):
            with patch('app.api.endpoints.aicoin.get_aicoin_service', return_value=mock_service):
                response = await self._post(
                    "/api/v1/aicoin/smart-money/positions",
                    json={"page": 1, "page_size": 20, "sort": "positionValue", "order": "desc"}
                )

            assert response.status_code == 422
            assert "排序字段无效" in response.json()["detail"]


class TestAicoinAPIRequestModels:
    """测试 API 请求模型"""

    def test_whale_stats_request_empty(self):
        """测试主力总持请求（空请求体）"""
        req = WhaleStatsRequest()
        assert req is not None

    def test_exchange_balances_request_empty(self):
        """测试交易所资金流向请求（空请求体）"""
        req = ExchangeBalancesRequest()
        assert req is not None

    def test_whale_events_request_empty(self):
        """测试鲸鱼动态请求（空请求体）"""
        req = WhaleEventsRequest()
        assert req is not None

    def test_smart_money_positions_request_default(self):
        """测试最赚钱仓位榜默认参数"""
        req = SmartMoneyPositionsRequest()
        assert req.page == 1
        assert req.page_size == 20
        assert req.sort == "positionValue"
        assert req.order == "desc"

    def test_smart_money_positions_request_custom(self):
        """测试最赚钱仓位榜自定义参数"""
        req = SmartMoneyPositionsRequest(page=2, page_size=50, sort="floatingPnl", order="asc")
        assert req.page == 2
        assert req.page_size == 50
        assert req.sort == "floatingPnl"
        assert req.order == "asc"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
