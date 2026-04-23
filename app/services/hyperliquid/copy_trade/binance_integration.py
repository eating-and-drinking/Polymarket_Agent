"""Follow 系统 - 币安监控集成

将 BinanceMonitorService 集成到现有跟单系统：

┌─────────────────────────────────────────────────────────────────────────┐
│                         Binance 跟单集成                                │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  BinanceUserMonitor (WebSocket)                                         │
│         │                                                               │
│         ▼                                                               │
│  BinanceTradeParser (事件解析)                                           │
│         │                                                               │
│         ▼                                                               │
│  SignalRouter (信号路由)                                                 │
│         │                                                               │
│         ▼                                                               │
│  SignalProcessor → TradeExecutor → BinanceService                      │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
"""

import asyncio
from typing import Any, Dict, Optional, Set

from app.utils.logger import setup_logger
from app.utils.encryption import encryption_service
from app.services.binance.monitor_service import get_binance_monitor, BinanceUserMonitor
from app.services.binance.trading_service import get_binance_service
from app.services.hyperliquid.copy_trade.binance_trade_parser import (
    get_binance_trade_parser, BinanceTradeParser, BinanceAccountUpdate
)
from app.services.hyperliquid.copy_trade.models import KolTrade
from app.services.hyperliquid.copy_trade.optimized_kol_tracker import (
    get_optimized_kol_tracker,
    KolTrackingData
)
from app.core.database import AsyncSessionLocal
from sqlalchemy import select
from app.models.hyperliquid_models import BinanceKolAccount, BinancePortfolioData, HLCopyConfig, CopyStatus

logger = setup_logger(__name__)


