"""HyperliquidMonitor 单元测试"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))


@pytest.fixture
def monitor():
    with patch("backend.follower.monitor.hyperliquid.get_settings") as mock_get_settings:
        mock_get_settings.return_value = MagicMock(
            HYPERLIQUID_WS_URL="wss://example.invalid/ws",
            HYPERLIQUID_INFO_URL="https://example.invalid/info",
            USE_PROXY=False,
            HTTPS_PROXY=None,
        )
        from backend.follower.monitor.hyperliquid import HyperliquidMonitor

        return HyperliquidMonitor()


class TestReconnect:
    @pytest.mark.asyncio
    async def test_reconnect_reschedules_after_handshake_failure(self, monitor):
        monitor._running = True
        monitor._subscribed_coins = {"BTC"}
        monitor._fetch_perp_coins = AsyncMock(return_value=["BTC"])
        monitor._connect_and_subscribe = AsyncMock(side_effect=lambda coins: None)
        monitor._schedule_reconnect = AsyncMock()
        monitor._receive_task = None
        monitor._ws = None

        with patch("backend.follower.monitor.hyperliquid.asyncio.sleep", new=AsyncMock()):
            await monitor._reconnect()

        monitor._schedule_reconnect.assert_awaited_once()
        monitor._connect_and_subscribe.assert_awaited_once_with(["BTC"])


class TestSubscriptionAckHandling:
    @pytest.mark.asyncio
    async def test_wait_for_subscription_acks_does_not_read_from_websocket(self, monitor):
        monitor._running = True
        monitor._pending_subscriptions = {"BTC"}
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._ws.recv = AsyncMock(side_effect=AssertionError("recv should stay in receive loop"))

        async def confirm_ack():
            await asyncio.sleep(0.01)
            monitor._pending_subscriptions.clear()

        confirm_task = asyncio.create_task(confirm_ack())
        await monitor._wait_for_subscription_acks()
        await confirm_task

        monitor._ws.recv.assert_not_called()

    @pytest.mark.asyncio
    async def test_start_creates_receive_loop_before_connect(self, monitor):
        monitor._heartbeat_loop = AsyncMock()

        async def fake_connect():
            assert monitor._receive_task is not None

        monitor._connect = AsyncMock(side_effect=fake_connect)

        await monitor.start()

        monitor._connect.assert_awaited_once()
