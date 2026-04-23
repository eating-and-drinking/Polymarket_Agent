"""Integration tests for Follower Service"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestFollowerServiceStartup:
    """Follower Service 启动集成测试"""

    @pytest.fixture
    def mock_redis(self):
        """Mock Redis"""
        redis = MagicMock()
        redis.set = AsyncMock(return_value=True)
        redis.get = AsyncMock(return_value=None)
        redis.delete = AsyncMock(return_value=1)
        redis.eval = AsyncMock(return_value=1)
        redis.publish = AsyncMock(return_value=1)
        redis.expire = AsyncMock(return_value=True)
        redis.pubsub = MagicMock()
        redis.pubsub.return_value = MagicMock(
            subscribe=AsyncMock(),
            psubscribe=AsyncMock(),
            get_message=AsyncMock(return_value=None),
            unsubscribe=AsyncMock(),
            close=AsyncMock(),
        )
        return redis

    @pytest.fixture
    def mock_aiohttp(self):
        """Mock aiohttp for FastAPI calls"""
        with patch("aiohttp.ClientSession") as mock:
            session = MagicMock()
            resp = MagicMock()
            resp.status = 200
            resp.json = AsyncMock(
                return_value={
                    "accounts": [
                        {
                            "id": 1,
                            "platform": "hyperliquid",
                            "kol_address": "0x1234567890abcdef",
                            "is_active": True,
                        },
                        {
                            "id": 2,
                            "platform": "binance",
                            "api_key": "test_key",
                            "api_secret": "test_secret",
                            "is_active": True,
                        },
                    ]
                }
            )
            session.__aenter__ = AsyncMock(return_value=session)
            session.__aexit__ = AsyncMock(return_value=None)
            session.get = MagicMock(
                return_value=MagicMock(
                    __aenter__=AsyncMock(return_value=resp),
                    __aexit__=AsyncMock(return_value=None),
                )
            )
            mock.return_value = session
            yield mock

    @pytest.mark.asyncio
    async def test_monitor_manager_initialization(self, mock_redis, mock_aiohttp):
        """测试 MonitorManager 初始化"""
        from backend.follower.monitor.manager import MonitorManager

        on_lock_acquired = AsyncMock()
        on_lock_released = AsyncMock()

        manager = MonitorManager(on_lock_acquired, on_lock_released)

        # Mock the sub-monitors
        manager._hyperliquid_monitor = MagicMock()
        manager._hyperliquid_monitor.update_kol_accounts = MagicMock()
        manager._binance_manager = MagicMock()
        manager._binance_manager.add_kol = AsyncMock()

        from backend.follower.schemas.kol import KolAccount

        accounts = [
            KolAccount(id=1, platform="hyperliquid", kol_address="0x123", is_active=True),
            KolAccount(id=2, platform="binance", api_key="key", api_secret="secret", is_active=True),
        ]

        await manager.initialize(MagicMock(), accounts)

        assert len(manager._kol_accounts) == 2
        assert 1 in manager._kol_accounts
        assert 2 in manager._kol_accounts

    @pytest.mark.asyncio
    async def test_lock_and_monitor_coordination(self, mock_redis):
        """测试 Lock 和 Monitor 协调"""
        from backend.follower.lock.manager import LockManager
        from backend.follower.monitor.manager import MonitorManager

        on_lock_acquired = AsyncMock()
        on_lock_released = AsyncMock()

        # Create manager with callbacks
        manager = MonitorManager(on_lock_acquired, on_lock_released)

        # Mock sub-components
        manager._hyperliquid_monitor = MagicMock()
        manager._hyperliquid_monitor.update_kol_accounts = MagicMock()
        manager._binance_manager = MagicMock()
        manager._binance_manager.add_kol = AsyncMock()
        manager._lock_manager = MagicMock()
        manager._lock_manager.try_acquire = AsyncMock(return_value=True)
        manager._lock_manager.release = AsyncMock(return_value=True)

        from backend.follower.schemas.kol import KolAccount

        hl_account = KolAccount(id=1, platform="hyperliquid", kol_address="0xabc", is_active=True)

        # Add KOL - should try to acquire lock
        await manager.add_kol(hl_account)

        assert hl_account.id in manager._kol_accounts
        manager._lock_manager.try_acquire.assert_called_once_with(hl_account.id)

        # Remove KOL - should release lock
        await manager.remove_kol(hl_account.id)

        assert hl_account.id not in manager._kol_accounts
        manager._lock_manager.release.assert_called_once_with(hl_account.id)

    @pytest.mark.asyncio
    async def test_binance_monitor_independent_connection(self):
        """测试 Binance Monitor 每个 KOL 独立连接"""
        from backend.follower.monitor.binance import BinanceKOLMonitor, BinanceMonitor
        from backend.follower.schemas.kol import KolAccount

        manager = BinanceMonitor()

        bn_account = KolAccount(
            id=1,
            platform="binance",
            api_key="test_key",
            api_secret="test_secret",
            is_active=True,
        )

        # Mock the KOL monitor start
        with patch("monitor.binance.BinanceKOLMonitor") as mock_monitor_class:
            mock_monitor = MagicMock()
            mock_monitor.start = AsyncMock()
            mock_monitor_class.return_value = mock_monitor

            await manager.add_kol(bn_account)

            mock_monitor_class.assert_called_once()
            mock_monitor.start.assert_called_once()
            assert bn_account.id in manager._kol_monitors


class TestRedisLockIntegration:
    """Redis 分布式锁集成测试"""

    @pytest.mark.asyncio
    async def test_lock_acquire_and_release(self):
        """测试锁获取和释放"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()

        manager = LockManager(on_acquired, on_released)

        with patch("lock.manager.try_acquire_lock", new_callable=AsyncMock) as mock_acquire:
            with patch("lock.manager.release_lock", new_callable=AsyncMock) as mock_release:
                mock_acquire.return_value = True
                mock_release.return_value = True

                # Acquire lock
                result = await manager.try_acquire(kol_id=1)
                assert result is True
                assert 1 in manager.held_locks

                # Release lock
                result = await manager.release(kol_id=1)
                assert result is True
                assert 1 not in manager.held_locks

    @pytest.mark.asyncio
    async def test_lock_renewal(self):
        """测试锁续期"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()

        manager = LockManager(on_acquired, on_released)
        manager._held_locks.add(1)

        with patch("lock.manager.renew_lock", new_callable=AsyncMock) as mock_renew:
            mock_renew.return_value = True

            result = await manager.renew(kol_id=1)
            assert result is True
            assert 1 in manager.held_locks

    @pytest.mark.asyncio
    async def test_lock_lost_callback(self):
        """测试锁丢失回调"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()

        manager = LockManager(on_acquired, on_released)
        manager._held_locks.add(1)

        with patch("lock.manager.renew_lock", new_callable=AsyncMock) as mock_renew:
            mock_renew.return_value = False  # Lock lost

            await manager.renew(kol_id=1)

            assert 1 not in manager.held_locks
            on_released.assert_called_once_with(1)


