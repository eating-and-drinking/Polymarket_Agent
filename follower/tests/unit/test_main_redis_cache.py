"""FollowerService Redis 缓存加载、API 对账、钱包加载的单元测试"""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from backend.follower.main import FollowerService


def _make_service_with_mock_manager():
    """创建 FollowerService 实例，配备模拟的 MonitorManager"""
    service = FollowerService.__new__(FollowerService)
    service._running = False
    service._lock_manager = None
    service._config_subscriber = None
    service._stop_event = MagicMock()

    manager = MagicMock()
    manager._kol_accounts = {}
    manager._kol_addresses = {}
    manager._cached_user_wallets = []
    manager.add_kol = AsyncMock()
    manager.remove_kol = AsyncMock()
    manager.add_user_wallet = AsyncMock()
    manager.remove_user_wallet = AsyncMock()
    manager.load_user_wallets = AsyncMock()

    service._monitor_manager = manager
    return service


class TestFollowerServiceStartup:
    """FollowerService.start 启动顺序测试"""

    @pytest.mark.asyncio
    async def test_start_applies_websocket_patch_before_init_redis(self):
        service = FollowerService()
        order = []

        async def fake_init_redis():
            order.append("init_redis")
            raise RuntimeError("stop after startup hook")

        with patch(
            "backend.follower.main.apply_websocket_connection_lost_patch",
            side_effect=lambda: order.append("patch"),
        ):
            with patch("backend.follower.main.init_redis", new=AsyncMock(side_effect=fake_init_redis)):
                with pytest.raises(RuntimeError, match="stop after startup hook"):
                    await service.start()

        assert order == ["patch", "init_redis"]


class TestLoadFromRedisCache:
    """_load_from_redis_cache 测试"""

    @pytest.fixture
    def service(self):
        return _make_service_with_mock_manager()

    @pytest.fixture
    def mock_redis(self):
        r = AsyncMock()
        r.hgetall = AsyncMock()
        r.smembers = AsyncMock()
        return r

    @pytest.mark.asyncio
    async def test_returns_true_when_cache_has_data(self, service, mock_redis):
        """Redis 有缓存数据时返回 True，正确填充 KOL 和钱包"""
        kol_data = {
            "id": 1,
            "platform": "hyperliquid",
            "kol_address": "0xabc",
            "is_active": True,
            "is_testnet": False,
        }
        mock_redis.hgetall.return_value = {"1": json.dumps(kol_data)}
        mock_redis.smembers.return_value = {"0xdef"}

        with patch("backend.follower.main.get_redis", return_value=mock_redis):
            result = await service._load_from_redis_cache()

        assert result is True
        assert 1 in service._monitor_manager._kol_accounts
        assert service._monitor_manager._kol_accounts[1].kol_address == "0xabc"
        service._monitor_manager.load_user_wallets.assert_called_once_with(["0xdef"])

    @pytest.mark.asyncio
    async def test_returns_false_when_cache_empty(self, service, mock_redis):
        """Redis 缓存为空时返回 False"""
        mock_redis.hgetall.return_value = {}
        mock_redis.smembers.return_value = set()

        with patch("backend.follower.main.get_redis", return_value=mock_redis):
            result = await service._load_from_redis_cache()

        assert result is False

    @pytest.mark.asyncio
    async def test_returns_false_on_exception(self, service):
        """Redis 异常时返回 False (优雅降级)"""
        with patch("backend.follower.main.get_redis", side_effect=RuntimeError("Redis 未初始化")):
            result = await service._load_from_redis_cache()

        assert result is False

    @pytest.mark.asyncio
    async def test_populates_kol_addresses_for_hyperliquid(self, service, mock_redis):
        """Hyperliquid 平台的 KOL 应填充 _kol_addresses 映射 (小写地址 -> kol_id)"""
        kol_data = {
            "id": 5,
            "platform": "hyperliquid",
            "kol_address": "0xABCDEF",
            "is_active": True,
            "is_testnet": False,
        }
        mock_redis.hgetall.return_value = {"5": json.dumps(kol_data)}
        mock_redis.smembers.return_value = set()

        with patch("backend.follower.main.get_redis", return_value=mock_redis):
            result = await service._load_from_redis_cache()

        assert result is True
        assert "0xabcdef" in service._monitor_manager._kol_addresses
        assert service._monitor_manager._kol_addresses["0xabcdef"] == 5