class BinanceIntegration:
    """币安监控集成器

    职责：
    1. 初始化 BinanceTradeParser
    2. 集成到 BinanceMonitorService 的回调链
    3. 将解析后的交易信号发送到 SignalRouter
    4. 管理 KOL 账户注册
    """

    def __init__(self):
        self._binance_monitor: Optional[BinanceUserMonitor] = None
        self._trade_parser: BinanceTradeParser = get_binance_trade_parser()
        self.__signal_router = None  # 懒加载
        self._is_running = False
        self._kol_tracker = get_optimized_kol_tracker()

    @property
    def _signal_router(self):
        """懒加载 SignalRouter"""
        if self.__signal_router is None:
            from app.services.hyperliquid.copy_trade.signal_router import get_signal_router
            self.__signal_router = get_signal_router()
        return self.__signal_router

    @_signal_router.setter
    def _signal_router(self, value):
        """允许测试时设置 mock"""
        self.__signal_router = value

    async def initialize(self):
        """初始化集成"""
        logger.info("初始化币安监控集成...")

        # 获取监控服务
        self._binance_monitor = get_binance_monitor()

        # 添加交易解析回调
        self._trade_parser.add_trade_callback(self._on_trade_parsed)

        # 添加账户更新回调（用于同步持仓）
        self._trade_parser.add_account_callback(self._on_account_update)

        logger.debug("币安监控集成初始化完成")

    async def start(self):
        """启动币安监控"""
        if self._is_running:
            logger.warning("币安监控集成已在运行")
            return

        await self.initialize()

        # 注册 KOL 账户
        await self._register_kol_accounts()

        # 添加回调到监控服务
        monitor = self._binance_monitor  # type: ignore[assignment]
        assert monitor is not None, "Binance monitor not initialized"
        monitor.add_callback(self._on_monitor_event)

        # 启动监控服务
        await monitor.start()

        self._is_running = True
        logger.info("币安监控集成已启动")

    async def stop(self):
        """停止币安监控"""
        if not self._is_running:
            return

        monitor = self._binance_monitor  # type: ignore[assignment]
        assert monitor is not None, "Binance monitor not initialized"

        # 移除回调
        monitor.remove_callback(self._on_monitor_event)

        # 停止监控服务
        await monitor.stop()

        # 清理回调
        self._trade_parser.remove_trade_callback(self._on_trade_parsed)

        self._is_running = False
        logger.info("币安监控集成已停止")

    async def _register_kol_accounts(self):
        """从数据库注册所有活跃的 KOL 账户"""
        try:
            async with AsyncSessionLocal() as session:  # type: ignore[attr-defined]
                result = await session.execute(
                    select(BinanceKolAccount).where(
                        BinanceKolAccount.is_active.is_(True),
                        BinanceKolAccount.monitor_status.in_(["pending", "running"])
                    )
                )
                kol_accounts = result.scalars().all()

                # 第一步：先注册所有 KOL 账户到交易解析器
                for kol in kol_accounts:
                    self._trade_parser.register_kol_account(kol.id, "")

                # 第二步：并发获取所有 KOL 的初始持仓和余额
                if kol_accounts:
                    logger.info(f"并发获取 {len(kol_accounts)} 个 KOL 的初始持仓和余额...")

                    # 创建并发任务
                    async def get_kol_positions(kol):
                        wallet = f"kol_{kol.id}"
                        try:
                            # 解密 API 密钥
                            api_key = encryption_service.decrypt_if_needed(kol.api_key)
                            api_secret = encryption_service.decrypt_if_needed(kol.api_secret)

                            # 根据 KOL 的 is_testnet 选择正确的服务
                            binance_service = get_binance_service(is_testnet=kol.is_testnet)

                            # 从币安 API 获取所有持仓
                            positions = await binance_service.get_all_positions(
                                api_key=api_key,
                                secret_key=api_secret
                            )

                            # 从币安 API 获取账户余额
                            balance = 0.0
                            try:
                                account_info = await binance_service.get_account_info(
                                    api_key=api_key,
                                    secret_key=api_secret
                                )
                                for asset in account_info.get("assets", []):
                                    if asset.get("asset") == "USDT":
                                        balance = float(asset.get("availableBalance", 0))
                                        break
                            except Exception as e:
                                logger.warning(f"获取 KOL {kol.id} 余额失败: {e}")

                            return wallet, positions, balance, None
                        except Exception as e:
                            logger.warning(f"获取 KOL {kol.id} 初始持仓失败: {e}")
                            return wallet, [], 0, str(e)

                    # 并发执行
                    results = await asyncio.gather(
                        *[get_kol_positions(kol) for kol in kol_accounts],
                        return_exceptions=True
                    )

                    # 第三步：处理结果并同步到 tracker
                    success_count = 0
                    for result in results:
                        if isinstance(result, Exception):
                            continue

                        wallet, positions, balance, error = result
                        if error:
                            continue

                        # 同步到 optimized_kol_tracker
                        if wallet not in self._kol_tracker._kol_data:
                            self._kol_tracker._kol_data[wallet] = KolTrackingData(wallet=wallet)

                        kol_data = self._kol_tracker._kol_data[wallet]

                        for pos in positions:
                            symbol = pos.get("symbol", "").replace("USDT", "")
                            position_amt = float(pos.get("positionAmt", 0))
                            leverage = int(pos.get("leverage", 10))
                            if position_amt != 0:
                                kol_data.positions[symbol] = position_amt
                                kol_data.leverages[symbol] = leverage

                        # 同步余额（如果获取到了）
                        if balance > 0 and not kol_data.balance_initialized:
                            kol_data.balance = balance
                            kol_data.balance_initialized = True
                            logger.info(f"已同步 KOL {wallet} 的余额: ${balance}")

                        non_zero_positions = len([p for p in positions if float(p.get('positionAmt', 0)) != 0])
                        if non_zero_positions > 0:
                            logger.info(f"已同步 KOL {wallet} 的初始持仓，共 {non_zero_positions} 个")
                            success_count += 1

                    logger.info(f"已注册 {len(kol_accounts)} 个币安 KOL 账户，{success_count} 个获取持仓成功")

        except Exception as e:
            logger.exception(f"注册 KOL 账户失败: {e}")

    async def _on_monitor_event(self, event: Dict):
        """监控事件回调"""
        try:
            await self._trade_parser.handle_event(event)
        except Exception as e:
            logger.exception(f"处理币安监控事件失败: {e}")

    async def _on_trade_parsed(self, kol_trade: KolTrade):
        """交易解析回调 - 发送到 SignalRouter"""
        try:
            # 获取该 KOL 的跟单配置和 KOL 名称
            config_ids, kol_name = await self._get_config_ids_for_kol(kol_trade)

            if not config_ids:
                logger.debug(
                    f"无跟单配置，跳过交易: kol={kol_trade.wallet}, "
                    f"coin={kol_trade.coin}"
                )
                return

            # 设置 KOL 名称（用于交易记录显示）
            if kol_name:
                kol_trade.kol_name = kol_name

            # 发送到 SignalRouter
            result = await self._signal_router.process_trade(kol_trade, config_ids)

            if result["success"]:
                logger.debug(
                    f"币安信号已发送: kol={kol_trade.wallet}, kol_name={kol_name}, "
                    f"coin={kol_trade.coin}, configs={len(config_ids)}"
                )
            else:
                logger.warning(
                    f"币安信号发送失败: kol={kol_trade.wallet}, "
                    f"error={result.get('error')}"
                )

        except Exception as e:
            logger.exception(f"处理解析后的交易失败: {e}")

    async def _on_account_update(self, account_update: BinanceAccountUpdate):
        """处理账户更新事件

        ⚠️ 注意：此方法仅用于同步初始持仓
        后续持仓变化由 ORDER_TRADE_UPDATE 事件处理（_update_position）
        """
        kol_account_id = account_update.kol_account_id
        wallet = f"kol_{kol_account_id}"

        # 获取 KOL 追踪数据
        if wallet not in self._kol_tracker._kol_data:
            self._kol_tracker._kol_data[wallet] = KolTrackingData(wallet=wallet)

        kol_data = self._kol_tracker._kol_data[wallet]

        # 🔴 只在初始化时同步持仓（如果还没有记录）
        # 后续持仓变化由 _update_position() 处理
        for symbol, position in account_update.positions.items():
            if symbol not in kol_data.positions:
                kol_data.positions[symbol] = position
                logger.debug(
                    f"同步 KOL 初始持仓: wallet={wallet}, "
                    f"symbol={symbol}, position={position}"
                )

        # 更新余额（首次）
        if "USDT" in account_update.balances and not kol_data.balance_initialized:
            kol_data.balance = account_update.balances["USDT"]
            kol_data.balance_initialized = True
            logger.debug(f"同步 KOL 余额: wallet={wallet}, balance={kol_data.balance}")

        logger.debug(
            f"账户更新: kol_id={kol_account_id}, "
            f"positions={list(account_update.positions.keys())}"
        )

    async def _get_config_ids_for_kol(self, kol_trade: KolTrade) -> tuple[Set[int], Optional[str]]:
        """获取跟随该 KOL 的配置 ID 列表和 KOL 名称

        Returns:
            (config_ids, kol_name): 配置ID集合和KOL名称

        kol_wallet 格式:
        - hyperliquid: "0x1234...abcd" (钱包地址)
        - binance: "kol_{id}" (如 kol_123)
        - gate: "gate_kol_{id}" (如 gate_kol_123)
        """
        try:
            kol_wallet = kol_trade.wallet

            # 判断 KOL 类型
            if kol_wallet.startswith("kol_"):
                # 币安 KOL - 使用 "kol_{id}" 格式
                parts = kol_wallet.split("_")
                if len(parts) < 2 or not parts[1]:
                    logger.warning(f"无效的币安 KOL 钱包格式: {kol_wallet}")
                    return set(), None
                try:
                    small_account_id = int(parts[1])
                except ValueError:
                    logger.warning(f"币安 KOL ID 解析失败: {kol_wallet}")
                    return set(), None

                async with AsyncSessionLocal() as session:
                    # 查询小号账户，获取绑定的 KOL ID
                    kol_account = await session.get(BinanceKolAccount, small_account_id)
                    if not kol_account:
                        logger.warning(f"小号账户不存在: {small_account_id}")
                        return set(), None
                    
                    # 获取绑定的 KOL ID (portfolio_id)
                    kol_id = kol_account.kol_account_id
                    kol_name = None
                    
                    # 如果绑定了 KOL，查询 KOL 名称
                    if kol_id:
                        kol_data = await session.execute(
                            select(BinancePortfolioData).where(
                                BinancePortfolioData.portfolio_id == kol_id
                            )
                        )
                        kol_info = kol_data.scalar_one_or_none()
                        if kol_info:
                            kol_name = kol_info.nickname
                        else:
                            # KOL 不存在，使用默认名称
                            kol_name = f"KOL {kol_id}"
                    
                    # 查询跟随该小号的活跃配置 (使用新的统一字段 kol_account_id)
                    result = await session.execute(
                        select(HLCopyConfig).where(
                            HLCopyConfig.source_platform == "binance",
                            HLCopyConfig.kol_account_id == small_account_id,
                            HLCopyConfig.status == CopyStatus.ACTIVE
                        )
                    )
                    configs = result.scalars().all()

                    config_ids = {config.id for config in configs}

                    if config_ids:
                        logger.debug(
                            f"找到 {len(config_ids)} 个跟随小号 {small_account_id} (KOL: {kol_name}) 的配置"
                        )

                    return config_ids, kol_name

            elif kol_wallet.startswith("gate_kol_"):
                # Gate KOL - 使用 "gate_kol_{id}" 格式
                parts = kol_wallet.split("_")
                if len(parts) < 3 or not parts[2]:
                    logger.warning(f"无效的 Gate KOL 钱包格式: {kol_wallet}")
                    return set(), None
                try:
                    kol_account_id = int(parts[2])
                except ValueError:
                    logger.warning(f"Gate KOL ID 解析失败: {kol_wallet}")
                    return set(), None

                async with AsyncSessionLocal() as session:
                    # 查询跟随该 Gate KOL 的活跃配置 (使用新的统一字段 kol_account_id)
                    result = await session.execute(
                        select(HLCopyConfig).where(
                            HLCopyConfig.source_platform == "gate",
                            HLCopyConfig.kol_account_id == kol_account_id,
                            HLCopyConfig.status == CopyStatus.ACTIVE
                        )
                    )
                    configs = result.scalars().all()

                    config_ids = {config.id for config in configs}

                    if config_ids:
                        logger.debug(
                            f"找到 {len(config_ids)} 个跟随 Gate KOL {kol_account_id} 的配置"
                        )

                    return config_ids, None

            # Hyperliquid KOL 或未知类型
            return set(), None

        except Exception as e:
            logger.exception(f"获取 KOL 配置失败: {e}")
            return set(), None

    def add_kol_account(self, kol_account_id: int):
        """添加单个 KOL 账户到监控"""
        self._trade_parser.register_kol_account(kol_account_id, "")

    async def add_kol_account_async(self, kol_account_id: int):
        """添加单个 KOL 账户到监控（异步版本，获取初始持仓）"""
        self._trade_parser.register_kol_account(kol_account_id, "")

        # 获取初始持仓
        wallet = f"kol_{kol_account_id}"
        try:
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id)
                )
                kol = result.scalar_one_or_none()

                if not kol:
                    logger.warning(f"KOL 账户 {kol_account_id} 不存在")
                    return

                # 解密 API 密钥
                api_key = encryption_service.decrypt_if_needed(kol.api_key)
                api_secret = encryption_service.decrypt_if_needed(kol.api_secret)

                # 根据 KOL 的 is_testnet 选择正确的服务
                binance_service = get_binance_service(is_testnet=kol.is_testnet)

                # 获取持仓
                positions = await binance_service.get_all_positions(
                    api_key=api_key,
                    secret_key=api_secret
                )

                # 同步到 tracker
                if wallet not in self._kol_tracker._kol_data:
                    self._kol_tracker._kol_data[wallet] = KolTrackingData(wallet=wallet)

                kol_data = self._kol_tracker._kol_data[wallet]

                position_count = 0
                for pos in positions:
                    symbol = pos.get("symbol", "").replace("USDT", "")
                    position_amt = float(pos.get("positionAmt", 0))
                    leverage = int(pos.get("leverage", 10))
                    if position_amt != 0:
                        kol_data.positions[symbol] = position_amt
                        kol_data.leverages[symbol] = leverage
                        position_count += 1

                logger.info(f"已同步 KOL {kol_account_id} 初始持仓，共 {position_count} 个")

        except Exception as e:
            logger.warning(f"获取 KOL {kol_account_id} 初始持仓失败: {e}")

    def remove_kol_account(self, kol_account_id: int):
        """从监控中移除 KOL 账户"""
        self._trade_parser.unregister_kol_account(kol_account_id)

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "is_running": self._is_running,
            "trade_parser": self._trade_parser.get_stats(),
            "signal_router": self._signal_router.get_stats(),
        }


# 单例模式
_binance_integration: Optional[BinanceIntegration] = None


def get_binance_integration() -> BinanceIntegration:
    """获取币安集成单例"""
    global _binance_integration
    if _binance_integration is None:
        _binance_integration = BinanceIntegration()
    return _binance_integration
