"""Redis 模块测试"""

import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestLockOperations:
    """分布式锁操作测试"""

    def _create_mock_client(self):
        """创建模拟 Redis 客户端"""
        mock_client = AsyncMock()
        mock_client.set = AsyncMock(return_value=True)
        mock_client.get = AsyncMock(return_value=None)
        mock_client.eval = AsyncMock(return_value=1)
        return mock_client

    @pytest.mark.asyncio
    async def test_try_acquire_lock_success(self):
        """测试获取锁成功"""
        from backend.follower.core.redis import try_acquire_lock

        mock_client = self._create_mock_client()
        mock_client.set.return_value = True

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await try_acquire_lock(kol_id=1, instance_id="test-instance")

        assert result is True
        mock_client.set.assert_called_once_with("kol:lock:1", "test-instance", nx=True, ex=30)

    @pytest.mark.asyncio
    async def test_try_acquire_lock_already_held(self):
        """测试获取锁失败（已被持有）"""
        from backend.follower.core.redis import try_acquire_lock

        mock_client = self._create_mock_client()
        mock_client.set.return_value = False

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await try_acquire_lock(kol_id=1, instance_id="test-instance")

        assert result is False

    @pytest.mark.asyncio
    async def test_release_lock_success(self):
        """测试释放锁成功"""
        from backend.follower.core.redis import release_lock

        mock_client = self._create_mock_client()
        mock_client.eval.return_value = 1  # Lua 脚本返回 1 表示成功

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await release_lock(kol_id=1, instance_id="test-instance")

        assert result is True

    @pytest.mark.asyncio
    async def test_release_lock_not_owner(self):
        """测试释放锁失败（非持有者）"""
        from backend.follower.core.redis import release_lock

        mock_client = self._create_mock_client()
        mock_client.eval.return_value = 0  # Lua 脚本返回 0 表示失败

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await release_lock(kol_id=1, instance_id="test-instance")

        assert result is False

    @pytest.mark.asyncio
    async def test_renew_lock_success(self):
        """测试续期锁成功"""
        from backend.follower.core.redis import renew_lock

        mock_client = self._create_mock_client()
        mock_client.eval.return_value = 1

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await renew_lock(kol_id=1, instance_id="test-instance")

        assert result is True

    @pytest.mark.asyncio
    async def test_renew_lock_not_owner(self):
        """测试续期锁失败（非持有者）"""
        from backend.follower.core.redis import renew_lock

        mock_client = self._create_mock_client()
        mock_client.eval.return_value = 0

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await renew_lock(kol_id=1, instance_id="test-instance")

        assert result is False

    @pytest.mark.asyncio
    async def test_get_lock_holder_has_holder(self):
        """测试获取锁持有者（有持有者）"""
        from backend.follower.core.redis import get_lock_holder

        mock_client = self._create_mock_client()
        mock_client.get.return_value = "test-instance"

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await get_lock_holder(kol_id=1)

        assert result == "test-instance"

    @pytest.mark.asyncio
    async def test_get_lock_holder_no_holder(self):
        """测试获取锁持有者（无持有者）"""
        from backend.follower.core.redis import get_lock_holder

        mock_client = self._create_mock_client()
        mock_client.get.return_value = None

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            result = await get_lock_holder(kol_id=1)

        assert result is None


class TestPublishSubscribe:
    """发布订阅测试"""

    @pytest.mark.asyncio
    async def test_publish_dict_message(self):
        """测试发布字典消息"""
        from backend.follower.core.redis import publish

        mock_client = AsyncMock()
        mock_client.publish = AsyncMock()

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            await publish("test-channel", {"key": "value"})

            mock_client.publish.assert_called_once()
            call_args = mock_client.publish.call_args
            assert call_args[0][0] == "test-channel"
            assert '"key": "value"' in call_args[0][1]

    @pytest.mark.asyncio
    async def test_publish_string_message(self):
        """测试发布字符串消息"""
        from backend.follower.core.redis import publish

        mock_client = AsyncMock()
        mock_client.publish = AsyncMock()

        with patch("backend.follower.core.redis.get_redis", return_value=mock_client):
            await publish("test-channel", "plain string")

            mock_client.publish.assert_called_once_with("test-channel", "plain string")


class TestInitClose:
    """初始化和关闭测试"""

    @pytest.mark.asyncio
    async def test_init_redis(self):
        """测试 Redis 初始化"""
        from backend.follower.core.redis import init_redis

        mock_client = MagicMock()
        mock_pubsub = MagicMock()

        with patch("redis.asyncio.from_url", return_value=mock_client):
            with patch("backend.follower.core.redis.get_settings") as mock_settings:
                mock_settings.return_value.REDIS_URL = "redis://localhost:6379/0"
                mock_client.pubsub.return_value = mock_pubsub

                await init_redis()

                assert mock_client is not None

    @pytest.mark.asyncio
    async def test_get_redis_not_initialized(self):
        """测试未初始化时抛出异常"""
        from backend.follower.core.redis import get_redis

        # 确保 _redis_client 为 None
        with patch("backend.follower.core.redis._redis_client", None):
            with pytest.raises(RuntimeError, match="Redis 未初始化"):
                await get_redis()


@pytest.mark.asyncio
async def test_backend_startup_path_shares_redis_client_with_internal_consumers():
    """从 backend 目录启动时，包内相对导入应共享同一个 Redis 模块状态"""
    backend_root = Path(__file__).resolve().parents[4]
    trading_root = backend_root.parent
    script = """
import asyncio
import sys
from unittest.mock import MagicMock, patch

import backend.follower.main as follower_main
from backend.follower.pubsub.subscriber import get_redis as subscriber_get_redis


async def main() -> None:
    mock_client = MagicMock()
    mock_pubsub = MagicMock()
    mock_client.pubsub.return_value = mock_pubsub

    with patch("backend.follower.core.redis.redis.from_url", return_value=mock_client):
        with patch("backend.follower.core.redis.get_settings") as mock_settings:
            mock_settings.return_value.REDIS_URL = "redis://localhost:6379/0"
            await follower_main.init_redis()

    import backend.follower.core.redis as backend_redis
    import follower.core.redis as follower_redis

    assert follower_redis is backend_redis
    assert await subscriber_get_redis() is mock_client


asyncio.run(main())
"""

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend_root,
        env={"PYTHONPATH": str(trading_root)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


class TestConstants:
    """常量测试"""

    def test_lock_prefix(self):
        """测试锁前缀"""
        from backend.follower.core.redis import LOCK_PREFIX

        assert LOCK_PREFIX == "kol:lock:"

    def test_lock_ttl(self):
        """测试锁 TTL"""
        from backend.follower.core.redis import LOCK_TTL

        assert LOCK_TTL == 30