class TestReconcileWithApi:
    """_reconcile_with_api 测试"""

    @pytest.fixture
    def service(self):
        return _make_service_with_mock_manager()

    @pytest.fixture
    def mock_settings(self):
        return MagicMock(FASTAPI_BASE_URL="http://testserver", FOLLOWER_API_KEY="test-key")

    def _mock_aiohttp_response(self, status, json_data):
        """创建模拟 aiohttp 响应的上下文管理器"""
        resp = AsyncMock()
        resp.status = status
        resp.json = AsyncMock(return_value=json_data)

        # session.get() 返回的异步上下文管理器
        cm = AsyncMock()
        cm.__aenter__ = AsyncMock(return_value=resp)
        cm.__aexit__ = AsyncMock(return_value=False)
        return cm

    def _mock_session(self, responses):
        """创建模拟 aiohttp.ClientSession，按顺序返回响应

        Args:
            responses: list of (status, json_data) tuples
        """
        session = AsyncMock()
        side_effects = [self._mock_aiohttp_response(s, d) for s, d in responses]
        session.get = MagicMock(side_effect=side_effects)

        session_cm = AsyncMock()
        session_cm.__aenter__ = AsyncMock(return_value=session)
        session_cm.__aexit__ = AsyncMock(return_value=False)
        return session_cm

    @pytest.mark.asyncio
    async def test_adds_missing_kol(self, service, mock_settings):
        """API 有 KOL 但缓存中没有时应调用 add_kol"""
        from backend.follower.schemas.kol import KolAccount

        # 缓存中已有 KOL id=1
        existing_kol = KolAccount(id=1, platform="hyperliquid", kol_address="0x111", is_active=True)
        service._monitor_manager._kol_accounts[1] = existing_kol

        # API 返回 KOL id=1 和 id=2
        api_kols = [
            {"id": 1, "platform": "hyperliquid", "kol_address": "0x111", "is_active": True},
            {"id": 2, "platform": "hyperliquid", "kol_address": "0x222", "is_active": True},
        ]
        api_wallets_data = {"wallets": []}

        session_cm = self._mock_session(
            [
                (200, api_kols),
                (200, api_wallets_data),
            ]
        )

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with patch("backend.follower.main.get_settings", return_value=mock_settings):
                with patch("aiohttp.ClientSession", return_value=session_cm):
                    await service._reconcile_with_api()

        # add_kol 应被调用一次 (KOL id=2)
        service._monitor_manager.add_kol.assert_called_once()
        added_kol = service._monitor_manager.add_kol.call_args[0][0]
        assert added_kol.id == 2

    @pytest.mark.asyncio
    async def test_removes_stale_kol(self, service, mock_settings):
        """缓存有 KOL 但 API 中没有时应调用 remove_kol"""
        from backend.follower.schemas.kol import KolAccount

        # 缓存中有 KOL id=1 和 id=2
        service._monitor_manager._kol_accounts[1] = KolAccount(
            id=1, platform="hyperliquid", kol_address="0x111", is_active=True
        )
        service._monitor_manager._kol_accounts[2] = KolAccount(
            id=2, platform="hyperliquid", kol_address="0x222", is_active=True
        )

        # API 只返回 KOL id=1
        api_kols = [
            {"id": 1, "platform": "hyperliquid", "kol_address": "0x111", "is_active": True},
        ]
        api_wallets_data = {"wallets": []}

        session_cm = self._mock_session(
            [
                (200, api_kols),
                (200, api_wallets_data),
            ]
        )

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with patch("backend.follower.main.get_settings", return_value=mock_settings):
                with patch("aiohttp.ClientSession", return_value=session_cm):
                    await service._reconcile_with_api()

        # remove_kol 应被调用一次 (KOL id=2)
        service._monitor_manager.remove_kol.assert_called_once_with(2)

    @pytest.mark.asyncio
    async def test_adds_missing_wallet(self, service, mock_settings):
        """API 有钱包但缓存没有时应调用 add_user_wallet"""
        from backend.follower.schemas.kol import KolAccount

        service._monitor_manager._cached_user_wallets = ["0xaaa"]

        api_kols = []
        api_wallets_data = {
            "wallets": [
                {"wallet_address": "0xAAA"},
                {"wallet_address": "0xBBB"},
            ]
        }

        session_cm = self._mock_session(
            [
                (200, api_kols),
                (200, api_wallets_data),
            ]
        )

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with patch("backend.follower.main.get_settings", return_value=mock_settings):
                with patch("aiohttp.ClientSession", return_value=session_cm):
                    await service._reconcile_with_api()

        # add_user_wallet 应被调用一次 (0xbbb)
        service._monitor_manager.add_user_wallet.assert_called_once_with("0xbbb")

    @pytest.mark.asyncio
    async def test_removes_stale_wallet(self, service, mock_settings):
        """缓存有钱包但 API 没有时应调用 remove_user_wallet"""
        service._monitor_manager._cached_user_wallets = ["0xaaa", "0xbbb"]

        api_kols = []
        api_wallets_data = {
            "wallets": [
                {"wallet_address": "0xAAA"},
            ]
        }

        session_cm = self._mock_session(
            [
                (200, api_kols),
                (200, api_wallets_data),
            ]
        )

        with patch("asyncio.sleep", new_callable=AsyncMock):
            with patch("backend.follower.main.get_settings", return_value=mock_settings):
                with patch("aiohttp.ClientSession", return_value=session_cm):
                    await service._reconcile_with_api()

        # remove_user_wallet 应被调用一次 (0xbbb)
        service._monitor_manager.remove_user_wallet.assert_called_once_with("0xbbb")


