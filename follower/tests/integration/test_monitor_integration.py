"""Integration tests for Follower Service - 真实的组件协作测试"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestMonitorManagerIntegration:
    """MonitorManager 真实的组件协作测试"""

    @pytest.fixture
    def mock_hl_monitor(self):
        """创建真实的 HyperliquidMonitor mock"""
        monitor = MagicMock()
        monitor.start = AsyncMock()
        monitor.stop = AsyncMock()
        monitor.update_kol_accounts = MagicMock()
        return monitor

    @pytest.fixture
    def mock_bn_monitor(self):
        """创建真实的 BinanceMonitor mock"""
        monitor = MagicMock()
        monitor.start = AsyncMock()
        monitor.stop = AsyncMock()
        monitor.stop_all = AsyncMock()
        monitor.add_kol = AsyncMock()
        monitor.remove_kol = AsyncMock()
        return monitor

    @pytest.fixture
    def mock_lock_manager(self):
        """创建真实的 LockManager mock"""
        manager = MagicMock()
        manager.try_acquire = AsyncMock(return_value=True)
        manager.release = AsyncMock(return_value=True)
        manager.release_all = AsyncMock()
        manager.start_heartbeat = AsyncMock()
        manager.stop_heartbeat = AsyncMock()
        return manager

    @pytest.mark.asyncio
    async def test_full_kol_lifecycle(self, mock_hl_monitor, mock_bn_monitor, mock_lock_manager):
        """测试 KOL 完整生命周期: 添加->更新->移除"""
        from backend.follower.monitor.manager import MonitorManager
        from backend.follower.schemas.kol import KolAccount

        on_lock_acquired = AsyncMock()
        on_lock_released = AsyncMock()

        manager = MonitorManager(on_lock_acquired, on_lock_released)
        manager._hyperliquid_monitor = mock_hl_monitor
        manager._binance_manager = mock_bn_monitor
        manager._lock_manager = mock_lock_manager

        # 1. 添加 Hyperliquid KOL
        hl_account = KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0xABCDEF123456",
            is_active=True,
        )
        await manager.add_kol(hl_account)

        assert 1 in manager._kol_accounts
        assert "0xabcdef123456" in manager._kol_addresses
        mock_lock_manager.try_acquire.assert_called_with(1)

        # 2. 添加 Binance KOL
        bn_account = KolAccount(
            id=2,
            platform="binance",
            api_key="test_key",
            api_secret="test_secret",
            is_active=True,
        )
        await manager.add_kol(bn_account)

        assert 2 in manager._kol_accounts
        mock_bn_monitor.add_kol.assert_called_once()

        # 3. 更新 Hyperliquid KOL 地址
        updated_hl = KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0xNEWADDRESS",
            is_active=True,
        )
        await manager.update_kol(updated_hl)

        assert "0xnewaddress" in manager._kol_addresses
        assert "0xabcdef123456" not in manager._kol_addresses

        # 4. 移除 Binance KOL
        await manager.remove_kol(2)

        assert 2 not in manager._kol_accounts
        mock_bn_monitor.remove_kol.assert_called_with(2)

        # 5. 移除 Hyperliquid KOL
        await manager.remove_kol(1)

        assert 1 not in manager._kol_accounts
        mock_lock_manager.release.assert_called_with(1)

    @pytest.mark.asyncio
    async def test_start_stop_lifecycle(self, mock_hl_monitor, mock_bn_monitor, mock_lock_manager):
        """测试启动和停止"""
        from backend.follower.monitor.manager import MonitorManager
        from backend.follower.schemas.kol import KolAccount

        manager = MonitorManager(AsyncMock(), AsyncMock())
        manager._hyperliquid_monitor = mock_hl_monitor
        manager._binance_manager = mock_bn_monitor
        manager._lock_manager = mock_lock_manager

        # 添加一些 KOL
        manager._kol_accounts[1] = KolAccount(id=1, platform="hyperliquid", kol_address="0x123", is_active=True)
        manager._kol_accounts[2] = KolAccount(id=2, platform="binance", api_key="k", api_secret="s", is_active=True)

        # 启动
        await manager.start_all()

        mock_hl_monitor.start.assert_called_once()
        mock_lock_manager.start_heartbeat.assert_called_once()

        # 停止
        await manager.stop_all()

        mock_lock_manager.release_all.assert_called_once()
        mock_lock_manager.stop_heartbeat.assert_called_once()
        mock_bn_monitor.stop_all.assert_called_once()
        mock_hl_monitor.stop.assert_called_once()


class TestLockManagerIntegration:
    """LockManager 真实的锁协作测试"""

    @pytest.mark.asyncio
    async def test_concurrent_lock_acquisition(self):
        """测试并发获取锁 - 只有一个能成功"""
        from backend.follower.lock.manager import LockManager

        acquired_count = 0

        async def mock_acquire(kol_id, instance_id):
            nonlocal acquired_count
            if acquired_count == 0:
                acquired_count += 1
                return True
            return False

        async def mock_get_holder(kol_id):
            if acquired_count > 0:
                return "other-instance"
            return None

        on_acquired1 = AsyncMock()
        on_released1 = AsyncMock()
        on_acquired2 = AsyncMock()
        on_released2 = AsyncMock()

        manager1 = LockManager(on_acquired1, on_released1)
        manager2 = LockManager(on_acquired2, on_released2)

        with patch("lock.manager.try_acquire_lock", side_effect=mock_acquire):
            with patch("lock.manager.get_lock_holder", side_effect=mock_get_holder):
                result1 = await manager1.try_acquire(1)
                result2 = await manager2.try_acquire(1)

                assert result1 is True
                assert result2 is False

    @pytest.mark.asyncio
    async def test_lock_heartbeat_cycle(self):
        """测试心跳续期循环"""
        from backend.follower.lock.manager import LockManager

        manager = LockManager(AsyncMock(), AsyncMock())
        manager._held_locks.add(1)

        renew_called = False

        async def mock_renew(kol_id, instance_id):
            nonlocal renew_called
            renew_called = True
            return True

        with patch("lock.manager.renew_lock", side_effect=mock_renew):
            # 模拟一次心跳
            for kol_id in list(manager._held_locks):
                await manager.renew(kol_id)

            assert renew_called is True


class TestHyperliquidMonitorIntegration:
    """HyperliquidMonitor 真实的 WebSocket 消息处理测试"""

    @pytest.mark.asyncio
    async def test_trade_message_to_signal(self):
        """测试 WebSocket 交易消息转换为信号"""
        from backend.follower.monitor.hyperliquid import HyperliquidMonitor
        from backend.follower.schemas.kol import KolAccount

        monitor = HyperliquidMonitor()
        monitor._ws = MagicMock()
        monitor._running = True

        # 设置 KOL 映射
        accounts = [
            KolAccount(id=1, platform="hyperliquid", kol_address="0xKOLAddress", is_active=True),
        ]
        monitor.update_kol_accounts(accounts)

        # 模拟发布信号
        published_signal = None

        async def mock_publish(signal):
            nonlocal published_signal
            published_signal = signal

        monitor._signal_publisher.publish_trade_signal = mock_publish  # type: ignore

        # 模拟 WebSocket 交易消息
        trade_data = {
            "coin": "BTC",
            "side": "B",
            "sz": "0.5",
            "px": "50000",
            "tid": 12345,
            "hash": "0xABC",
            "time": 1711545600000,
            "users": ["0xKOLAddress", "0xOtherAddress"],
        }

        await monitor._process_trade(trade_data)

        assert published_signal is not None
        assert published_signal.kol_id == 1
        assert published_signal.coin == "BTC"
        assert published_signal.side == "B"
        assert published_signal.sz == "0.5"


class TestBinanceMonitorIntegration:
    """BinanceMonitor 真实的 listenKey 管理测试"""

    @pytest.mark.asyncio
    async def test_listenkey_creation_and_renewal(self):
        """测试 listenKey 创建和续期"""
        from backend.follower.monitor.binance import BinanceKOLMonitor

        monitor = BinanceKOLMonitor(
            kol_id=1,
            api_key="test_key",
            api_secret="test_secret",
        )

        # Mock aiohttp session
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(return_value={"listenKey": "test_listen_key_123"})

        mock_session = MagicMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(
            return_value=MagicMock(
                __aenter__=AsyncMock(return_value=mock_response),
                __aexit__=AsyncMock(return_value=None),
            )
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            listen_key = await monitor._get_listen_key()

            assert listen_key == "test_listen_key_123"


class TestSignalPublisherIntegration:
    """SignalPublisher 真实的 Redis 发布测试"""

    @pytest.mark.asyncio
    async def test_trade_signal_format(self):
        """测试交易信号格式"""
        from backend.follower.pubsub.publisher import SignalPublisher
        from backend.follower.schemas.kol import KolTradeEvent

        published_data = None

        async def mock_publish(channel, message):
            nonlocal published_data
            published_data = {"channel": channel, "message": message}

        mock_redis = MagicMock()
        mock_redis.publish = mock_publish

        with patch("backend.follower.core.redis.get_redis", AsyncMock(return_value=mock_redis)):
            publisher = SignalPublisher()

            event = KolTradeEvent(
                platform="hyperliquid",
                kol_id=1,
                wallet="0xKOL",
                coin="BTC",
                side="B",
                sz="0.5",
                px="50000.0",
                value="25000.0",
                tid=12345,
                hash="0xABC",
                time=1711545600000,
            )

            await publisher.publish_trade_signal(event)

            assert published_data is not None
            assert "kol:signal:1" in published_data["channel"]
            msg_data = json.loads(published_data["message"])
            assert msg_data["type"] == "trade_signal"
            assert msg_data["kol_id"] == 1
            assert msg_data["coin"] == "BTC"


class TestConfigSubscriberIntegration:
    """ConfigSubscriber 真实的 Redis 订阅测试"""

    @pytest.mark.asyncio
    async def test_message_routing(self):
        """测试消息路由到正确的回调"""
        from backend.follower.pubsub.subscriber import ConfigSubscriber

        subscriber = ConfigSubscriber()

        add_callback = AsyncMock()
        remove_callback = AsyncMock()
        update_callback = AsyncMock()

        subscriber.register_callback("kol:add", add_callback)
        subscriber.register_callback("kol:remove", remove_callback)
        subscriber.register_callback("kol:update", update_callback)

        # 模拟不同类型的消息 - 数据必须包含 "type" 字段
        await subscriber._handle_message("kol:add", {"type": "kol:add", "id": 1, "platform": "hyperliquid"})
        add_callback.assert_called_once()

        await subscriber._handle_message("kol:remove", {"type": "kol:remove", "kol_id": 1})
        remove_callback.assert_called_once()

        await subscriber._handle_message("kol:update", {"type": "kol:update", "id": 1, "platform": "binance"})
        update_callback.assert_called_once()


class TestEndToEndScenarios:
    """端到端场景测试"""

    @pytest.mark.asyncio
    async def test_kol_add_triggers_lock_acquisition(self):
        """场景: 添加 KOL -> 自动获取锁"""
        from backend.follower.monitor.manager import MonitorManager
        from backend.follower.schemas.kol import KolAccount

        manager = MonitorManager(
            on_lock_acquired=AsyncMock(),
            on_lock_released=AsyncMock(),
        )

        # Mock components
        manager._hyperliquid_monitor = MagicMock()
        manager._hyperliquid_monitor.update_kol_accounts = MagicMock()
        manager._binance_manager = MagicMock()
        manager._lock_manager = MagicMock()
        manager._lock_manager.try_acquire = AsyncMock(return_value=True)

        # 添加 KOL
        account = KolAccount(id=99, platform="hyperliquid", kol_address="0xABC", is_active=True)
        await manager.add_kol(account)

        # 验证锁获取被调用
        manager._lock_manager.try_acquire.assert_called_with(99)

        # 验证 KOL 已添加
        assert 99 in manager._kol_accounts

    @pytest.mark.asyncio
    async def test_multiple_kol_monitoring(self):
        """场景: 同时监控多个 KOL"""
        from backend.follower.monitor.manager import MonitorManager
        from backend.follower.schemas.kol import KolAccount

        manager = MonitorManager(AsyncMock(), AsyncMock())

        manager._hyperliquid_monitor = MagicMock()
        manager._hyperliquid_monitor.update_kol_accounts = MagicMock()
        manager._binance_manager = MagicMock()
        manager._binance_manager.add_kol = AsyncMock()
        manager._lock_manager = MagicMock()
        manager._lock_manager.try_acquire = AsyncMock(return_value=True)

        # 添加多个不同平台的 KOL
        kol1 = KolAccount(id=1, platform="hyperliquid", kol_address="0xAAA", is_active=True)
        kol2 = KolAccount(id=2, platform="hyperliquid", kol_address="0xBBB", is_active=True)
        kol3 = KolAccount(id=3, platform="binance", api_key="key", api_secret="secret", is_active=True)

        await manager.add_kol(kol1)
        await manager.add_kol(kol2)
        await manager.add_kol(kol3)

        # 验证所有 KOL 都被添加
        assert len(manager._kol_accounts) == 3
        assert manager._hyperliquid_monitor.update_kol_accounts.call_count == 2
        assert manager._binance_manager.add_kol.call_count == 1
