"""Monitor Manager 模块测试"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))


class TestMonitorManager:
    """MonitorManager 测试"""

    @pytest.fixture
    def mock_callbacks(self):
        """创建模拟回调"""
        on_lock_acquired = AsyncMock()
        on_lock_released = AsyncMock()
        return on_lock_acquired, on_lock_released

    @pytest.fixture
    def mock_lock_manager(self):
        """创建模拟 LockManager"""
        manager = MagicMock()
        manager.try_acquire = AsyncMock()
        manager.release = AsyncMock()
        manager.release_all = AsyncMock()
        manager.start_heartbeat = AsyncMock()
        manager.stop_heartbeat = AsyncMock()
        return manager

    @pytest.fixture
    def mock_hyperliquid_monitor(self):
        """创建模拟 HyperliquidMonitor"""
        monitor = MagicMock()
        monitor.start = AsyncMock()
        monitor.stop = AsyncMock()
        monitor.update_kol_accounts = MagicMock()
        return monitor

    @pytest.fixture
    def mock_binance_monitor(self):
        """创建模拟 BinanceMonitor"""
        monitor = MagicMock()
        monitor.start = AsyncMock()
        monitor.stop = AsyncMock()
        monitor.stop_all = AsyncMock()
        monitor.add_kol = AsyncMock()
        monitor.remove_kol = AsyncMock()
        return monitor

    @pytest.fixture
    def mock_user_order_monitor(self):
        """创建模拟 UserOrderMonitor"""
        monitor = MagicMock()
        monitor.start = AsyncMock()
        monitor.stop = AsyncMock()
        monitor.load_wallets = MagicMock()
        monitor.subscribe_wallet = AsyncMock()
        monitor.unsubscribe_wallet = AsyncMock()
        return monitor

    @pytest.fixture
    def manager(
        self, mock_callbacks, mock_lock_manager, mock_hyperliquid_monitor, mock_binance_monitor, mock_user_order_monitor
    ):
        """创建 MonitorManager 实例"""
        from backend.follower.monitor.manager import MonitorManager

        on_lock_acquired, on_lock_released = mock_callbacks
        mgr = MonitorManager(on_lock_acquired, on_lock_released)
        mgr._lock_manager = mock_lock_manager
        mgr._hyperliquid_monitor = mock_hyperliquid_monitor
        mgr._binance_manager = mock_binance_monitor
        mgr._user_order_monitor = mock_user_order_monitor
        return mgr

    @pytest.fixture
    def sample_hl_account(self):
        """创建示例 Hyperliquid KOL 账户"""
        from backend.follower.schemas.kol import KolAccount

        return KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0x1234567890abcdef",
            is_active=True,
        )

    @pytest.fixture
    def sample_bn_account(self):
        """创建示例 Binance KOL 账户"""
        from backend.follower.schemas.kol import KolAccount

        return KolAccount(
            id=2,
            platform="binance",
            api_key="test_api_key",
            api_secret="test_api_secret",
            is_active=True,
        )

    @pytest.mark.asyncio
    async def test_initialize(
        self,
        manager,
        mock_lock_manager,
        mock_hyperliquid_monitor,
        mock_binance_monitor,
        mock_user_order_monitor,
        sample_hl_account,
        sample_bn_account,
    ):
        """测试初始化"""
        from backend.follower.monitor.manager import MonitorManager

        on_lock_acquired, on_lock_released = manager._on_lock_acquired, manager._on_lock_released

        with patch("backend.follower.monitor.manager.HyperliquidMonitor", return_value=mock_hyperliquid_monitor):
            with patch("backend.follower.monitor.manager.BinanceMonitor", return_value=mock_binance_monitor):
                with patch("backend.follower.monitor.manager.UserOrderMonitor", return_value=mock_user_order_monitor):
                    await manager.initialize(mock_lock_manager, [sample_hl_account, sample_bn_account])

        assert manager._lock_manager == mock_lock_manager
        assert manager._hyperliquid_monitor == mock_hyperliquid_monitor
        assert manager._binance_manager == mock_binance_monitor
        mock_hyperliquid_monitor.update_kol_accounts.assert_called_once()
        mock_binance_monitor.add_kol.assert_called_once()

    @pytest.mark.asyncio
    async def test_load_kol_accounts(
        self, manager, mock_hyperliquid_monitor, mock_binance_monitor, sample_hl_account, sample_bn_account
    ):
        """测试加载 KOL 账户"""
        await manager.load_kol_accounts([sample_hl_account, sample_bn_account])

        assert len(manager._kol_accounts) == 2
        assert 1 in manager._kol_accounts
        assert 2 in manager._kol_accounts
        mock_hyperliquid_monitor.update_kol_accounts.assert_called_once()
        mock_binance_monitor.add_kol.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_kol_hyperliquid(self, manager, mock_lock_manager, mock_hyperliquid_monitor, sample_hl_account):
        """测试添加 Hyperliquid KOL"""
        await manager.add_kol(sample_hl_account)

        assert sample_hl_account.id in manager._kol_accounts
        assert "0x1234567890abcdef" in manager._kol_addresses
        mock_hyperliquid_monitor.update_kol_accounts.assert_called()
        mock_lock_manager.try_acquire.assert_called_once_with(sample_hl_account.id)

    @pytest.mark.asyncio
    async def test_add_kol_binance(self, manager, mock_binance_monitor, sample_bn_account):
        """测试添加 Binance KOL"""
        await manager.add_kol(sample_bn_account)

        assert sample_bn_account.id in manager._kol_accounts
        mock_binance_monitor.add_kol.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_kol_duplicate(
        self, manager, mock_lock_manager, mock_hyperliquid_monitor, mock_binance_monitor, sample_hl_account
    ):
        """测试添加重复 KOL - 严格幂等，忽略重复"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account

        await manager.add_kol(sample_hl_account)

        # 重复时应忽略，不调用任何更新
        mock_hyperliquid_monitor.update_kol_accounts.assert_not_called()
        mock_lock_manager.try_acquire.assert_not_called()

    @pytest.mark.asyncio
    async def test_remove_kol_hyperliquid(
        self, manager, mock_lock_manager, mock_hyperliquid_monitor, sample_hl_account
    ):
        """测试移除 Hyperliquid KOL"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account
        manager._kol_addresses[sample_hl_account.kol_address.lower()] = sample_hl_account.id

        await manager.remove_kol(sample_hl_account.id)

        assert sample_hl_account.id not in manager._kol_accounts
        assert sample_hl_account.kol_address.lower() not in manager._kol_addresses
        mock_hyperliquid_monitor.update_kol_accounts.assert_called()
        mock_lock_manager.release.assert_called_once_with(sample_hl_account.id)

    @pytest.mark.asyncio
    async def test_remove_kol_binance(self, manager, mock_binance_monitor, sample_bn_account):
        """测试移除 Binance KOL"""
        manager._kol_accounts[sample_bn_account.id] = sample_bn_account

        await manager.remove_kol(sample_bn_account.id)

        assert sample_bn_account.id not in manager._kol_accounts
        mock_binance_monitor.remove_kol.assert_called_once()

    @pytest.mark.asyncio
    async def test_remove_kol_not_found(self, manager):
        """测试移除不存在的 KOL"""
        result = await manager.remove_kol(999)
        # Should not raise, just warn

    @pytest.mark.asyncio
    async def test_update_kol_hyperliquid(self, manager, mock_hyperliquid_monitor, sample_hl_account):
        """测试更新 Hyperliquid KOL"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account
        manager._kol_addresses[sample_hl_account.kol_address.lower()] = sample_hl_account.id

        updated_account = sample_hl_account.model_copy()
        updated_account.kol_address = "0xabcdef1234567890"

        await manager.update_kol(updated_account)

        assert "0xabcdef1234567890" in manager._kol_addresses
        assert "0x1234567890abcdef" not in manager._kol_addresses
        mock_hyperliquid_monitor.update_kol_accounts.assert_called()

    @pytest.mark.asyncio
    async def test_update_kol_add_if_not_exists(
        self, manager, mock_lock_manager, mock_hyperliquid_monitor, sample_hl_account
    ):
        """测试更新不存在的 KOL 时添加"""
        await manager.update_kol(sample_hl_account)

        assert sample_hl_account.id in manager._kol_accounts

    @pytest.mark.asyncio
    async def test_on_lock_acquired_callback(self, manager, sample_hl_account):
        """测试锁获取成功回调"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account

        await manager.on_lock_acquired_callback(sample_hl_account.id)

        manager._on_lock_acquired.assert_called_once_with(sample_hl_account.id, sample_hl_account)

    @pytest.mark.asyncio
    async def test_on_lock_acquired_callback_kol_not_found(self, manager):
        """测试锁获取成功但 KOL 不存在"""
        await manager.on_lock_acquired_callback(999)
        manager._on_lock_acquired.assert_not_called()

    @pytest.mark.asyncio
    async def test_on_lock_released_callback(self, manager, sample_hl_account):
        """测试锁释放回调"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account

        await manager.on_lock_released_callback(sample_hl_account.id)

        manager._on_lock_released.assert_called_once_with(sample_hl_account.id)

    @pytest.mark.asyncio
    async def test_start_all(self, manager, mock_hyperliquid_monitor, mock_lock_manager):
        """测试启动所有监控"""
        await manager.start_all()

        mock_hyperliquid_monitor.start.assert_called_once()
        mock_lock_manager.start_heartbeat.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_all(self, manager, mock_hyperliquid_monitor, mock_binance_monitor, mock_lock_manager):
        """测试停止所有监控"""
        await manager.stop_all()

        mock_lock_manager.release_all.assert_called_once()
        mock_lock_manager.stop_heartbeat.assert_called_once()
        mock_binance_monitor.stop_all.assert_called_once()
        mock_hyperliquid_monitor.stop.assert_called_once()

    def test_get_kol_account(self, manager, sample_hl_account):
        """测试获取 KOL 账户"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account

        result = manager.get_kol_account(sample_hl_account.id)

        assert result == sample_hl_account

    def test_get_kol_account_not_found(self, manager):
        """测试获取不存在的 KOL"""
        result = manager.get_kol_account(999)
        assert result is None

    def test_get_all_kol_accounts(self, manager, sample_hl_account, sample_bn_account):
        """测试获取所有 KOL 账户"""
        manager._kol_accounts[sample_hl_account.id] = sample_hl_account
        manager._kol_accounts[sample_bn_account.id] = sample_bn_account

        result = manager.get_all_kol_accounts()

        assert len(result) == 2
        assert sample_hl_account in result
        assert sample_bn_account in result

    def test_properties(self, manager, mock_hyperliquid_monitor, mock_binance_monitor, mock_lock_manager):
        """测试属性访问器"""
        assert manager.hyperliquid_monitor == mock_hyperliquid_monitor
        assert manager.binance_manager == mock_binance_monitor
        assert manager.lock_manager == mock_lock_manager

    # ==================== UserOrderMonitor 相关测试 ====================

    @pytest.mark.asyncio
    async def test_add_user_wallet(self, manager, mock_user_order_monitor):
        """测试添加用户钱包"""
        await manager.add_user_wallet("0xABC")
        mock_user_order_monitor.subscribe_wallet.assert_called_once_with("0xabc")
        assert "0xabc" in manager._cached_user_wallets

    @pytest.mark.asyncio
    async def test_add_user_wallet_duplicate(self, manager, mock_user_order_monitor):
        """测试添加重复钱包"""
        manager._cached_user_wallets = ["0xabc"]
        await manager.add_user_wallet("0xABC")
        # 不应重复添加到缓存
        assert manager._cached_user_wallets.count("0xabc") == 1

    @pytest.mark.asyncio
    async def test_remove_user_wallet(self, manager, mock_user_order_monitor):
        """测试移除用户钱包"""
        manager._cached_user_wallets = ["0xabc", "0xdef"]
        await manager.remove_user_wallet("0xABC")
        mock_user_order_monitor.unsubscribe_wallet.assert_called_once_with("0xabc")
        assert "0xabc" not in manager._cached_user_wallets
        assert "0xdef" in manager._cached_user_wallets

    @pytest.mark.asyncio
    async def test_load_user_wallets(self, manager, mock_user_order_monitor):
        """测试加载用户钱包列表"""
        wallets = ["0xAAA", "0xBBB"]
        await manager.load_user_wallets(wallets)
        assert manager._cached_user_wallets == wallets
        mock_user_order_monitor.load_wallets.assert_called_once_with(wallets)

    @pytest.mark.asyncio
    async def test_load_user_wallets_before_initialize(self):
        """测试初始化前加载钱包（缓冲机制）"""
        from backend.follower.monitor.manager import MonitorManager

        mgr = MonitorManager()
        await mgr.load_user_wallets(["0xAAA"])
        assert mgr._cached_user_wallets == ["0xAAA"]

    @pytest.mark.asyncio
    async def test_start_all_starts_user_order_monitor(
        self, manager, mock_user_order_monitor, mock_hyperliquid_monitor, mock_lock_manager
    ):
        """测试 start_all 启动 UserOrderMonitor"""
        await manager.start_all()
        mock_user_order_monitor.start.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_all_stops_user_order_monitor(
        self, manager, mock_user_order_monitor, mock_hyperliquid_monitor, mock_binance_monitor, mock_lock_manager
    ):
        """测试 stop_all 停止 UserOrderMonitor"""
        await manager.stop_all()
        mock_user_order_monitor.stop.assert_called_once()
