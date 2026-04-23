"""Tests for executor dependency wiring."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from executor.api.internal import get_command_service


class _FakeSessionContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeClientContext:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_get_command_service_wires_db_runtime_provider_event_and_callback_layers():
    fake_db = MagicMock()
    fake_http_client = MagicMock()

    with patch("executor.api.internal.AsyncSessionLocal", return_value=_FakeSessionContext(fake_db)), patch(
        "executor.api.internal.httpx.AsyncClient",
        return_value=_FakeClientContext(fake_http_client),
    ):
        generator = get_command_service()
        service = await anext(generator)

    assert service.db is fake_db
    assert service.event_service is not None
    assert service.event_service.db is fake_db
    assert service.event_service.callback_service is not None
    assert service.event_service.callback_service.db is fake_db
    assert service.event_service.callback_service.http_client is fake_http_client
    assert service.runtime_manager is not None
    assert service.provider is not None
