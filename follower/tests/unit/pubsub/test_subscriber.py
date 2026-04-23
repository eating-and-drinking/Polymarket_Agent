"""Subscriber 模块测试"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestConfigSubscriber:
    """ConfigSubscriber 测试"""

    @pytest.fixture
    def subscriber(self):
        """创建订阅器实例"""
        from backend.follower.pubsub.subscriber import ConfigSubscriber

        return ConfigSubscriber()

    def test_register_callback(self, subscriber):
        """测试注册回调"""

        async def dummy_callback(data):
            pass

        subscriber.register_callback("kol_add", dummy_callback)

        assert "kol_add" in subscriber._callbacks
        assert subscriber._callbacks["kol_add"] is dummy_callback

    def test_register_multiple_callbacks(self, subscriber):
        """测试注册多个回调"""

        async def callback1(data):
            pass

        async def callback2(data):
            pass

        subscriber.register_callback("kol_add", callback1)
        subscriber.register_callback("kol_remove", callback2)

        assert len(subscriber._callbacks) == 2

    @pytest.mark.asyncio
    async def test_subscribe(self, subscriber):
        """测试订阅"""
        # pubsub() 是同步方法，不是协程
        mock_pubsub = MagicMock()
        mock_pubsub.subscribe = AsyncMock()
        mock_redis = MagicMock()
        mock_redis.pubsub.return_value = mock_pubsub

        with patch("backend.follower.pubsub.subscriber.get_redis", return_value=mock_redis):
            await subscriber.subscribe(["kol:add", "kol:remove"])

        assert subscriber._running is True
        mock_pubsub.subscribe.assert_called_once()

    @pytest.mark.asyncio
    async def test_unsubscribe(self, subscriber):
        """测试取消订阅"""
        mock_redis = AsyncMock()
        mock_pubsub = AsyncMock()
        mock_redis.pubsub.return_value = mock_pubsub
        subscriber._pubsub = mock_pubsub
        subscriber._running = True

        with patch("backend.follower.pubsub.subscriber.get_redis", return_value=mock_redis):
            await subscriber.unsubscribe()

        assert subscriber._running is False
        assert subscriber._pubsub is None

    @pytest.mark.asyncio
    async def test_unsubscribe_not_running(self, subscriber):
        """测试未运行时取消订阅"""
        subscriber._running = False

        await subscriber.unsubscribe()  # 不应抛出异常

    @pytest.mark.asyncio
    async def test_handle_message_registered(self, subscriber):
        """测试处理已注册的消息"""
        callback = AsyncMock()
        subscriber.register_callback("kol_add", callback)

        message = {"type": "kol_add", "kol_id": 1}

        await subscriber._handle_message("kol:add", message)

        callback.assert_called_once_with(message)

    @pytest.mark.asyncio
    async def test_handle_message_unregistered(self, subscriber):
        """测试处理未注册的消息"""
        # 不注册任何回调

        message = {"type": "unknown_type", "data": "test"}

        # 不应抛出异常
        await subscriber._handle_message("unknown", message)

    @pytest.mark.asyncio
    async def test_handle_message_exception(self, subscriber):
        """测试处理消息时异常"""

        async def failing_callback(data):
            raise Exception("Callback error")

        subscriber.register_callback("kol_add", failing_callback)

        message = {"type": "kol_add", "kol_id": 1}

        # 不应抛出异常（被捕获）
        await subscriber._handle_message("kol:add", message)

    def test_is_running(self, subscriber):
        """测试运行状态"""
        assert subscriber.is_running is False

        subscriber._running = True
        assert subscriber.is_running is True


class TestSubscriberIntegration:
    """订阅器集成测试（模拟）"""

    @pytest.mark.asyncio
    async def test_message_flow(self):
        """测试消息流程"""
        from backend.follower.pubsub.subscriber import ConfigSubscriber

        received_messages = []

        async def on_kol_add(data):
            received_messages.append(("kol_add", data))

        subscriber = ConfigSubscriber()
        subscriber.register_callback("kol_add", on_kol_add)

        # pubsub() 是同步方法，不是协程
        mock_pubsub = MagicMock()

        async def mock_get_message(*args, **kwargs):
            await asyncio.sleep(0.01)  # 避免阻塞
            return None

        mock_pubsub.get_message = mock_get_message
        mock_pubsub.subscribe = AsyncMock()
        mock_redis = MagicMock()
        mock_redis.pubsub.return_value = mock_pubsub

        with patch("backend.follower.pubsub.subscriber.get_redis", return_value=mock_redis):
            # 启动订阅
            sub_task = asyncio.create_task(subscriber.subscribe(["kol:add"]))
            await asyncio.sleep(0.05)
            subscriber._running = False
            await sub_task

        # 无消息时也应该正常退出
        assert True  # 如果能到这里说明流程正常
