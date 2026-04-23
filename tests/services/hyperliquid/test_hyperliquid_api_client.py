"""HyperliquidAPIClient 单元测试"""

import sys
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, ".")

from app.services.hyperliquid.api.hyperliquid_api_client import HyperliquidAPIClient


@pytest.mark.asyncio
async def test_get_meta_and_asset_ctxs_uses_cache(monkeypatch):
    client = HyperliquidAPIClient()
    client._post = AsyncMock(return_value={"universe": [{"name": "BTC", "szDecimals": 5}]})
    redis_get = AsyncMock(return_value=None)
    redis_setex = AsyncMock()
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.get", redis_get)
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.setex", redis_setex)

    first = await client.get_meta_and_asset_ctxs()
    second = await client.get_meta_and_asset_ctxs()

    assert first == second
    client._post.assert_awaited_once()
    redis_get.assert_awaited_once()
    redis_setex.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_meta_and_asset_ctxs_force_refresh_bypasses_cache(monkeypatch):
    client = HyperliquidAPIClient()
    client._post = AsyncMock(side_effect=[
        {"universe": [{"name": "BTC", "szDecimals": 5}]},
        {"universe": [{"name": "BTC", "szDecimals": 4}]},
    ])
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.get", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.setex", AsyncMock())

    first = await client.get_meta_and_asset_ctxs()
    second = await client.get_meta_and_asset_ctxs(force_refresh=True)

    assert first != second
    assert client._post.await_count == 2


@pytest.mark.asyncio
async def test_get_meta_and_asset_ctxs_returns_redis_and_refreshes_in_background(monkeypatch):
    client = HyperliquidAPIClient()
    client._post = AsyncMock(return_value={"universe": [{"name": "BTC", "szDecimals": 5}]})
    redis_get = AsyncMock(return_value={"universe": [{"name": "BTC", "szDecimals": 5}]})
    redis_setex = AsyncMock()
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.get", redis_get)
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.setex", redis_setex)

    result = await client.get_meta_and_asset_ctxs()
    refresh_task = client._meta_and_asset_ctxs_refresh_task
    assert refresh_task is not None
    await refresh_task

    assert result == {"universe": [{"name": "BTC", "szDecimals": 5}]}
    redis_get.assert_awaited_once()
    client._post.assert_awaited_once()
    assert client._meta_and_asset_ctxs_cache == result
    redis_setex.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_meta_and_asset_ctxs_waits_remote_when_redis_misses(monkeypatch):
    client = HyperliquidAPIClient()
    client._post = AsyncMock(return_value={"universe": [{"name": "ETH", "szDecimals": 4}]})
    redis_get = AsyncMock(return_value=None)
    redis_setex = AsyncMock()
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.get", redis_get)
    monkeypatch.setattr("app.services.hyperliquid.api.hyperliquid_api_client.redis_client.setex", redis_setex)

    result = await client.get_meta_and_asset_ctxs()

    assert result == {"universe": [{"name": "ETH", "szDecimals": 4}]}
    redis_get.assert_awaited_once()
    client._post.assert_awaited_once()
    redis_setex.assert_awaited_once()