class TestLoadInitialUserWalletsFix:
    """_load_initial_user_wallets 从 dict 提取 wallet_address 的测试"""

    @pytest.fixture
    def service(self):
        return _make_service_with_mock_manager()

    @pytest.fixture
    def mock_settings(self):
        return MagicMock(FASTAPI_BASE_URL="http://testserver", FOLLOWER_API_KEY="test-key")

    @pytest.mark.asyncio
    async def test_extracts_wallet_address_from_dict(self, service, mock_settings):
        """API 返回 dict 列表时，应提取 wallet_address 字符串传给 load_user_wallets"""
        api_response = {
            "wallets": [
                {"wallet_address": "0xABC", "created_at": "2024-01-01"},
                {"wallet_address": "0xDEF", "created_at": "2024-02-01"},
            ]
        }

        resp = AsyncMock()
        resp.status = 200
        resp.json = AsyncMock(return_value=api_response)

        get_cm = AsyncMock()
        get_cm.__aenter__ = AsyncMock(return_value=resp)
        get_cm.__aexit__ = AsyncMock(return_value=False)

        session = AsyncMock()
        session.get = MagicMock(return_value=get_cm)

        session_cm = AsyncMock()
        session_cm.__aenter__ = AsyncMock(return_value=session)
        session_cm.__aexit__ = AsyncMock(return_value=False)

        with patch("backend.follower.main.get_settings", return_value=mock_settings):
            with patch("aiohttp.ClientSession", return_value=session_cm):
                await service._load_initial_user_wallets()

        # load_user_wallets 应收到字符串列表 (非 dict 列表)
        service._monitor_manager.load_user_wallets.assert_called_once_with(["0xABC", "0xDEF"])
