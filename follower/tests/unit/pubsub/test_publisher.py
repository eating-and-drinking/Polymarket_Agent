"""Publisher 模块测试"""

from unittest.mock import AsyncMock, patch

import pytest


class TestSignalPublisher:
    """SignalPublisher 测试"""

    @pytest.fixture
    def publisher(self):
        """创建发布器实例"""
        from backend.follower.pubsub.publisher import SignalPublisher

        return SignalPublisher()

    @pytest.mark.asyncio
    async def test_publish_trade_signal(self, publisher):
        """测试发布交易信号"""
        from backend.follower.schemas.kol import KolTradeEvent

        mock_publish = AsyncMock()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = KolTradeEvent(
                platform="hyperliquid",
                kol_id=1,
                wallet="0x123",
                coin="BTC",
                side="B",
                sz="0.5",
                px="50000.0",
                value="25000.0",
                tid=123,
                hash="0xabc",
                time=1711545600000,
            )
            await publisher.publish_trade_signal(event)

            mock_publish.assert_called_once()
            call_args = mock_publish.call_args
            assert call_args[0][0] == "kol:signal:1"
            message = call_args[0][1]
            assert message["type"] == "trade_signal"
            assert message["kol_id"] == 1
            assert message["coin"] == "BTC"
            assert message["side"] == "B"

    @pytest.mark.asyncio
    async def test_publish_trade_signal_disabled(self, publisher):
        """测试禁用时跳过发布"""
        from backend.follower.schemas.kol import KolTradeEvent

        mock_publish = AsyncMock()
        publisher.disable()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = KolTradeEvent(
                platform="hyperliquid",
                kol_id=1,
                wallet="0x123",
                coin="BTC",
                side="B",
                sz="0.5",
                px="50000.0",
                value="25000.0",
                tid=123,
                hash="0xabc",
                time=1711545600000,
            )
            await publisher.publish_trade_signal(event)
            mock_publish.assert_not_called()

    @pytest.mark.asyncio
    async def test_publish_trade_status(self, publisher):
        """测试发布交易状态"""
        mock_publish = AsyncMock()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            await publisher.publish_trade_status(kol_id=1, trade_id="123", status="filled", order_id="order_abc")

            mock_publish.assert_called_once()
            call_args = mock_publish.call_args
            assert call_args[0][0] == "kol:trade:status:123"
            message = call_args[0][1]
            assert message["type"] == "trade_status"
            assert message["status"] == "filled"
            assert message["order_id"] == "order_abc"

    @pytest.mark.asyncio
    async def test_publish_trade_status_with_error(self, publisher):
        """测试发布失败状态"""
        mock_publish = AsyncMock()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            await publisher.publish_trade_status(
                kol_id=1, trade_id="123", status="failed", error="Insufficient balance"
            )

            mock_publish.assert_called_once()
            message = mock_publish.call_args[0][1]
            assert message["status"] == "failed"
            assert message["error"] == "Insufficient balance"

    def test_enable_disable(self, publisher):
        """测试启用/禁用"""
        assert publisher.enabled is True

        publisher.disable()
        assert publisher.enabled is False

        publisher.enable()
        assert publisher.enabled is True


class TestPublishOrderUpdate:
    """publish_order_update 测试"""

    @pytest.fixture
    def publisher(self):
        from backend.follower.pubsub.publisher import SignalPublisher

        return SignalPublisher()

    @pytest.mark.asyncio
    async def test_publish_order_update(self, publisher):
        """测试发布订单状态更新"""
        from backend.follower.schemas.order import OrderUpdateEvent

        mock_publish = AsyncMock()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = OrderUpdateEvent(
                wallet="0xabc",
                oid=12345,
                coin="ETH",
                side="Buy",
                limit_px="3000.5",
                sz="0.5",
                orig_sz="1.0",
                status="open",
                status_timestamp=1711545600000,
            )
            await publisher.publish_order_update(event)

            mock_publish.assert_called_once()
            call_args = mock_publish.call_args
            assert call_args[0][0] == "user:order_update:12345"
            message = call_args[0][1]
            assert message["oid"] == 12345
            assert message["status"] == "open"

    @pytest.mark.asyncio
    async def test_publish_order_update_disabled(self, publisher):
        """测试禁用时跳过"""
        from backend.follower.schemas.order import OrderUpdateEvent

        mock_publish = AsyncMock()
        publisher.disable()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = OrderUpdateEvent(
                wallet="0xabc",
                oid=12345,
                coin="ETH",
                side="Buy",
                limit_px="3000",
                sz="0",
                orig_sz="0.1",
                status="filled",
                status_timestamp=0,
            )
            await publisher.publish_order_update(event)
            mock_publish.assert_not_called()


class TestPublishUserFill:
    """publish_user_fill 测试"""

    @pytest.fixture
    def publisher(self):
        from backend.follower.pubsub.publisher import SignalPublisher

        return SignalPublisher()

    @pytest.mark.asyncio
    async def test_publish_user_fill(self, publisher):
        """测试发布用户成交"""
        from backend.follower.schemas.order import UserFillEvent

        mock_publish = AsyncMock()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = UserFillEvent(
                wallet="0xdef456",
                tid=100,
                oid=12345,
                coin="ETH",
                px="3000.5",
                sz="0.5",
                side="Buy",
                time=1711545600000,
                dir="Open Long",
                closed_pnl="0",
                hash="0xhash",
                fee="0.5",
            )
            await publisher.publish_user_fill(event)

            mock_publish.assert_called_once()
            call_args = mock_publish.call_args
            assert call_args[0][0] == "user:fill:0xdef456"
            message = call_args[0][1]
            assert message["tid"] == 100
            assert message["wallet"] == "0xdef456"

    @pytest.mark.asyncio
    async def test_publish_user_fill_disabled(self, publisher):
        """测试禁用时跳过"""
        from backend.follower.schemas.order import UserFillEvent

        mock_publish = AsyncMock()
        publisher.disable()

        with patch("backend.follower.pubsub.publisher.publish", mock_publish):
            event = UserFillEvent(
                wallet="0xdef",
                tid=1,
                oid=2,
                coin="BTC",
                px="50000",
                sz="0.1",
                side="Sell",
                time=0,
                dir="Close Long",
                closed_pnl="0",
                hash="0x",
                fee="0",
            )
            await publisher.publish_user_fill(event)
            mock_publish.assert_not_called()


class TestSingleton:
    """单例测试"""

    def test_get_signal_publisher(self):
        """测试获取单例"""
        from backend.follower.pubsub.publisher import get_signal_publisher

        p1 = get_signal_publisher()
        p2 = get_signal_publisher()

        assert p1 is p2