class TestPubSubIntegration:
    """Pub/Sub 集成测试"""

    @pytest.mark.asyncio
    async def test_signal_publish_and_subscribe(self):
        """测试信号发布和订阅"""
        from backend.follower.core.redis import get_redis
        from backend.follower.pubsub.publisher import SignalPublisher
        from backend.follower.schemas.kol import KolTradeEvent

        publisher = SignalPublisher()

        mock_redis = MagicMock()
        mock_redis.publish = AsyncMock(return_value=1)

        with patch("backend.follower.core.redis.get_redis", new_callable=AsyncMock) as mock_get_redis:
            mock_get_redis.return_value = mock_redis

            event = KolTradeEvent(
                platform="hyperliquid",
                kol_id=1,
                wallet="0x123",
                coin="BTC",
                side="B",
                sz="0.5",
                px="50000.0",
                value="25000.0",
                tid=12345,
                hash="0xabc",
                time=1711545600000,
            )

            await publisher.publish_trade_signal(event)

            mock_redis.publish.assert_called_once()
            call_args = mock_redis.publish.call_args
            assert "kol:signal:1" in call_args[0]


class TestWebSocketMonitors:
    """WebSocket 监控器集成测试"""

    @pytest.mark.asyncio
    async def test_hyperliquid_monitor_kol_mapping(self):
        """测试 Hyperliquid Monitor KOL 地址映射"""
        from backend.follower.monitor.hyperliquid import HyperliquidMonitor
        from backend.follower.schemas.kol import KolAccount

        monitor = HyperliquidMonitor()

        accounts = [
            KolAccount(id=1, platform="hyperliquid", kol_address="0xAAA", is_active=True),
            KolAccount(id=2, platform="hyperliquid", kol_address="0xBBB", is_active=True),
        ]

        monitor.update_kol_accounts(accounts)

        assert monitor.get_kol_id_by_address("0xaaa") == 1
        assert monitor.get_kol_id_by_address("0xbbb") == 2
        assert monitor.get_kol_id_by_address("0xccc") is None

    @pytest.mark.asyncio
    async def test_binance_monitor_add_remove(self):
        """测试 Binance Monitor 添加和移除 KOL"""
        from backend.follower.monitor.binance import BinanceMonitor
        from backend.follower.schemas.kol import KolAccount

        manager = BinanceMonitor()

        account = KolAccount(
            id=1,
            platform="binance",
            api_key="key",
            api_secret="secret",
            is_active=True,
        )

        with patch("monitor.binance.BinanceKOLMonitor") as mock_class:
            mock_instance = MagicMock()
            mock_instance.start = AsyncMock()
            mock_instance.stop = AsyncMock()
            mock_class.return_value = mock_instance

            # Add KOL
            await manager.add_kol(account)
            assert 1 in manager._kol_monitors

            # Remove KOL
            await manager.remove_kol(1)
            assert 1 not in manager._kol_monitors
            mock_instance.stop.assert_called_once()
