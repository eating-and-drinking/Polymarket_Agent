"""Follow 系统 - 主控制器"""
import asyncio
import time
from typing import Dict, List, Set, Optional, Any
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.utils.logger import setup_logger
from app.core.database import AsyncSessionLocal
from decimal import Decimal

from app.models.hyperliquid_models import (
    CopyExecutionMode,
    HLCopyConfig,
    HLCopyPosition,
    HLUser,
    HLUserWallet,
    CopyStatus,
    CopyPauseReason,
    get_copy_pause_reason_key,
)
from app.models.risk_config import AccountRiskConfig
from app.core.redis_client import redis_client
from app.services.hyperliquid.copy_trade.models import (
    KolTrade, FollowConfig, CopyMode, MarginMode
)
from app.services.hyperliquid.copy_trade.trades_monitor import get_trades_monitor
from app.services.hyperliquid.copy_trade.kol_trade_filter import get_kol_trade_filter
from app.services.hyperliquid.copy_trade.signal_processor import get_signal_processor
from app.services.hyperliquid.copy_trade.signal_router import get_signal_router
from app.services.hyperliquid.copy_trade.trade_executor import get_trade_executor
from app.services.hyperliquid.copy_trade.binance_integration import get_binance_integration
from app.services.gate.gate_integration import get_gate_integration
from app.services.hyperliquid.copy_trade.optimized_kol_tracker import get_optimized_kol_tracker
from app.services.hyperliquid.copy_trade.async_message_queue import AsyncMessageQueue
from app.services.hyperliquid.trading.calibration_service import get_calibration_service

logger = setup_logger(__name__)


