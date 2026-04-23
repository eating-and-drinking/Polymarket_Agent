"""Prices API 端点测试"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import FastAPI
import httpx

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.api.endpoints.prices import router, get_active_symbols
from app.api.endpoints.auth import get_current_active_user
from app.models.models import User, TradingSymbol


class TestPricesAPI:
    """测试 Prices API 端点"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1/prices")

    async def _request(self, method: str, path: str, **kwargs):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, **kwargs)

    def _mock_user(self):
        """创建 mock 用户"""
        user = MagicMock(spec=User)
        user.id = 1
        user.username = "testuser"
        user.email = "test@test.com"
        user.is_admin = False
        user.is_active = True
        return user

    def _mock_symbols(self):
        """创建 mock 交易对数据"""
        symbols = []
        for i in range(3):
            symbol = MagicMock(spec=TradingSymbol)
            symbol.id = i + 1
            symbol.symbol = f"TESTUSDT"
            symbol.base_asset = "TEST"
            symbol.quote_asset = "USDT"
            symbol.is_active = True
            symbol.min_qty = 0.001
            symbol.max_qty = 100.0
            symbol.step_size = 0.001
            symbol.min_price = 0.01
            symbol.max_price = 10000.0
            symbol.tick_size = 0.01
            symbols.append(symbol)
        return symbols

    @pytest.mark.asyncio
    async def test_get_active_symbols_success(self):
        """测试获取活跃交易对列表成功"""
        mock_user = self._mock_user()
        mock_symbols = self._mock_symbols()

        # Mock db.execute 返回值
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = mock_symbols

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await get_active_symbols(mock_user, mock_db)

        assert len(result) == 3
        assert result[0]["symbol"] == "TESTUSDT"
        assert result[0]["base_asset"] == "TEST"
        assert result[0]["quote_asset"] == "USDT"

    @pytest.mark.asyncio
    async def test_get_active_symbols_empty(self):
        """测试获取活跃交易对列表为空"""
        mock_user = self._mock_user()

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await get_active_symbols(mock_user, mock_db)

        assert result == []

    def test_router_has_symbols_endpoint(self):
        """验证 /symbols 路由存在"""
        routes = [r.path for r in self.app.routes]
        assert "/symbols" in routes or any("symbols" in r for r in routes)

    @pytest.mark.asyncio
    async def test_get_current_price_requires_auth(self):
        """测试获取当前价格需要认证"""
        response = await self._request("GET", "/api/v1/prices/current/BTCUSDT")
        # 未认证应该返回 401/403
        assert response.status_code in [401, 403]

    @pytest.mark.asyncio
    async def test_get_24hr_ticker_requires_auth(self):
        """测试获取24小时数据需要认证"""
        response = await self._request("GET", "/api/v1/prices/24hr/BTCUSDT")
        assert response.status_code in [401, 403]

    @pytest.mark.asyncio
    async def test_get_symbols_requires_auth(self):
        """测试获取交易对列表需要认证"""
        response = await self._request("GET", "/api/v1/prices/symbols")
        assert response.status_code in [401, 403]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
