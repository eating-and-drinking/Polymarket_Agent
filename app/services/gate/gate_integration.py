"""Gate 集成模块

将 Gate 集成到现有的跟单系统中。
负责：
- 初始化 Gate 监控服务
- 处理 Gate 交易事件
- 与 FollowMaster 集成
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
import time
from typing import Any, Dict, Optional

from app.core.database import SessionLocal
from app.models.hyperliquid_models import GateKolAccount, GatePortfolioData, CopyStatus, HLCopyConfig
from app.services.gate.gate_circuit_breaker import get_gate_circuit_breaker

from app.services.gate.gate_trade_parser import (
    GateTradeParser,
    get_gate_trade_parser,
)
from app.services.gate.monitor_service import (
    GateMonitorService,
    GatePositionEvent,
    GateTradeEvent,
    get_gate_monitor,
)
# 注意：optimized_kol_tracker 和 signal_router 在 __init__ 和方法中使用延迟导入
# 以避免与 follow_master 的循环导入
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class GateIntegration:
    """Gate 集成服务

    将 Gate 集成到跟单系统，提供：
    - Gate KOL 账户监控
    - 交易事件处理
    - 持仓同步

    使用示例:
        gate_integration = GateIntegration()
        await gate_integration.start()

        # 添加 KOL 账户
        await gate_integration.add_kol_account(account_id)

        # 停止
        await gate_integration.stop()
    """

    def __init__(self):
        self.parser: GateTradeParser = get_gate_trade_parser()
        self.circuit_breaker = get_gate_circuit_breaker()

        # 服务
        self.monitor: Optional[GateMonitorService] = None
        self.kol_tracker = None  # 类型: Optional[OptimizedKolTracker]
        self._signal_router = None  # 延迟初始化

        # 状态
        self.running = False
        self._tasks: list = []

        # 配置
        self._is_testnet = False

        # 缓存配置 ID（用于跟单）- 带有过期时间
        self._config_ids_cache: Dict[str, tuple] = {}  # wallet -> (config_ids, kol_name, timestamp)
        self._cache_ttl_seconds = 300  # 5分钟缓存过期时间

    def _is_cache_expired(self, timestamp: float) -> bool:
        """检查缓存是否过期"""
        return time.time() - timestamp > self._cache_ttl_seconds

    def _invalidate_cache(self, wallet: Optional[str] = None):
        """使缓存失效

        Args:
            wallet: 可选，指定失效特定 wallet 的缓存，为 None 则失效所有
        """
        if wallet:
            keys_to_remove = [k for k in self._config_ids_cache.keys() if k == wallet]
        else:
            keys_to_remove = list(self._config_ids_cache.keys())

        for key in keys_to_remove:
            del self._config_ids_cache[key]

        if wallet:
            logger.debug(f"失效缓存: {wallet}")
        else:
            logger.debug(f"失效所有缓存，共 {len(keys_to_remove)} 条")

    async def start(
        self,
        is_testnet: bool = False,
        kol_tracker = None  # Optional[OptimizedKolTracker]
    ):
        """启动 Gate 集成服务

        Args:
            is_testnet: 是否使用测试网
            kol_tracker: KOL 追踪器实例
        """
        if self.running:
            logger.warning("Gate 集成已启动")
            return

        # 延迟导入以避免循环依赖
        from app.services.hyperliquid.copy_trade.optimized_kol_tracker import get_optimized_kol_tracker
        from app.services.hyperliquid.copy_trade.signal_router import get_signal_router

        self.running = True
        self._is_testnet = is_testnet
        self.kol_tracker = kol_tracker or get_optimized_kol_tracker()
        self._signal_router = get_signal_router()

        # 初始化监控服务
        self.monitor = get_gate_monitor(is_testnet=is_testnet)

        # 设置回调
        self.monitor.set_trade_callback(self._on_trade_event)
        self.monitor.set_position_callback(self._on_position_event)
        self.monitor.set_error_callback(self._on_error_event)

        # 不在这里连接 WebSocket，改为延迟连接（有 KOL 账户时才连接）
        logger.info(f"Gate 集成服务启动成功，测试网: {is_testnet}")

    async def stop(self):
        """停止 Gate 集成服务"""
        if not self.running:
            return

        self.running = False

        # 停止监控
        if self.monitor:
            await self.monitor.disconnect()

        # 取消任务
        for task in self._tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        self._tasks.clear()
        logger.info("Gate 集成服务已停止")

    async def add_kol_account(
        self,
        account_id: int,
        db_session
    ):
        """添加 KOL 账户监控

        Args:
            account_id: 账户 ID
            db_session: 数据库会话
        """
        if not self.monitor:
            raise RuntimeError("Gate 集成未启动")

        # 从数据库获取账户信息
        account = db_session.query(GateKolAccount).filter(
            GateKolAccount.id == account_id
        ).first()

        if not account:
            raise ValueError(f"账户不存在: {account_id}")

        if not account.is_active:
            raise ValueError(f"账户未启用: {account_id}")

        # 解密 API 凭证
        api_key = encryption_service.decrypt_if_needed(account.api_key)
        api_secret = encryption_service.decrypt_if_needed(account.api_secret)

        # 获取用户 ID（如果有）
        user_id = str(account.user_id) if account.user_id else ""

        # 添加监控
        await self.monitor.add_kol_account(
            account_id=account_id,
            api_key=api_key,
            api_secret=api_secret,
            user_id=user_id
        )

        # 初始化 KOL 追踪
        await self._initialize_kol_tracking(account_id, account.user_id)

        logger.info(f"添加 Gate KOL 账户监控: {account_id}")

        # 如果 WebSocket 未连接，连接它
        if self.monitor and not self.monitor.running:
            try:
                await self.monitor.connect()
                logger.info("Gate WebSocket 已连接")
            except Exception as e:
                logger.warning(f"Gate WebSocket 连接失败: {e}")

    async def remove_kol_account(self, account_id: int):
        """移除 KOL 账户监控"""
        if not self.monitor:
            return

        # 获取当前账户数量
        account_count_before = len(self.monitor._kol_accounts) if self.monitor._kol_accounts else 0

        await self.monitor.remove_kol_account(account_id)
        logger.info(f"移除 Gate KOL 账户监控: {account_id}")

        # 如果没有账户了，断开连接
        if account_count_before == 1:  # 刚移除了最后一个账户
            if self.monitor and self.monitor.running:
                try:
                    await self.monitor.disconnect()
                    logger.info("Gate WebSocket 已断开（无监控账户）")
                except Exception as e:
                    logger.warning(f"Gate WebSocket 断开失败: {e}")

    async def _initialize_kol_tracking(
        self,
        kol_account_id: int,
        user_id: int
    ):
        """初始化 KOL 追踪

        在 kol_tracker 中注册 Gate KOL
        """
        if not self.kol_tracker:
            return

        # 尝试获取初始持仓
        try:
            # 这里可以调用 trading_service 获取初始持仓
            # 由于 Gate 需要认证，暂时跳过
            pass
        except Exception as e:
            logger.warning(f"获取初始持仓失败: {e}")

        logger.info(f"Gate KOL {kol_account_id} 追踪初始化完成")

    async def _get_config_ids_for_kol(self, wallet: str) -> tuple[set, str]:
        """获取 KOL 的跟单配置 ID 和 KOL 名称

        Args:
            wallet: KOL 标识 (gate_kol_{id})

        Returns:
            (config_ids, kol_name): 配置ID集合和KOL名称
        """
        # 检查缓存（带过期检查）
        if wallet in self._config_ids_cache:
            config_ids, kol_name, timestamp = self._config_ids_cache[wallet]
            if not self._is_cache_expired(timestamp):
                return config_ids, kol_name
            else:
                # 缓存过期，删除
                del self._config_ids_cache[wallet]

        # 从 wallet 提取 kol_account_id
        # wallet 格式: gate_kol_{id}
        try:
            small_account_id = int(wallet.replace("gate_kol_", ""))
        except ValueError:
            logger.error(f"无效的 wallet 格式: {wallet}")
            return set(), None

        # 从数据库查询
        try:
            from app.services.hyperliquid.copy_trade.models import TradeSource

            with SessionLocal() as db:
                # 查询小号账户，获取绑定的 KOL ID
                kol_account = db.query(GateKolAccount).filter(
                    GateKolAccount.id == small_account_id
                ).first()
                
                kol_name = None
                
                if kol_account:
                    # 获取绑定的 KOL ID (leader_id)
                    kol_id = kol_account.kol_account_id
                    
                    # 如果绑定了 KOL，查询 KOL 名称
                    if kol_id:
                        kol_data = db.query(GatePortfolioData).filter(
                            GatePortfolioData.portfolio_id == kol_id
                        ).first()
                        if kol_data:
                            kol_name = kol_data.nickname
                        else:
                            # KOL 不存在，使用默认名称
                            kol_name = f"KOL {kol_id}"
                
                # 查询跟随该小号的活跃配置 (使用新的统一字段 kol_account_id)
                configs = db.query(HLCopyConfig).filter(
                    HLCopyConfig.source_platform == TradeSource.GATE.value,
                    HLCopyConfig.kol_account_id == small_account_id,
                    HLCopyConfig.status == CopyStatus.ACTIVE
                ).all()

                config_ids = {config.id for config in configs}
                self._config_ids_cache[wallet] = (config_ids, kol_name, time.time())
                return config_ids, kol_name

        except Exception as e:
            logger.exception(f"查询 Gate 跟单配置失败: {e}")
            return set(), None

    async def _on_trade_event(self, event: GateTradeEvent):
        """处理交易事件"""
        try:
            # 延迟导入避免循环依赖
            from app.services.gate.gate_trade_parser import GateRawTrade

            # 转换为原始交易格式
            # 注意：Gate API 的 futures.trades 不返回 order_id，使用空字符串
            raw_trade = GateRawTrade(
                id=event.id,
                time=event.time,
                contract=event.contract,
                size=event.size,
                price=event.price,
                side=event.side,
                user_id=event.user_id,
                order_id=""  # Gate API 不提供此字段
            )

            # 查找 KOL ID
            kol_account_id = self._find_kol_by_user(event.user_id)
            if not kol_account_id:
                logger.debug(f"未知用户的交易事件: {event.user_id}")
                return

            # 解析为 KolTrade
            kol_trade = self.parser.parse_trade_to_kol_trade(raw_trade, kol_account_id)
            if not kol_trade:
                return

            # 获取该 KOL 的跟单配置和 KOL 名称
            wallet = kol_trade.wallet
            config_ids, kol_name = await self._get_config_ids_for_kol(wallet)

            if not config_ids:
                logger.debug(
                    f"无 Gate 跟单配置，跳过交易: kol={wallet}, "
                    f"coin={kol_trade.coin}"
                )
                return

            # 设置 KOL 名称（用于交易记录显示）
            if kol_name:
                kol_trade.kol_name = kol_name

            # 记录到追踪器
            if self.kol_tracker:
                await self.kol_tracker.process_trade(kol_trade)

            # 发送到 SignalRouter
            result = await self._signal_router.process_trade(kol_trade, config_ids)

            if result["success"]:
                logger.debug(
                    f"Gate 信号已发送: kol={wallet}, "
                    f"coin={kol_trade.coin}, configs={len(config_ids)}"
                )
            else:
                logger.warning(
                    f"Gate 信号发送失败: kol={wallet}, "
                    f"error={result.get('error')}"
                )

            # 记录成功
            await self.circuit_breaker.record_success()

        except Exception as e:
            logger.exception(f"处理 Gate 交易事件错误: {e}")
            await self.circuit_breaker.record_failure(str(e))

    async def _on_position_event(self, event: GatePositionEvent):
        """处理持仓事件"""
        try:
            # 延迟导入避免循环依赖
            from app.services.gate.gate_trade_parser import GateRawPosition

            # 转换为原始持仓格式
            raw_position = GateRawPosition(
                time=event.time,
                contract=event.contract,
                size=event.size,
                entry_price=event.entry_price,
                mark_price=event.mark_price,
                leverage=event.leverage,
                pnl=event.pnl
            )

            # 查找 KOL ID
            kol_account_id = self._find_kol_by_user(event.user_id)
            if not kol_account_id:
                logger.debug(f"未知用户的持仓事件: {event.user_id}")
                return

            # 解析为持仓快照
            snapshot = self.parser.parse_position_to_snapshot(
                raw_position,
                kol_id=kol_account_id
            )

            if not snapshot:
                return

            # 记录到追踪器
            if self.kol_tracker:
                from app.services.hyperliquid.copy_trade.models import TradeSource

                symbol = snapshot.get("symbol")
                if symbol:
                    self.kol_tracker.update_position(
                        kol_id=kol_account_id,
                        symbol=symbol,
                        size=snapshot.get("size", 0),
                        side=snapshot.get("side", "flat"),
                        entry_price=snapshot.get("entry_price", Decimal("0")),
                        mark_price=snapshot.get("mark_price", Decimal("0")),
                        source=TradeSource.GATE
                    )

            logger.debug(
                f"Gate 持仓更新: {event.contract} "
                f"size={event.size} pnl={event.pnl}"
            )

        except Exception as e:
            logger.exception(f"处理 Gate 持仓事件错误: {e}")

    async def _on_error_event(self, error_type: str, error: Exception):
        """处理错误事件"""
        logger.error(f"Gate 错误 ({error_type}): {error}", exception=error)

        # 可以在这里更新账户的错误状态

    def _find_kol_by_user(self, user_id: str) -> Optional[int]:
        """根据用户 ID 查找 KOL 账户 ID"""
        if not self.monitor:
            return None

        for account_id, uid in self.monitor._kol_users.items():
            if str(uid) == str(user_id):
                return account_id

        return None

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        stats = {
            "running": self.running,
            "is_testnet": self._is_testnet,
            "circuit_breaker": self.circuit_breaker.get_stats()
        }

        if self.monitor:
            stats["monitor"] = self.monitor.get_stats()

        return stats


# 单例
_gate_integration: Optional[GateIntegration] = None


def get_gate_integration() -> GateIntegration:
    """获取 GateIntegration 单例"""
    global _gate_integration
    if _gate_integration is None:
        _gate_integration = GateIntegration()
    return _gate_integration


async def start_gate_integration(
    is_testnet: bool = False,
    kol_tracker = None
) -> GateIntegration:
    """启动 Gate 集成服务"""
    integration = get_gate_integration()
    await integration.start(is_testnet=is_testnet, kol_tracker=kol_tracker)
    return integration


async def stop_gate_integration():
    """停止 Gate 集成服务"""
    global _gate_integration
    if _gate_integration:
        await _gate_integration.stop()
        _gate_integration = None
