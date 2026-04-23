"""Monitor 管理器 - 协调 Lock 和 Monitor"""

from typing import Awaitable, Callable, Dict, List, Optional

from ..lock.manager import LockManager
from .binance import BinanceMonitor
from .hyperliquid import HyperliquidMonitor
from .user_orders import UserOrderMonitor
from ..schemas.kol import KolAccount
from loguru import logger


class MonitorManager:
    """Monitor 管理器

    职责：
    - 内存存储 KOL 账户列表
    - 协调 Lock 和 Monitor 的联动
    - 处理 kol:add, kol:remove, kol:update 消息
    """

    def __init__(
        self,
        on_lock_acquired: Optional[Callable[[int, KolAccount], Awaitable[None]]] = None,
        on_lock_released: Optional[Callable[[int], Awaitable[None]]] = None,
    ):
        """
        Args:
            on_lock_acquired: 获取锁成功后的回调 (kol_id, account)
            on_lock_released: 锁释放后的回调 (kol_id)
        """
        self._kol_accounts: Dict[int, KolAccount] = {}  # kol_id -> account
        self._kol_addresses: Dict[str, int] = {}  # address -> kol_id (for HL)
        self._hyperliquid_monitor: Optional[HyperliquidMonitor] = None
        self._binance_manager: Optional[BinanceMonitor] = None
        self._user_order_monitor: Optional[UserOrderMonitor] = None
        self._lock_manager: Optional[LockManager] = None
        # 缓存用户钱包（解决 initialize 前 load_user_wallets 的时序问题）
        self._cached_user_wallets: List[str] = []

        # 回调
        self._on_lock_acquired = on_lock_acquired
        self._on_lock_released = on_lock_released

    async def initialize(
        self,
        lock_manager: LockManager,
        kol_accounts: List[KolAccount],
    ) -> None:
        """初始化 MonitorManager

        Args:
            lock_manager: 锁管理器
            kol_accounts: KOL 账户列表
        """
        self._lock_manager = lock_manager

        # 初始化 Hyperliquid Monitor
        self._hyperliquid_monitor = HyperliquidMonitor()

        # 初始化 Binance Monitor Manager
        self._binance_manager = BinanceMonitor()

        # 初始化用户订单监控器
        self._user_order_monitor = UserOrderMonitor(max_wallets=350)
        if self._cached_user_wallets:
            self._user_order_monitor.load_wallets(self._cached_user_wallets)

        # 加载 KOL 账户
        await self.load_kol_accounts(kol_accounts)

        logger.info(f"MonitorManager 初始化完成: {len(self._kol_accounts)} 个 KOL")

    async def load_kol_accounts(self, kol_accounts: List[KolAccount]) -> None:
        """加载 KOL 账户列表

        Args:
            kol_accounts: KOL 账户列表
        """
        self._kol_accounts.clear()
        self._kol_addresses.clear()

        hl_accounts = []
        bn_accounts = []

        for account in kol_accounts:
            if not account.is_active:
                continue

            self._kol_accounts[account.id] = account

            if account.platform == "hyperliquid" and account.kol_address:
                self._kol_addresses[account.kol_address.lower()] = account.id
                hl_accounts.append(account)
            elif account.platform == "binance":
                bn_accounts.append(account)

        # 更新 Hyperliquid Monitor
        if self._hyperliquid_monitor:
            self._hyperliquid_monitor.update_kol_accounts(hl_accounts)

        # 添加 Binance KOL 监控
        if self._binance_manager:
            for account in bn_accounts:
                await self._binance_manager.add_kol(account)

        logger.info(f"加载 KOL 账户: HL={len(hl_accounts)}, BN={len(bn_accounts)}")

    async def add_kol(self, account: KolAccount) -> None:
        """添加 KOL（严格幂等：如果已存在则忽略）

        Args:
            account: KOL 账户
        """
        if account.id in self._kol_accounts:
            logger.debug(f"KOL {account.id} 已存在，忽略 add")
            return

        self._kol_accounts[account.id] = account

        if account.platform == "hyperliquid" and account.kol_address:
            self._kol_addresses[account.kol_address.lower()] = account.id
            if self._hyperliquid_monitor:
                self._hyperliquid_monitor.update_kol_accounts(list(self._kol_accounts.values()))

            # 尝试获取锁
            if self._lock_manager:
                await self._lock_manager.try_acquire(account.id)

        elif account.platform == "binance":
            if self._binance_manager:
                await self._binance_manager.add_kol(account)

        logger.info(f"添加 KOL: kol_id={account.id}, platform={account.platform}")

    async def remove_kol(self, kol_id: int) -> None:
        """移除 KOL

        Args:
            kol_id: KOL ID
        """
        if kol_id not in self._kol_accounts:
            logger.warning(f"KOL {kol_id} 不存在")
            return

        account = self._kol_accounts.pop(kol_id)

        if account.platform == "hyperliquid" and account.kol_address:
            self._kol_addresses.pop(account.kol_address.lower(), None)
            if self._hyperliquid_monitor:
                self._hyperliquid_monitor.update_kol_accounts(list(self._kol_accounts.values()))

            # 释放锁
            if self._lock_manager:
                await self._lock_manager.release(kol_id)

        elif account.platform == "binance":
            if self._binance_manager:
                await self._binance_manager.remove_kol(kol_id)

        logger.info(f"移除 KOL: kol_id={kol_id}")

    async def update_kol(self, account: KolAccount) -> None:
        """更新 KOL

        Args:
            account: KOL 账户
        """
        old_account = self._kol_accounts.get(account.id)

        if old_account is None:
            await self.add_kol(account)
            return

        # 更新内存
        self._kol_accounts[account.id] = account

        if account.platform == "hyperliquid" and account.kol_address:
            if old_account.kol_address != account.kol_address:
                # 地址变更
                if old_account.kol_address:
                    self._kol_addresses.pop(old_account.kol_address.lower(), None)
                self._kol_addresses[account.kol_address.lower()] = account.id

            if self._hyperliquid_monitor:
                self._hyperliquid_monitor.update_kol_accounts(list(self._kol_accounts.values()))

        elif account.platform == "binance":
            # Binance 重新添加会重启监控
            if self._binance_manager:
                await self._binance_manager.remove_kol(account.id)
                if account.is_active:
                    await self._binance_manager.add_kol(account)

        logger.info(f"更新 KOL: kol_id={account.id}")

    async def add_user_wallet(self, wallet_address: str) -> None:
        """添加用户钱包地址

        Args:
            wallet_address: 钱包地址
        """
        addr = wallet_address.lower()
        if addr not in {w.lower() for w in self._cached_user_wallets}:
            self._cached_user_wallets.append(addr)

        if self._user_order_monitor:
            await self._user_order_monitor.subscribe_wallet(addr)
            logger.info(f"添加用户钱包: {addr[:10]}...")

    async def remove_user_wallet(self, wallet_address: str) -> None:
        """移除用户钱包地址

        Args:
            wallet_address: 钱包地址
        """
        addr = wallet_address.lower()
        self._cached_user_wallets = [w for w in self._cached_user_wallets if w.lower() != addr]

        if self._user_order_monitor:
            await self._user_order_monitor.unsubscribe_wallet(addr)
            logger.info(f"移除用户钱包: {addr[:10]}...")

    async def load_user_wallets(self, wallets: List[str]) -> None:
        """加载用户钱包地址列表

        Args:
            wallets: 钱包地址列表
        """
        self._cached_user_wallets = list(wallets)
        if self._user_order_monitor:
            self._user_order_monitor.load_wallets(wallets)
            logger.info(f"加载用户钱包: {len(wallets)} 个")

    async def on_lock_acquired_callback(self, kol_id: int) -> None:
        """锁获取成功回调

        Args:
            kol_id: KOL ID
        """
        account = self._kol_accounts.get(kol_id)
        if not account:
            logger.warning(f"锁获取成功但 KOL {kol_id} 不存在")
            return

        logger.info(f"锁获取成功，开始监控: kol_id={kol_id}")

        if self._on_lock_acquired:
            await self._on_lock_acquired(kol_id, account)

    async def on_lock_released_callback(self, kol_id: int) -> None:
        """锁释放回调

        Args:
            kol_id: KOL ID
        """
        account = self._kol_accounts.get(kol_id)
        if not account:
            return

        logger.info(f"锁释放，停止监控: kol_id={kol_id}")

        if self._on_lock_released:
            await self._on_lock_released(kol_id)

    async def start_all(self) -> None:
        """启动所有监控"""
        # 启动 Hyperliquid Monitor
        if self._hyperliquid_monitor:
            await self._hyperliquid_monitor.start()

        # 启动用户订单监控
        if self._user_order_monitor:
            await self._user_order_monitor.start()

        # 启动心跳
        if self._lock_manager:
            await self._lock_manager.start_heartbeat()

        logger.info("所有 Monitor 已启动")

    async def stop_all(self) -> None:
        """停止所有监控"""
        # 释放所有锁
        if self._lock_manager:
            await self._lock_manager.release_all()
            await self._lock_manager.stop_heartbeat()

        # 停止 Binance Monitor
        if self._binance_manager:
            await self._binance_manager.stop_all()

        # 停止 Hyperliquid Monitor
        if self._hyperliquid_monitor:
            await self._hyperliquid_monitor.stop()

        # 停止用户订单监控
        if self._user_order_monitor:
            await self._user_order_monitor.stop()

        logger.info("所有 Monitor 已停止")

    def get_kol_account(self, kol_id: int) -> Optional[KolAccount]:
        """获取 KOL 账户"""
        return self._kol_accounts.get(kol_id)

    def get_all_kol_accounts(self) -> List[KolAccount]:
        """获取所有 KOL 账户"""
        return list(self._kol_accounts.values())

    @property
    def hyperliquid_monitor(self) -> Optional[HyperliquidMonitor]:
        return self._hyperliquid_monitor

    @property
    def binance_manager(self) -> Optional[BinanceMonitor]:
        return self._binance_manager

    @property
    def lock_manager(self) -> Optional[LockManager]:
        return self._lock_manager
