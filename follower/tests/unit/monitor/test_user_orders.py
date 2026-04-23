"""UserOrderMonitor 模块测试"""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))


class TestUserOrderMonitorInit:
    """初始化和常量测试"""

    def test_default_max_wallets(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            monitor = UserOrderMonitor()
        assert monitor._max_wallets == 350

    def test_custom_max_wallets(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            monitor = UserOrderMonitor(max_wallets=100)
        assert monitor._max_wallets == 100

    def test_initial_state(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            monitor = UserOrderMonitor()
        assert len(monitor._subscribed_wallets) == 0
        assert len(monitor._pending_wallets) == 0
        assert len(monitor._snapshot_received) == 0
        assert monitor._reconnect_count == 0


class TestLoadWallets:
    """钱包加载测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    def test_load_wallets_buffers_when_not_connected(self, monitor):
        """未连接时缓冲钱包"""
        monitor.load_wallets(["0xAAA", "0xBBB"])
        assert monitor._pending_wallets == ["0xaaa", "0xbbb"]

    def test_load_wallets_normalizes_to_lowercase(self, monitor):
        """钱包地址转换为小写"""
        monitor.load_wallets(["0xABC", "0xDEF"])
        assert all(w == w.lower() for w in monitor._pending_wallets)

    @pytest.mark.asyncio
    async def test_load_wallets_subscribes_when_connected(self, monitor):
        """已连接时立即订阅"""
        monitor._ws = MagicMock()
        monitor._running = True
        with patch.object(monitor, "_subscribe_all", new_callable=AsyncMock) as mock_sub:
            monitor.load_wallets(["0xAAA"])
            await asyncio.sleep(0.01)  # let create_task execute
            mock_sub.assert_called_once()


class TestSubscribeWallet:
    """单钱包订阅/取消订阅测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    @pytest.mark.asyncio
    async def test_subscribe_buffers_when_not_connected(self, monitor):
        """未连接时加入缓冲"""
        await monitor.subscribe_wallet("0xAAA")
        assert "0xaaa" in monitor._pending_wallets

    @pytest.mark.asyncio
    async def test_subscribe_skips_duplicate(self, monitor):
        """已订阅的钱包跳过"""
        monitor._subscribed_wallets.add("0xaaa")
        monitor._ws = MagicMock()
        monitor._running = True
        with patch.object(monitor, "_send_subscribe", new_callable=AsyncMock) as mock_send:
            await monitor.subscribe_wallet("0xAAA")
            mock_send.assert_not_called()

    @pytest.mark.asyncio
    async def test_subscribe_rejects_over_limit(self, monitor):
        """超过上限的钱包拒绝订阅"""
        monitor._max_wallets = 2
        monitor._subscribed_wallets = {"0x1", "0x2"}
        monitor._ws = MagicMock()
        monitor._running = True
        with patch.object(monitor, "_send_subscribe", new_callable=AsyncMock) as mock_send:
            await monitor.subscribe_wallet("0x3")
            mock_send.assert_not_called()

    @pytest.mark.asyncio
    async def test_subscribe_sends_when_connected(self, monitor):
        """已连接时发送订阅"""
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._running = True
        with patch.object(monitor, "_send_subscribe", new_callable=AsyncMock) as mock_send:
            await monitor.subscribe_wallet("0xNEW")
            mock_send.assert_called_once_with("0xnew")
            assert "0xnew" in monitor._subscribed_wallets

    @pytest.mark.asyncio
    async def test_subscribe_requeues_wallet_when_send_not_performed(self, monitor):
        """发送未实际发生时，不应标记订阅成功"""
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._running = True

        with patch.object(monitor, "_send_subscribe", new=AsyncMock(return_value=False)):
            with patch.object(monitor, "_schedule_reconnect", new_callable=AsyncMock) as mock_reconnect:
                await monitor.subscribe_wallet("0xAAA")

        assert "0xaaa" not in monitor._subscribed_wallets
        assert "0xaaa" in monitor._pending_wallets
        mock_reconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unsubscribe_clears_state(self, monitor):
        """取消订阅清除状态"""
        monitor._subscribed_wallets.add("0xaaa")
        monitor._snapshot_received["0xaaa"] = True
        monitor._pending_wallets = ["0xaaa"]
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._ws.send = AsyncMock()
        monitor._running = True

        await monitor.unsubscribe_wallet("0xAAA")

        assert "0xaaa" not in monitor._subscribed_wallets
        assert "0xaaa" not in monitor._snapshot_received
        assert "0xaaa" not in monitor._pending_wallets
        # 发送了 2 个 unsubscribe 消息（orderUpdates + userFills）
        assert monitor._ws.send.call_count == 2


class TestSendSubscribe:
    """_send_subscribe 测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    @pytest.mark.asyncio
    async def test_sends_two_subscriptions(self, monitor):
        """为每个钱包发送 orderUpdates + userFills 两个订阅"""
        mock_ws = MagicMock()
        mock_ws.state.name = "OPEN"
        mock_ws.send = AsyncMock()
        monitor._ws = mock_ws

        result = await monitor._send_subscribe("0xabc")

        assert result is True
        assert mock_ws.send.call_count == 2
        calls = [json.loads(c[0][0]) for c in mock_ws.send.call_args_list]
        types = {c["subscription"]["type"] for c in calls}
        assert types == {"orderUpdates", "userFills"}
        for call in calls:
            assert call["method"] == "subscribe"
            assert call["subscription"]["user"] == "0xabc"

    @pytest.mark.asyncio
    async def test_returns_false_when_socket_not_open(self, monitor):
        """连接未就绪时返回 False"""
        monitor._ws = MagicMock()
        monitor._ws.state.name = "CLOSED"

        assert await monitor._send_subscribe("0xabc") is False


class TestSubscribeAll:
    """批量订阅测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    @pytest.mark.asyncio
    async def test_requeues_wallet_when_send_not_performed(self, monitor):
        """批量订阅发送未实际发生时，应重新排队"""
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._running = True

        with patch.object(monitor, "_send_subscribe", new=AsyncMock(return_value=False)):
            with patch.object(monitor, "_schedule_reconnect", new_callable=AsyncMock) as mock_reconnect:
                with patch.object(monitor, "_wait_for_subscription_acks", new_callable=AsyncMock):
                    await monitor._subscribe_all(["0xaaa"])

        assert "0xaaa" not in monitor._subscribed_wallets
        assert "0xaaa" in monitor._pending_wallets
        assert ("orderUpdates", "0xaaa") not in monitor._pending_sub_acks
        assert ("userFills", "0xaaa") not in monitor._pending_sub_acks
        mock_reconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_requeues_wallet_when_subscription_ack_missing(self, monitor):
        """ACK 缺失时，不应标记订阅成功"""
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._ws.send = AsyncMock()
        monitor._running = True

        async def fake_wait_for_acks():
            monitor._pending_sub_acks.discard(("orderUpdates", "0xaaa"))
            monitor._confirmed_sub_acks.add(("orderUpdates", "0xaaa"))

        with patch.object(monitor, "_wait_for_subscription_acks", side_effect=fake_wait_for_acks):
            with patch.object(monitor, "_schedule_reconnect", new_callable=AsyncMock) as mock_reconnect:
                await monitor._subscribe_all(["0xaaa"])

        assert "0xaaa" not in monitor._subscribed_wallets
        assert "0xaaa" in monitor._pending_wallets
        mock_reconnect.assert_awaited_once()


class TestSubscriptionAckWait:
    """等待 ACK 测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings") as mock_get_settings:
            mock_get_settings.return_value = MagicMock(HYPERLIQUID_WS_URL="wss://example.invalid/ws")
            from backend.follower.monitor.user_orders import UserOrderMonitor

            return UserOrderMonitor()

    @pytest.mark.asyncio
    async def test_wait_for_subscription_acks_does_not_read_from_websocket(self, monitor):
        monitor._running = True
        monitor._pending_sub_acks.add(("orderUpdates", "0xabc"))
        monitor._subscription_ack_event = asyncio.Event()
        monitor._ws = MagicMock()
        monitor._ws.state.name = "OPEN"
        monitor._ws.recv = AsyncMock(side_effect=AssertionError("recv should stay in receive loop"))

        wait_task = asyncio.create_task(monitor._wait_for_subscription_acks())
        await asyncio.sleep(0)

        monitor._process_ack(
            {
                "channel": "subscriptionResponse",
                "data": {
                    "method": "subscribe",
                    "subscription": {"type": "orderUpdates", "user": "0xABC"},
                },
            }
        )

        await wait_task

        monitor._ws.recv.assert_not_awaited()
        assert ("orderUpdates", "0xabc") in monitor._confirmed_sub_acks


class TestProcessAck:
    """ACK 处理测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    def test_process_valid_ack(self, monitor):
        """处理有效 ACK"""
        monitor._subscription_ack_event = asyncio.Event()
        monitor._pending_sub_acks.add(("orderUpdates", "0xabc"))
        msg = {
            "channel": "subscriptionResponse",
            "data": {
                "method": "subscribe",
                "subscription": {"type": "orderUpdates", "user": "0xABC"},
            },
        }
        monitor._process_ack(msg)
        assert ("orderUpdates", "0xabc") not in monitor._pending_sub_acks
        assert ("orderUpdates", "0xabc") in monitor._confirmed_sub_acks

    def test_process_ack_sets_subscription_event(self, monitor):
        """处理 ACK 时应唤醒等待中的订阅流程"""
        monitor._subscription_ack_event = asyncio.Event()
        monitor._pending_sub_acks.add(("orderUpdates", "0xabc"))

        monitor._process_ack(
            {
                "channel": "subscriptionResponse",
                "data": {
                    "method": "subscribe",
                    "subscription": {"type": "orderUpdates", "user": "0xABC"},
                },
            }
        )

        assert monitor._subscription_ack_event.is_set() is True

    def test_ignores_non_subscription_response(self, monitor):
        """忽略非 subscriptionResponse"""
        monitor._pending_sub_acks.add(("orderUpdates", "0xabc"))
        msg = {"channel": "pong"}
        monitor._process_ack(msg)
        assert ("orderUpdates", "0xabc") in monitor._pending_sub_acks


class TestHandleMessage:
    """消息处理测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    @pytest.mark.asyncio
    async def test_order_updates_dispatches(self, monitor):
        """orderUpdates 频道分发到 _on_order_update"""
        with patch.object(monitor, "_on_order_update", new_callable=AsyncMock) as mock_handler:
            msg = {
                "channel": "orderUpdates",
                "data": [
                    {
                        "order": {
                            "coin": "ETH",
                            "oid": 1,
                            "side": "B",
                            "sz": "0.1",
                            "origSz": "0.5",
                            "limitPx": "3000",
                        },
                        "status": "open",
                        "statusTimestamp": 1000,
                    },
                ],
            }
            await monitor._handle_message(json.dumps(msg))
            mock_handler.assert_called_once()

    @pytest.mark.asyncio
    async def test_order_updates_handles_array(self, monitor):
        """orderUpdates data 是数组，每项调用一次"""
        with patch.object(monitor, "_on_order_update", new_callable=AsyncMock) as mock_handler:
            msg = {
                "channel": "orderUpdates",
                "data": [
                    {"order": {"coin": "ETH", "oid": 1}, "status": "open", "statusTimestamp": 0},
                    {"order": {"coin": "BTC", "oid": 2}, "status": "filled", "statusTimestamp": 0},
                ],
            }
            await monitor._handle_message(json.dumps(msg))
            assert mock_handler.call_count == 2

    @pytest.mark.asyncio
    async def test_user_fills_skips_snapshot(self, monitor):
        """userFills isSnapshot=True 跳过"""
        with patch.object(monitor, "_on_user_fill", new_callable=AsyncMock) as mock_handler:
            msg = {
                "channel": "userFills",
                "data": {
                    "isSnapshot": True,
                    "user": "0xABC",
                    "fills": [{"tid": 1}],
                },
            }
            await monitor._handle_message(json.dumps(msg))
            mock_handler.assert_not_called()
            assert monitor._snapshot_received.get("0xabc") is True

    @pytest.mark.asyncio
    async def test_user_fills_processes_non_snapshot(self, monitor):
        """userFills isSnapshot=False 处理 fills"""
        with patch.object(monitor, "_on_user_fill", new_callable=AsyncMock) as mock_handler:
            msg = {
                "channel": "userFills",
                "data": {
                    "isSnapshot": False,
                    "user": "0xABC",
                    "fills": [
                        {
                            "tid": 1,
                            "oid": 10,
                            "coin": "ETH",
                            "px": "3000",
                            "sz": "0.1",
                            "side": "B",
                            "time": 1000,
                            "dir": "Open Long",
                            "closedPnl": "0",
                            "hash": "0xh",
                            "fee": "0.01",
                        },
                    ],
                },
            }
            await monitor._handle_message(json.dumps(msg))
            mock_handler.assert_called_once_with("0xabc", msg["data"]["fills"][0])

    @pytest.mark.asyncio
    async def test_pong_updates_last_message_time(self, monitor):
        """pong 更新最后消息时间"""
        monitor._last_message_time = 0
        msg = {"channel": "pong"}
        await monitor._handle_message(json.dumps(msg))
        assert monitor._last_message_time > 0

    @pytest.mark.asyncio
    async def test_subscription_response_dispatches_to_ack(self, monitor):
        """subscriptionResponse 分发到 _process_ack"""
        monitor._pending_sub_acks.add(("orderUpdates", "0xabc"))
        msg = {
            "channel": "subscriptionResponse",
            "data": {
                "method": "subscribe",
                "subscription": {"type": "orderUpdates", "user": "0xABC"},
            },
        }
        await monitor._handle_message(json.dumps(msg))
        assert ("orderUpdates", "0xabc") in monitor._confirmed_sub_acks

    @pytest.mark.asyncio
    async def test_invalid_json_does_not_raise(self, monitor):
        """无效 JSON 不抛异常"""
        await monitor._handle_message("not json")  # should not raise


class TestOnOrderUpdate:
    """_on_order_update 方法测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        m._signal_publisher = MagicMock()
        m._signal_publisher.publish_order_update = AsyncMock()
        return m

    @pytest.mark.asyncio
    async def test_publishes_order_update_event(self, monitor):
        """正常发布订单更新事件"""
        item = {
            "order": {
                "coin": "ETH",
                "oid": 12345,
                "side": "B",
                "limitPx": "3000.5",
                "sz": "0.5",
                "origSz": "1.0",
            },
            "status": "open",
            "statusTimestamp": 1711545600000,
        }
        await monitor._on_order_update(item)
        monitor._signal_publisher.publish_order_update.assert_called_once()
        event = monitor._signal_publisher.publish_order_update.call_args[0][0]
        assert event.oid == 12345
        assert event.coin == "ETH"
        assert event.side == "Buy"  # B -> Buy
        assert event.status == "open"

    @pytest.mark.asyncio
    async def test_skips_when_no_oid(self, monitor):
        """缺少 oid 跳过"""
        item = {"order": {"coin": "ETH"}, "status": "open", "statusTimestamp": 0}
        await monitor._on_order_update(item)
        monitor._signal_publisher.publish_order_update.assert_not_called()

    @pytest.mark.asyncio
    async def test_side_a_maps_to_sell(self, monitor):
        """side A 映射为 Sell"""
        item = {
            "order": {"coin": "BTC", "oid": 1, "side": "A", "limitPx": "50000", "sz": "0", "origSz": "0.1"},
            "status": "filled",
            "statusTimestamp": 0,
        }
        await monitor._on_order_update(item)
        event = monitor._signal_publisher.publish_order_update.call_args[0][0]
        assert event.side == "Sell"


class TestOnUserFill:
    """_on_user_fill 方法测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        m._signal_publisher = MagicMock()
        m._signal_publisher.publish_user_fill = AsyncMock()
        return m

    @pytest.mark.asyncio
    async def test_publishes_fill_event(self, monitor):
        """正常发布成交事件"""
        fill = {
            "tid": 100,
            "oid": 12345,
            "coin": "ETH",
            "px": "3000.5",
            "sz": "0.5",
            "side": "B",
            "time": 1711545600000,
            "dir": "Open Long",
            "closedPnl": "0",
            "hash": "0xhash",
            "fee": "0.5",
        }
        await monitor._on_user_fill("0xabc", fill)
        monitor._signal_publisher.publish_user_fill.assert_called_once()
        event = monitor._signal_publisher.publish_user_fill.call_args[0][0]
        assert event.wallet == "0xabc"
        assert event.tid == 100
        assert event.side == "Buy"  # B -> Buy
        assert event.dir == "Open Long"

    @pytest.mark.asyncio
    async def test_skips_when_no_tid(self, monitor):
        """缺少 tid 跳过"""
        fill = {"oid": 1, "coin": "ETH"}
        await monitor._on_user_fill("0xabc", fill)
        monitor._signal_publisher.publish_user_fill.assert_not_called()

    @pytest.mark.asyncio
    async def test_side_a_maps_to_sell(self, monitor):
        """side A 映射为 Sell"""
        fill = {
            "tid": 1,
            "oid": 1,
            "coin": "BTC",
            "px": "50000",
            "sz": "0.1",
            "side": "A",
            "time": 0,
            "dir": "Close Long",
            "closedPnl": "100",
            "hash": "0x",
            "fee": "0.01",
        }
        await monitor._on_user_fill("0xabc", fill)
        event = monitor._signal_publisher.publish_user_fill.call_args[0][0]
        assert event.side == "Sell"


class TestReconnect:
    """重连逻辑测试"""

    @pytest.fixture
    def monitor(self):
        with patch("backend.follower.monitor.user_orders.get_settings"):
            from backend.follower.monitor.user_orders import UserOrderMonitor

            m = UserOrderMonitor()
        return m

    def test_get_reconnect_delay_starts_small(self, monitor):
        """第一次重连延迟约 1 秒"""
        monitor._reconnect_index = 0
        delay = monitor._get_reconnect_delay()
        assert 0.5 < delay < 2.0  # 1 * uniform(0.8, 1.2)
        assert monitor._reconnect_index == 1

    def test_get_reconnect_delay_increases(self, monitor):
        """延迟递增"""
        monitor._reconnect_index = 3
        delay = monitor._get_reconnect_delay()
        # RECONNECT_DELAYS[3] = 10
        assert 7 < delay < 15

    def test_get_reconnect_delay_caps_at_max(self, monitor):
        """延迟不超过最大值"""
        monitor._reconnect_index = 100
        delay = monitor._get_reconnect_delay()
        # RECONNECT_DELAYS[-1] = 60
        assert 40 < delay < 80
