"""Lock Manager 模块测试"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest


class TestLockManager:
    """LockManager 测试"""

    @pytest.fixture
    def mock_callbacks(self):
        """创建模拟回调"""
        on_acquired = AsyncMock()
        on_released = AsyncMock()
        return on_acquired, on_released

    @pytest.fixture
    def manager(self, mock_callbacks):
        """创建 LockManager 实例"""
        from backend.follower.lock.manager import LockManager

        on_acquired, on_released = mock_callbacks
        return LockManager(on_acquired, on_released)

    @pytest.mark.asyncio
    async def test_try_acquire_success(self, manager):
        """测试获取锁成功"""
        with patch("lock.manager.try_acquire_lock", new_callable=AsyncMock) as mock_acquire:
            mock_acquire.return_value = True

            result = await manager.try_acquire(kol_id=1)

            assert result is True
            assert 1 in manager.held_locks
            mock_acquire.assert_called_once()

    @pytest.mark.asyncio
    async def test_try_acquire_already_held(self, manager):
        """测试获取锁已被持有"""
        with patch("lock.manager.try_acquire_lock", new_callable=AsyncMock) as mock_acquire:
            mock_acquire.return_value = False
            with patch("lock.manager.get_lock_holder", new_callable=AsyncMock) as mock_holder:
                mock_holder.return_value = "other-instance"

                result = await manager.try_acquire(kol_id=1)

                assert result is False
                assert 1 not in manager.held_locks

    @pytest.mark.asyncio
    async def test_try_acquire_already_owned(self, manager):
        """测试重复获取已持有的锁"""
        manager._held_locks.add(1)

        result = await manager.try_acquire(kol_id=1)

        assert result is True
        assert 1 in manager.held_locks

    @pytest.mark.asyncio
    async def test_release_success(self, manager, mock_callbacks):
        """测试释放锁成功"""
        from unittest.mock import AsyncMock

        on_acquired, on_released = mock_callbacks
        manager._held_locks.add(1)

        with patch("lock.manager.release_lock", new_callable=AsyncMock) as mock_release:
            mock_release.return_value = True

            result = await manager.release(kol_id=1)

            assert result is True
            assert 1 not in manager.held_locks
            on_released.assert_called_once_with(1)

    @pytest.mark.asyncio
    async def test_release_not_owned(self, manager):
        """测试释放未持有的锁"""
        result = await manager.release(kol_id=1)

        assert result is False
        assert 1 not in manager.held_locks

    @pytest.mark.asyncio
    async def test_release_all(self, manager, mock_callbacks):
        """测试释放所有锁"""
        from unittest.mock import AsyncMock

        on_acquired, on_released = mock_callbacks

        manager._held_locks.add(1)
        manager._held_locks.add(2)

        with patch("lock.manager.release_lock", new_callable=AsyncMock) as mock_release:
            mock_release.return_value = True

            await manager.release_all()

            assert len(manager.held_locks) == 0
            assert mock_release.call_count == 2

    @pytest.mark.asyncio
    async def test_renew_success(self, manager):
        """测试续期锁成功"""
        manager._held_locks.add(1)

        with patch("lock.manager.renew_lock", new_callable=AsyncMock) as mock_renew:
            mock_renew.return_value = True

            result = await manager.renew(kol_id=1)

            assert result is True
            assert 1 in manager.held_locks

    @pytest.mark.asyncio
    async def test_renew_lock_lost(self, manager, mock_callbacks):
        """测试续期时锁已丢失"""
        from unittest.mock import AsyncMock

        on_acquired, on_released = mock_callbacks

        manager._held_locks.add(1)

        with patch("lock.manager.renew_lock", new_callable=AsyncMock) as mock_renew:
            mock_renew.return_value = False

            result = await manager.renew(kol_id=1)

            assert result is False
            assert 1 not in manager.held_locks
            on_released.assert_called_once_with(1)

    @pytest.mark.asyncio
    async def test_renew_not_owned(self, manager):
        """测试续期未持有的锁"""
        result = await manager.renew(kol_id=1)

        assert result is False

    @pytest.mark.asyncio
    async def test_is_lock_held_by_me(self, manager):
        """测试检查锁是否由我持有"""
        manager._held_locks.add(1)

        assert await manager.is_lock_held_by_me(1) is True
        assert await manager.is_lock_held_by_me(2) is False

    def test_instance_id(self, manager):
        """测试实例ID"""
        assert manager.instance_id is not None
        assert "follower-" in manager.instance_id


class TestHeartbeat:
    """心跳测试"""

    @pytest.mark.asyncio
    async def test_start_heartbeat(self):
        """测试启动心跳"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()
        manager = LockManager(on_acquired, on_released)

        await manager.start_heartbeat(interval=1)

        assert manager._heartbeat_task is not None
        assert manager._running is True

        await manager.stop_heartbeat()

    @pytest.mark.asyncio
    async def test_stop_heartbeat(self):
        """测试停止心跳"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()
        manager = LockManager(on_acquired, on_released)

        manager._running = True
        manager._heartbeat_task = asyncio.create_task(asyncio.sleep(10))

        await manager.stop_heartbeat()

        assert manager._running is False
        assert manager._heartbeat_task is None


class TestReleaseListener:
    """锁释放监听测试"""

    @pytest.mark.asyncio
    async def test_start_release_listener(self):
        """测试启动锁释放监听"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()
        manager = LockManager(on_acquired, on_released)

        await manager.start_release_listener([1, 2, 3])

        assert manager._release_listener_task is not None
        assert manager._running is True

        await manager.stop_release_listener()

    @pytest.mark.asyncio
    async def test_stop_release_listener(self):
        """测试停止锁释放监听"""
        from backend.follower.lock.manager import LockManager

        on_acquired = AsyncMock()
        on_released = AsyncMock()
        manager = LockManager(on_acquired, on_released)

        manager._running = True
        manager._release_listener_task = asyncio.create_task(asyncio.sleep(10))

        await manager.stop_release_listener()

        assert manager._running is False
        assert manager._release_listener_task is None