class FollowMaster:
    """Follow 系统 - 主控制器"""
    
    def __init__(self):
        # 核心组件
        self._trades_monitor = get_trades_monitor()
        self._kol_filter = get_kol_trade_filter()
        self._signal_processor = get_signal_processor()
        self._signal_router = get_signal_router()
        self._trade_executor = get_trade_executor()
        self._kol_tracker = get_optimized_kol_tracker()
        self._calibration_service = get_calibration_service()
        self._binance_integration = get_binance_integration()
        self._gate_integration = get_gate_integration()
        
        # 消息队列（解耦 WebSocket 接收和业务处理）
        self._trade_queue = AsyncMessageQueue(
            handler=self._process_trade_from_queue,
            queue_size=10000,
            worker_count=10,
            name="TradeQueue"
        )
        
        self._kol_trade_queue = AsyncMessageQueue(
            handler=self._process_kol_trade_from_queue,
            queue_size=5000,
            worker_count=5,
            name="KolTradeQueue"
        )
        
        # 状态
        self._is_running = False
        self._start_time: Optional[float] = None
        self._lock = asyncio.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # TODO (stale-open 对账):
        # 当 HL 交易所侧发生非系统内平仓（手动平仓、强平、跨账户对冲等）时，
        # 本地数据库中对应的 HLOrder/HLCopyPosition 仍为 open 状态，
        # TradesMonitor 无法感知这种业务层不一致。
        # 需要补充定期对账任务 _stale_open_reconciliation_loop：
        #   1. 定期调用 HL /info 或 /accountSummary 获取各 subAccount 实际持仓
        #   2. 与本地 HLOrder/HLCopyPosition (status=open) 比对
        #   3. 发现交易所已无仓位但本地仍为 open 时：
        #      - 触发追平（反向开仓覆盖）
        #      - 或将本地记录标记为 stale/closed，避免继续下反向跟单订单
        # 参考: trades_monitor.py TradesMonitor 类文档中的 stale-open 说明。

        # 聚合刷新任务
        self._aggregation_task: Optional[asyncio.Task] = None
        
        # 统计
        self._total_kol_trades = 0
        self._total_orders_executed = 0
        self._total_orders_failed = 0

    def _format_trade_context(self, kol_trade: Optional[KolTrade]) -> str:
        """格式化 KOL 交易上下文，方便失败日志快速定位。"""
        if not kol_trade:
            return "trade=unknown"

        direction = "buy" if kol_trade.is_buyer else "sell"
        source = getattr(kol_trade, "source", "unknown") or "unknown"
        parts = [
            f"source={source}",
            f"kol={kol_trade.wallet}",
            f"coin={kol_trade.coin}",
            f"direction={direction}",
            f"value={kol_trade.value:.2f}",
            f"tid={kol_trade.tid}",
        ]

        if getattr(kol_trade, "binance_account_id", None):
            parts.append(f"kol_account_id={kol_trade.binance_account_id}")
        if getattr(kol_trade, "binance_order_id", None):
            parts.append(f"kol_order_id={kol_trade.binance_order_id}")

        return ", ".join(parts)

    def _log_copy_trade_failure(self, result, kol_trade: Optional[KolTrade], label: str = "跟单失败"):
        """统一打印跟单失败日志，补充 config/user/KOL 等关键定位信息。"""
        config = self._signal_processor.get_config(result.config_id)
        trade_context = self._format_trade_context(kol_trade)

        parts = [label, f"config_id={result.config_id}", f"user_id={result.user_id}"]

        if config:
            parts.extend([
                f"source_platform={config.source_platform}",
                f"config_kol={config.kol_wallet}",
            ])
            if getattr(config, "kol_account_id", 0):
                parts.append(f"config_kol_account_id={config.kol_account_id}")
            if getattr(config, "symbol", ""):
                parts.append(f"config_symbol={config.symbol}")
        else:
            parts.append("config_missing_in_signal_processor=true")

        parts.extend([
            trade_context,
            f"error={result.error_message or 'unknown'}",
        ])

        logger.warning(", ".join(parts))
    
    async def start(self):
        """启动 Follow 系统"""
        async with self._lock:
            if self._is_running:
                logger.warning("Follow 系统已在运行中")
                return

            self._loop = asyncio.get_running_loop()

            # 1. 从数据库加载活跃配置
            await self._load_active_configs()

            # 2. 启动消息队列
            await self._trade_queue.start()
            await self._kol_trade_queue.start()

            # 3. 设置回调链
            self._setup_callbacks()

            # 4. 启动币安监控集成（必须在 TradesMonitor 之前启动）
            try:
                await self._binance_integration.start()
            except Exception as e:
                logger.warning(f"币安监控集成启动失败: {e}，将继续启动其他服务")

            # 5. 启动 Gate 监控集成
            try:
                await self._gate_integration.start(kol_tracker=self._kol_tracker)
            except Exception as e:
                logger.warning(f"Gate 监控集成启动失败: {e}，将继续启动其他服务")

            # 6. 启动 TradesMonitor
            await self._trades_monitor.start()

            # 6. 启动校准服务
            await self._calibration_service.start()

            # 7. 启动聚合刷新任务
            self._aggregation_task = asyncio.create_task(self._aggregation_flush_loop())

            self._is_running = True
            self._start_time = time.time()

            # 精简启动日志
            logger.info(f"Follow 系统启动: {self._kol_filter.get_kol_count()} KOL, {len(self._signal_processor._configs)} 配置")
    
    async def stop(self):
        """停止 Follow 系统"""
        async with self._lock:
            if not self._is_running:
                return

            logger.debug("停止 Follow 系统...")

            # 停止聚合刷新任务
            if self._aggregation_task:
                self._aggregation_task.cancel()
                try:
                    await self._aggregation_task
                except asyncio.CancelledError:
                    pass

            # 停止校准服务
            await self._calibration_service.stop()

            # 停止 TradesMonitor
            await self._trades_monitor.stop()

            # 停止币安监控集成
            await self._binance_integration.stop()

            # 停止 Gate 监控集成
            await self._gate_integration.stop()

            # 停止消息队列（等待队列清空）
            await self._kol_trade_queue.stop()
            await self._trade_queue.stop()

            # 清理
            self._kol_filter.clear()
            self._signal_processor.clear()

            self._is_running = False
            self._loop = None

            logger.info("Follow 系统已停止")
    
    async def add_config(self, config_id: int) -> bool:
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyConfig)
                    .options(selectinload(HLCopyConfig.wallet))
                    .where(HLCopyConfig.id == config_id)
                )
                db_config = result.scalar_one_or_none()

                if not db_config:
                    logger.error(f"配置不存在: {config_id}")
                    return False

                # 获取用户信息
                result = await db.execute(
                    select(HLUser).where(HLUser.id == db_config.user_id)
                )
                user = result.scalar_one_or_none()
                if not user:
                    logger.error(f"用户不存在: {db_config.user_id}")
                    return False

                # 获取用户风控配置
                result = await db.execute(
                    select(AccountRiskConfig).where(AccountRiskConfig.user_id == db_config.user_id)
                )
                risk_config = result.scalar_one_or_none()

                # 创建 FollowConfig
                follow_config = self._create_follow_config(db_config, user, risk_config)

                # 只有 Hyperliquid 平台才需要初始化 KOL（查询余额）
                # Binance/Gate 的 KOL 初始化在 BinanceIntegration 中完成
                if follow_config.source_platform == "hyperliquid":
                    success = await self._kol_tracker.initialize_kol(
                        follow_config.kol_wallet,
                        force_refresh=True
                    )
                    if not success:
                        logger.warning(
                            f"KOL {follow_config.kol_wallet[:10]}... 初始化失败，"
                            f"可能影响定比跟单模式"
                        )

                # 添加到各组件
                self._kol_filter.add_kol(follow_config.kol_wallet, config_id)
                self._signal_processor.add_config(follow_config)
                # 只对 Hyperliquid 平台添加校准（其他平台没有 subAccounts 接口）
                if follow_config.source_platform == "hyperliquid":
                    self._calibration_service.add_wallet(follow_config.kol_wallet)

                # 使 Gate 配置缓存失效（如果有相关配置）
                if follow_config.source_platform == "gate":
                    if hasattr(self._gate_integration, '_invalidate_cache'):
                        self._gate_integration._invalidate_cache(follow_config.kol_wallet)

                # 更新数据库状态
                db_config.status = CopyStatus.ACTIVE
                db_config.started_at = datetime.now()
                await db.commit()

                await redis_client.delete(get_copy_pause_reason_key(config_id))

                logger.info(f"添加配置: config_id={config_id}, kol={follow_config.kol_wallet[:10]}...")
                return True

        except Exception as e:
            logger.exception(f"添加配置失败: {e}")
            return False
    
    async def remove_config(
        self,
        config_id: int,
        new_status: CopyStatus = CopyStatus.STOPPED,
        pause_reason: Optional[CopyPauseReason] = None
    ) -> bool:
        try:
            # 先从数据库获取配置信息（用于后续清理）
            db_config = None
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyConfig).where(HLCopyConfig.id == config_id)
                )
                db_config = result.scalar_one_or_none()

            if not db_config:
                logger.warning(f"配置不存在: config_id={config_id}")
                # 即使数据库没有，也要清理内存
                self._signal_processor.remove_config(config_id)
                return False

            # 使用事务更新数据库，确保原子性
            async with AsyncSessionLocal() as db:
                try:
                    result = await db.execute(
                        select(HLCopyConfig).where(HLCopyConfig.id == config_id)
                    )
                    db_config = result.scalar_one_or_none()

                    if db_config:
                        db_config.status = new_status
                        if new_status == CopyStatus.STOPPED:
                            db_config.stopped_at = datetime.now()
                        await db.commit()
                    else:
                        await db.rollback()
                        raise ValueError(f"配置不存在: config_id={config_id}")
                except Exception as e:
                    await db.rollback()
                    raise

            # 停止跟单时平仓 HL Agent 持仓
            if new_status == CopyStatus.STOPPED and db_config:
                if getattr(db_config, 'execution_mode', '') == CopyExecutionMode.HYPERLIQUID_AGENT.value:
                    await self._close_hl_agent_positions(db_config)

            # 数据库更新成功后，再清理内存
            config = self._signal_processor.get_config(config_id)
            if config:
                self._kol_filter.remove_kol(config.kol_wallet, config_id)
                self._signal_processor.remove_config(config_id)
                self._calibration_service.remove_wallet(config.kol_wallet)

                # 使 Gate 配置缓存失效
                if config.source_platform == "gate":
                    if hasattr(self._gate_integration, '_invalidate_cache'):
                        self._gate_integration._invalidate_cache(config.kol_wallet)

            if new_status == CopyStatus.PAUSED and pause_reason is not None:
                await redis_client.set(
                    get_copy_pause_reason_key(config_id),
                    pause_reason.value
                )
            else:
                await redis_client.delete(get_copy_pause_reason_key(config_id))

            status_name = "暂停" if new_status == CopyStatus.PAUSED else "停止"
            logger.info(f"{status_name}配置: config_id={config_id}")
            return True

        except Exception as e:
            logger.exception(f"移除配置失败: {e}")
            return False
    
    async def _close_hl_agent_positions(self, config: HLCopyConfig):
        """停止 HL Agent 跟单时，市价平掉所有链上持仓"""
        from sqlalchemy.orm import selectinload
        from app.services.hyperliquid.copy_trade.signal_processor import binance_symbol_to_hl_coin

        try:
            async with AsyncSessionLocal() as db:
                # 1. 查询钱包
                wallet = (await db.execute(
                    select(HLUserWallet)
                    .options(selectinload(HLUserWallet.auth_status))
                    .where(
                        HLUserWallet.id == config.funding_wallet_id,
                        HLUserWallet.is_active.is_(True),
                    )
                )).scalar_one_or_none()
                if not wallet:
                    logger.warning(f"[HL Agent] 平仓跳过: 钱包不可用 config={config.id}")
                    return

                # 2. 查询所有 open 持仓
                positions = (await db.execute(
                    select(HLCopyPosition).where(
                        HLCopyPosition.config_id == config.id,
                        HLCopyPosition.status == "open",
                    )
                )).scalars().all()
                if not positions:
                    return

                # 3. 逐个平仓（先取消 TP/SL，再平仓）
                order_service = self._trade_executor._get_hl_order_service()
                for pos in positions:
                    try:
                        coin = binance_symbol_to_hl_coin(pos.symbol)
                        # 先取消 TP/SL 触发单
                        await self._trade_executor._cancel_hl_tp_sl_orders(
                            position=pos, order_service=order_service,
                            wallet=wallet, coin=coin, db=db,
                        )
                        close_side = "sell" if pos.side == "LONG" else "buy"
                        result = await order_service.place_order(
                            wallet=wallet, coin=coin, side=close_side,
                            size=Decimal(str(pos.total_size)),
                            reduce_only=True,
                        )
                        if result.success:
                            pos.status = "closed"
                            pos.closed_at = datetime.now()
                            logger.info(f"[HL Agent] 自动平仓成功: {pos.symbol} size={pos.total_size}")
                        else:
                            logger.warning(f"[HL Agent] 自动平仓失败: {pos.symbol} error={result.error}")
                    except Exception as e:
                        logger.warning(f"[HL Agent] 自动平仓异常: {pos.symbol} {e}")

                await db.commit()

        except Exception as e:
            logger.exception(f"[HL Agent] 平仓流程异常: config={config.id} {e}")

    async def pause_config(self, config_id: int) -> bool:
        return await self.remove_config(
            config_id,
            CopyStatus.PAUSED,
            CopyPauseReason.USER_PAUSED
        )

    async def update_config(self, config_id: int) -> bool:
        """更新跟单配置（从数据库重新加载）"""
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyConfig)
                    .options(selectinload(HLCopyConfig.wallet))
                    .where(
                        HLCopyConfig.id == config_id,
                        HLCopyConfig.status == CopyStatus.ACTIVE.value
                    )
                )
                db_config = result.scalar_one_or_none()

                if not db_config:
                    logger.warning(f"配置不存在或未激活: config_id={config_id}")
                    return False

                # 获取用户
                result = await db.execute(
                    select(HLUser).where(HLUser.id == db_config.user_id)
                )
                user = result.scalar_one_or_none()
                if not user:
                    logger.warning(f"用户不存在: user_id={db_config.user_id}")
                    return False

                # 创建 FollowConfig
                follow_config = self._create_follow_config(db_config, user)

                # 更新 SignalProcessor 缓存
                self._signal_processor.update_config(follow_config)

                logger.info(f"已更新跟单配置: config_id={config_id}")
                return True
        except Exception as e:
            logger.exception(f"更新跟单配置失败: {e}")
            return False

    async def stop_config(self, config_id: int) -> bool:
        return await self.remove_config(config_id, CopyStatus.STOPPED)
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        uptime = time.time() - self._start_time if self._start_time else 0

        return {
            "is_running": self._is_running,
            "uptime_seconds": uptime,
            "total_kol_trades": self._total_kol_trades,
            "total_orders_executed": self._total_orders_executed,
            "total_orders_failed": self._total_orders_failed,
            "trades_monitor": self._trades_monitor.get_stats(),
            "kol_filter": self._kol_filter.get_stats(),
            "signal_processor": self._signal_processor.get_stats(),
            "signal_router": self._signal_router.get_stats(),
            "trade_executor": self._trade_executor.get_stats(),
            "kol_tracker": self._kol_tracker.get_stats(),
            "calibration": self._calibration_service.get_stats(),
            "trade_queue": self._trade_queue.get_stats(),
            "kol_trade_queue": self._kol_trade_queue.get_stats(),
            "binance_integration": self._binance_integration.get_stats(),
        }
    
    def health_check(self) -> Dict[str, Any]:
        """健康检查"""
        monitor_stats = self._trades_monitor.get_stats()
        
        is_healthy = (
            self._is_running and
            monitor_stats.get("is_connected", False)
        )
        
        # 检查最近是否有交易
        last_trade_time = monitor_stats.get("last_trade_time", 0)
        trade_age = time.time() - last_trade_time if last_trade_time > 0 else float('inf')
        
        return {
            "healthy": is_healthy,
            "is_running": self._is_running,
            "websocket_connected": monitor_stats.get("is_connected", False),
            "last_trade_age_seconds": trade_age,
            "kol_count": self._kol_filter.get_kol_count(),
            "config_count": len(self._signal_processor._configs),
        }
    
    async def _load_active_configs(self):
        """从数据库加载活跃配置"""
        try:
            async with AsyncSessionLocal() as db:
                # 查询所有活跃配置 (包含用户信息，使用 JOIN 避免 N+1 查询)
                result = await db.execute(
                    select(HLCopyConfig)
                    .options(selectinload(HLCopyConfig.wallet))
                    .where(HLCopyConfig.status == CopyStatus.ACTIVE)
                )
                configs = result.scalars().all()

                logger.info(f"加载 {len(configs)} 个活跃配置")

                if not configs:
                    return

                # 批量查询所有用户信息 (修复 N+1 查询)
                user_ids = [config.user_id for config in configs]
                result = await db.execute(
                    select(HLUser).where(HLUser.id.in_(user_ids))
                )
                users = result.scalars().all()
                users_map = {user.id: user for user in users}

                # 批量查询用户风控配置
                result = await db.execute(
                    select(AccountRiskConfig).where(AccountRiskConfig.user_id.in_(user_ids))
                )
                risk_configs = result.scalars().all()
                risk_configs_map = {rc.user_id: rc for rc in risk_configs}

                # 收集所有 KOL 钱包
                kol_wallets = set()

                for db_config in configs:
                    # 从批量查询结果中获取用户信息
                    user = users_map.get(db_config.user_id)
                    if not user:
                        logger.warning(f"用户不存在: {db_config.user_id}")
                        continue

                    # 获取用户风控配置
                    risk_config = risk_configs_map.get(db_config.user_id)

                    # 创建 FollowConfig
                    follow_config = self._create_follow_config(db_config, user, risk_config)

                    # 添加到各组件
                    self._kol_filter.add_kol(follow_config.kol_wallet, db_config.id)
                    self._signal_processor.add_config(follow_config)
                    # 只对 Hyperliquid 平台添加校准（其他平台没有 subAccounts 接口）
                    if follow_config.source_platform == "hyperliquid":
                        self._calibration_service.add_wallet(follow_config.kol_wallet)

                    # 只收集 Hyperliquid 平台的 KOL（需要查询余额）
                    # Binance/Gate 的 KOL 余额由 BinanceIntegration 初始化
                    if follow_config.source_platform == "hyperliquid":
                        kol_wallets.add(follow_config.kol_wallet)

            # 初始化 Hyperliquid KOL（查询余额）- 并发执行
            if kol_wallets:
                logger.info(f"并发初始化 {len(kol_wallets)} 个 Hyperliquid KOL...")
                # 使用 gather 并发初始化，错误不会影响整体
                results = await asyncio.gather(
                    *[self._kol_tracker.initialize_kol(w) for w in kol_wallets],
                    return_exceptions=True
                )
                # 统计初始化结果
                success_count = sum(1 for r in results if r is True)
                failed_count = len(results) - success_count
                if failed_count > 0:
                    logger.warning(f"KOL 初始化完成: {success_count} 成功, {failed_count} 失败")

        except Exception as e:
            logger.exception(f"加载配置失败: {e}")
    
    def _create_follow_config(self, db_config: HLCopyConfig, user: HLUser, risk_config: AccountRiskConfig = None) -> FollowConfig:
        """从数据库模型创建 FollowConfig"""
        # 获取 KOL 钱包地址
        # 根据 source_platform 确定 KOL 标识格式
        source_platform = getattr(db_config, 'source_platform', 'hyperliquid') or 'hyperliquid'
        kol_account_id = getattr(db_config, 'kol_account_id', None)

        if source_platform == 'binance' and kol_account_id:
            # 币安小号：使用 kol_{id} 格式
            kol_wallet = f"kol_{kol_account_id}"
        elif source_platform == 'gate' and kol_account_id:
            # Gate 小号：使用 gate_kol_{id} 格式
            kol_wallet = f"gate_kol_{kol_account_id}"
        else:
            # Hyperliquid：使用钱包地址
            kol_wallet = db_config.wallet.address if db_config.wallet else ""

        # 获取全局代币白名单/黑名单（优先级高于 KOL 单独设置）
        global_allowed = getattr(risk_config, 'allowed_tokens', []) or [] if risk_config else []
        global_blocked = getattr(risk_config, 'blocked_tokens', []) or [] if risk_config else []

        # 如果设置了全局白名单/黑名单，则使用全局设置；否则使用 KOL 单独设置
        if global_allowed:
            allowed_symbols = global_allowed
        else:
            allowed_symbols = getattr(db_config, 'allowed_symbols', []) or []

        if global_blocked:
            blocked_symbols = global_blocked
        else:
            blocked_symbols = getattr(db_config, 'blocked_symbols', []) or []

        # 解析跟单模式
        copy_mode = db_config.copy_mode or "ratio"
        try:
            copy_mode = CopyMode(copy_mode)
        except ValueError:
            copy_mode = CopyMode.RATIO

        # 解析保证金模式
        margin_mode = getattr(db_config, 'margin_mode', 'follow') or 'follow'
        try:
            margin_mode = MarginMode(margin_mode)
        except ValueError:
            margin_mode = MarginMode.FOLLOW
        
        return FollowConfig(
            config_id=db_config.id,
            user_id=db_config.user_id,
            kol_wallet=kol_wallet.lower(),
            source_platform=getattr(db_config, 'source_platform', 'hyperliquid') or 'hyperliquid',
            kol_account_id=kol_account_id or 0,
            kol_id=getattr(db_config, 'kol_id', '') or '',
            copy_mode=copy_mode,
            copy_ratio=db_config.copy_ratio or 1.0,
            fixed_amount=getattr(db_config, 'fixed_amount', 100.0) or 100.0,
            max_position=getattr(db_config, 'max_position_size', 10000.0) or 10000.0,
            min_position=getattr(db_config, 'min_position_size', 5.0) or 5.0,
            max_leverage=getattr(db_config, 'max_leverage', 50) or 50,
            margin_mode=margin_mode,
            custom_margin_type=getattr(db_config, 'custom_margin_type', 'cross') or 'cross',
            copy_long=getattr(db_config, 'copy_long', True) if getattr(db_config, 'copy_long', None) is not None else True,
            copy_short=getattr(db_config, 'copy_short', True) if getattr(db_config, 'copy_short', None) is not None else True,
            coin_whitelist=allowed_symbols,
            coin_blacklist=blocked_symbols,
            is_demo=user.is_demo,
            execution_mode=getattr(db_config, 'execution_mode', CopyExecutionMode.BINANCE.value) or CopyExecutionMode.BINANCE.value,
            binance_api_key=user.binance_api_key,
            binance_api_secret=user.binance_api_secret,
        )
    
    def _setup_callbacks(self):
        """设置回调链"""
        # TradesMonitor -> TradeQueue (异步队列)
        self._trades_monitor.add_callback(self._on_trade_received)

        # KolTradeFilter -> KolTradeQueue (异步队列)
        self._kol_filter.add_callback(self._on_kol_trade_detected_sync)

        # 设置币安信号处理器
        self._signal_router.add_handler("binance", self._on_binance_trade)

        # 设置 Gate 信号处理器
        self._signal_router.add_handler("gate", self._on_gate_trade)
    
    async def _on_trade_received(self, trade: Dict[str, Any]):
        """处理接收到的 trade（放入队列）"""
        await self._trade_queue.put(trade)

    async def _on_binance_trade(self, kol_trade: KolTrade, config_ids: Set[int]):
        """处理币安 KOL 交易"""
        self._total_kol_trades += 1

        # 处理信号
        trade_params_list = await self._signal_processor.process_signal(
            kol_trade=kol_trade,
            config_ids=config_ids
        )

        if not trade_params_list:
            direction = "买入" if kol_trade.is_buyer else "卖出"
            logger.debug(f"币安 KOL {kol_trade.wallet} {direction} {kol_trade.coin} ${kol_trade.value:.2f} (无跟单)")
            return

        # 执行交易
        results = await self._trade_executor.execute_batch(trade_params_list)

        # 统计
        for result in results:
            if result.success:
                self._total_orders_executed += 1
            else:
                self._total_orders_failed += 1
                self._log_copy_trade_failure(result, kol_trade, label="币安跟单失败")

    async def _on_gate_trade(self, kol_trade: KolTrade, config_ids: Set[int]):
        """处理 Gate KOL 交易"""
        self._total_kol_trades += 1

        # 处理信号
        trade_params_list = await self._signal_processor.process_signal(
            kol_trade=kol_trade,
            config_ids=config_ids
        )

        if not trade_params_list:
            direction = "买入" if kol_trade.is_buyer else "卖出"
            logger.debug(f"Gate KOL {kol_trade.wallet} {direction} {kol_trade.coin} ${kol_trade.value:.2f} (无跟单)")
            return

        # 执行交易
        results = await self._trade_executor.execute_batch(trade_params_list)

        # 统计
        for result in results:
            if result.success:
                self._total_orders_executed += 1
            else:
                self._total_orders_failed += 1
                self._log_copy_trade_failure(result, kol_trade, label="Gate 跟单失败")

    async def _process_trade_from_queue(self, trade: Dict[str, Any]):
        """从队列中处理 trade"""
        await self._kol_filter.process_trade(trade)
    
    def _on_kol_trade_detected_sync(self, kol_trade: KolTrade, config_ids: Set[int]):
        """同步回调：将 KOL 交易放入队列

        注意：此方法在同步上下文中调用（如 WebSocket 回调）
        使用 asyncio.run_coroutine_threadsafe 确保任务被正确调度
        """
        coro = self._kol_trade_queue.put((kol_trade, config_ids))
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            if self._loop and self._loop.is_running():
                future = asyncio.run_coroutine_threadsafe(coro, self._loop)
                try:
                    future.result(timeout=5)
                except Exception as e:
                    logger.exception(f"同步放入队列失败: {e}")
            else:
                coro.close()
                logger.warning("KOL 交易入队失败: Follow 主事件循环未运行")
    
    async def _process_kol_trade_from_queue(self, data: tuple):
        """从队列中处理 KOL 交易 - 放入聚合缓存"""
        kol_trade, config_ids = data
        # 放入聚合缓存，由 _aggregation_flush_loop 统一处理
        await self._kol_filter.add_to_aggregation(kol_trade)
    
    async def _on_kol_trade_detected(self, kol_trade: KolTrade, config_ids: Set[int]):
        """处理检测到的 KOL 交易"""
        self._total_kol_trades += 1
        
        # 处理信号
        trade_params_list = await self._signal_processor.process_signal(
            kol_trade=kol_trade,
            config_ids=config_ids
        )
        
        if not trade_params_list:
            # 无跟单（被过滤）- 只在 debug 级别记录
            direction = "买入" if kol_trade.is_buyer else "卖出"
            logger.debug(f"KOL {kol_trade.wallet[:8]}... {direction} {kol_trade.coin} ${kol_trade.value:.2f} (无跟单)")
            return
        
        # 执行交易 - 日志由 trade_executor 打印
        results = await self._trade_executor.execute_batch(trade_params_list)
        
        # 统计
        for result in results:
            if result.success:
                self._total_orders_executed += 1
            else:
                self._total_orders_failed += 1
                # 失败时打印错误
                self._log_copy_trade_failure(result, kol_trade)
    
    async def _aggregation_flush_loop(self):
        """聚合刷新循环"""
        while self._is_running:
            try:
                await asyncio.sleep(0.2)  # 200ms 检查一次
                
                # 检查并刷新过期的聚合
                aggregated_trades = await self._kol_filter.check_and_flush_aggregations()
                
                for agg_trade in aggregated_trades:
                    # 如果聚合了多笔交易，打印日志
                    if agg_trade.trade_count > 1:
                        logger.debug(
                            f"聚合 {agg_trade.trade_count} 笔交易: "
                            f"{agg_trade.wallet[:8]}... {agg_trade.coin} "
                            f"{'买' if agg_trade.is_buyer else '卖'} "
                            f"{agg_trade.total_size:.4f}@{agg_trade.avg_price:.2f} "
                            f"=${agg_trade.total_value:.2f}"
                        )
                    
                    # 创建 KolTrade
                    kol_trade = KolTrade(
                        wallet=agg_trade.wallet,
                        coin=agg_trade.coin,
                        side=agg_trade.side,
                        size=agg_trade.total_size,
                        price=agg_trade.avg_price,
                        value=agg_trade.total_value,
                        tid=agg_trade.first_tid,
                        hash=agg_trade.hash,
                        time=agg_trade.first_time,
                        is_buyer=agg_trade.is_buyer,
                    )
                    
                    # 获取配置ID
                    config_ids = self._kol_filter.get_config_ids_for_kol(agg_trade.wallet)
                    
                    # 处理聚合后的交易
                    await self._on_kol_trade_detected(kol_trade, config_ids)
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"聚合刷新循环错误: {e}")


# 全局单例
_follow_master: Optional[FollowMaster] = None


def get_follow_master() -> FollowMaster:
    """获取 FollowMaster 单例"""
    global _follow_master
    if _follow_master is None:
        _follow_master = FollowMaster()
    return _follow_master
