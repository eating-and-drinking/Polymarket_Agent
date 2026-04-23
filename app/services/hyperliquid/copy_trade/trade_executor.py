"""Follow 系统 - 交易执行器"""
import asyncio
import time
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.logger import setup_logger
from app.utils.encryption import encryption_service
from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import (
    CopyExecutionMode,
    HLCopyConfig,
    HLCopyPosition,
    HLCopyTrade,
    HLUser,
    HLUserWallet,
    BinanceKolAccount,
    CopyStatus,
    CopyPauseReason,
    get_copy_pause_reason_key,
)
from app.core.redis_client import redis_client
from app.services.binance.trading_service import BinanceService, BinanceAPIError
from app.services.hyperliquid.copy_trade.models import TradeParams, TradeResult, TradeType
from app.services.hyperliquid.copy_trade.signal_processor import get_signal_processor, mark_invalid_symbol, binance_symbol_to_hl_coin
from app.services.hyperliquid.trading.order_service import HyperliquidOrderService, OrderResult
from app.services.unified import get_order_service
from app.services.hyperliquid.funding.access_service import CopyTradeAccessService
from app.services.hyperliquid.trading.binance_settings_cache import (
    get_binance_settings_cache,
    get_symbol_precision_cache
)
from app.services.hyperliquid.copy_trade.circuit_breaker import get_circuit_breaker
from app.services.hyperliquid.trading.statistics_service import StatisticsService
from app.core.binance_error_handler import classify_binance_error, BinanceErrorType, get_rate_limit_queue

logger = setup_logger(__name__)

# 最小下单金额 (USDT)
MIN_ORDER_VALUE = 20.0

# 并发限制
MAX_CONCURRENT_ORDERS = 10
PASSIVE_PAUSE_REASONS = {
    CopyPauseReason.LOW_BALANCE.value,
    CopyPauseReason.CIRCUIT_BREAKER.value,
}


class TradeExecutor:
    """交易执行器"""

    # 渐进式重构配置开关：是否使用 UnifiedOrderService
    # True: 使用新的 UnifiedOrderService (推荐)
    # False: 使用旧的 BinanceService (默认，保留兼容性)
    _use_order_service: bool = True

    def __init__(self):
        self._settings_cache = get_binance_settings_cache()
        self._precision_cache = get_symbol_precision_cache()
        self._circuit_breaker = get_circuit_breaker()
        self._statistics_service = StatisticsService()

        # 用户 BinanceService 缓存
        self._binance_services: Dict[int, BinanceService] = {}
        self._user_execution_locks: Dict[int, asyncio.Lock] = {}

        # HL Agent 下单服务（单例，不绑定用户）
        self._hl_order_service: Optional[HyperliquidOrderService] = None

        # 并发信号量
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_ORDERS)

        # 统计
        self._total_orders = 0
        self._successful_orders = 0
        self._failed_orders = 0
        self._total_execution_time_ms = 0

    @classmethod
    def enable_order_service(cls, enable: bool = True):
        """启用/禁用 UnifiedOrderService 下单路径

        渐进式重构支持：
        - enable=True: 使用新的 UnifiedOrderService（推荐，但需要完整测试）
        - enable=False: 使用旧的 BinanceService（默认，保留兼容性）

        Args:
            enable: 是否启用 UnifiedOrderService
        """
        cls._use_order_service = enable
        logger.info(f"TradeExecutor OrderService 模式: {'启用' if enable else '禁用'}")

    @staticmethod
    def _is_hl_agent_mode(config: HLCopyConfig) -> bool:
        """判断是否为 Hyperliquid Agent 执行模式"""
        return getattr(config, "execution_mode", CopyExecutionMode.BINANCE.value) == CopyExecutionMode.HYPERLIQUID_AGENT.value

    def _get_hl_order_service(self) -> HyperliquidOrderService:
        """获取 HyperliquidOrderService 单例"""
        if self._hl_order_service is None:
            self._hl_order_service = HyperliquidOrderService()
        return self._hl_order_service

    @staticmethod
    def _hl_order_result_to_dict(result: OrderResult, fallback_size: float = 0) -> Dict[str, Any]:
        """将 OrderResult 转换为 _save_trade_record / _update_position 期望的 dict 格式"""
        filled = float(result.filled_size) if result.filled_size else fallback_size
        return {
            "success": result.success,
            "orderId": str(result.order_id or ""),
            "executedQty": filled,
            "avgPrice": float(result.avg_price or 0),
        }

    def _get_user_balance_value(self, user: Any, *, is_demo: bool) -> float:
        """兼容 ORM 对象和映射对象的余额读取。"""
        field_name = "demo_balance" if is_demo else "binance_balance"
        default_value = 10000.0 if is_demo else 0.0

        try:
            value = getattr(user, field_name)
        except (AttributeError, KeyError):
            value = None

        if value is None and isinstance(user, dict):
            value = user.get(field_name)

        if value is None:
            return default_value

        return float(value or 0)

    def _set_demo_balance_value(self, user: Any, balance: float) -> None:
        """兼容 ORM 对象和映射对象的 demo 余额写入。"""
        try:
            setattr(user, "demo_balance", balance)
            return
        except AttributeError:
            pass

        if isinstance(user, dict):
            user["demo_balance"] = balance

    async def _rollback_session_safely(self, db: Optional[AsyncSession]) -> None:
        """在记录失败前尽量恢复当前会话。"""
        if db is None:
            return

        try:
            await db.rollback()
        except Exception:
            logger.debug("回滚数据库会话失败，后续将尝试使用新会话记录失败")

    def _get_user_execution_lock(self, user_id: int) -> asyncio.Lock:
        """确保同一用户的交易串行执行。"""
        lock = self._user_execution_locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._user_execution_locks[user_id] = lock
        return lock

    async def _can_execute_paused_config(
        self,
        config: HLCopyConfig,
        trade_type: TradeType
    ) -> bool:
        """只有系统被动暂停时，才允许继续执行减仓/平仓。"""
        if config.status != CopyStatus.PAUSED:
            return False

        if trade_type not in (TradeType.REDUCE, TradeType.CLOSE):
            return False

        pause_reason = await redis_client.get(get_copy_pause_reason_key(config.id))
        return pause_reason in PASSIVE_PAUSE_REASONS

    async def _record_failure_safely(self, user_id: int, error_type: str, db: AsyncSession) -> None:
        """避免失败统计本身再次抛错，掩盖原始异常。"""
        try:
            await self._rollback_session_safely(db)
            await self._circuit_breaker.record_failure(user_id, error_type, db)
        except Exception as record_error:
            logger.warning(
                f"记录失败次数时当前会话不可用，改用新会话重试: user_id={user_id}, "
                f"error_type={error_type}, error={record_error}"
            )
            try:
                async with AsyncSessionLocal() as fallback_db:
                    await self._circuit_breaker.record_failure(user_id, error_type, fallback_db)
                    await fallback_db.commit()
            except Exception as fallback_error:
                logger.exception(
                    f"记录失败次数异常: user_id={user_id}, error_type={error_type}, error={fallback_error}"
                )

    async def execute_batch(
        self,
        params_list: List[TradeParams]
    ) -> List[TradeResult]:
        """批量执行交易"""
        if not params_list:
            return []

        user_batches: Dict[int, List[Tuple[int, TradeParams]]] = {}
        for index, params in enumerate(params_list):
            user_batches.setdefault(params.user_id, []).append((index, params))

        ordered_results: List[Optional[TradeResult]] = [None] * len(params_list)

        async def run_user_batch(user_params: List[Tuple[int, TradeParams]]) -> None:
            for index, params in user_params:
                try:
                    ordered_results[index] = await self._execute_with_semaphore(params)
                except Exception as exc:
                    ordered_results[index] = TradeResult(
                        config_id=params.config_id,
                        user_id=params.user_id,
                        success=False,
                        error_message=str(exc)
                    )

        await asyncio.gather(
            *(run_user_batch(user_params) for user_params in user_batches.values())
        )

        return [
            result
            for result in ordered_results
            if result is not None
        ]

    async def _execute_with_semaphore(self, params: TradeParams) -> TradeResult:
        """带信号量的执行"""
        async with self._get_user_execution_lock(params.user_id):
            async with self._semaphore:
                return await self.execute(params)

    async def execute(self, params: TradeParams) -> TradeResult:
        """执行单笔交易"""
        start_time = time.time()
        self._total_orders += 1

        try:
            async with AsyncSessionLocal() as db:
                # 一次性查询用户和配置信息，避免重复查询
                cached_user = (await db.execute(select(HLUser).where(HLUser.id == params.user_id))).scalar_one_or_none()
                cached_config = (await db.execute(select(HLCopyConfig).where(HLCopyConfig.id == params.config_id))).scalar_one_or_none()

                if not cached_config:
                    return self._create_error_result(params, "跟单配置不存在", start_time)

                if cached_config.user_id != params.user_id:
                    return self._create_error_result(params, "跟单配置与用户不匹配", start_time)

                if cached_config.status != CopyStatus.ACTIVE:
                    if not await self._can_execute_paused_config(
                        cached_config,
                        params.trade_type
                    ):
                        return self._create_error_result(params, "跟单配置已暂停", start_time)

                if not cached_user:
                    return self._create_error_result(params, "用户不存在", start_time)

                user = cached_user

                funding_guard_error, hl_wallet = await self._ensure_funding_wallet_runtime_ready(
                    cached_config=cached_config,
                    db=db,
                )
                if funding_guard_error:
                    return self._create_error_result(params, funding_guard_error, start_time)

                # Demo 用户模拟交易
                if user.is_demo:
                    return await self._execute_demo_trade(params, db, start_time, cached_config)

                # HL Agent 链上跟单
                if self._is_hl_agent_mode(cached_config):
                    return await self._execute_hl_agent_trade(params, db, start_time, cached_config)

                # 检查 API 配置
                if not user.binance_api_key or not user.binance_api_secret:
                    return self._create_error_result(params, "未配置币安 API", start_time)

                # 获取 BinanceService（根据 KOL 的 is_testnet 设置）
                binance_service = await self._get_binance_service(user, cached_config)

                # 获取 UnifiedOrderService（渐进式重构支持）
                api_key = encryption_service.decrypt_if_needed(user.binance_api_key)
                api_secret = encryption_service.decrypt_if_needed(user.binance_api_secret)
                order_service = await self._get_order_service_for_config(
                    cached_config, api_key, api_secret
                )

                # 先获取价格和最小下单金额
                price = params.kol_trade.price if params.kol_trade else 0
                min_notional = await self._get_min_notional(binance_service, params.symbol)

                # 检查原始订单金额
                original_value = params.size * price if price > 0 else 0

                # 如果原始金额小于最小金额，先调整到最小金额
                # 注意：reduce_only订单（减仓/平仓）不受最小金额限制
                if original_value < min_notional and not params.reduce_only:
                    if params.trade_type in (TradeType.OPEN, TradeType.ADD):
                        if price > 0:
                            logger.debug(
                                f"原始金额 ${original_value:.2f} < 最小金额 ${min_notional:.2f}，"
                                f"调整数量: {params.size:.8f} -> {min_notional/price:.8f}"
                            )
                            params.size = min_notional / price
                        else:
                            return self._create_error_result(
                                params,
                                "价格无效，无法调整到最小金额",
                                start_time
                            )

                # 调整精度
                adjusted_size = await self._adjust_precision(
                    binance_service=binance_service,
                    symbol=params.symbol,
                    size=params.size,
                    price=params.kol_trade.price if params.kol_trade else 0
                )

                if adjusted_size <= 0:
                    return self._create_error_result(
                        params,
                        f"精度调整后数量为 0 (原始={params.size:.8f})",
                        start_time
                    )

                # 再次检查精度调整后的金额
                order_value = adjusted_size * price if price > 0 else 0

                logger.debug(
                    f"订单金额检查: {params.symbol} "
                    f"数量={adjusted_size:.8f}, 价格={price:.4f}, "
                    f"金额=${order_value:.2f}, 最小金额=${min_notional:.2f}, "
                    f"reduce_only={params.reduce_only}"
                )

                # 如果精度调整后金额仍小于最小金额，再次调整
                # 注意：reduce_only订单（减仓/平仓）不受最小金额限制
                if order_value < min_notional and not params.reduce_only:
                    if params.trade_type in (TradeType.OPEN, TradeType.ADD):
                        # 开仓/加仓：调整到最小金额
                        if price > 0:
                            original_value = order_value
                            min_size = min_notional / price

                            # 调整精度
                            adjusted_size = await self._adjust_precision(
                                binance_service=binance_service,
                                symbol=params.symbol,
                                size=min_size,
                                price=price
                            )

                            # 更新数量和金额
                            params.size = adjusted_size
                            order_value = adjusted_size * price

                            logger.debug(
                                f"金额不足，调整为最小金额: "
                                f"原${original_value:.2f} -> ${order_value:.2f}, "
                                f"数量: {original_value/price:.8f} -> {adjusted_size:.8f}"
                            )
                        else:
                            return self._create_error_result(
                                params,
                                "价格无效，无法调整到最小金额",
                                start_time
                            )
                    # REDUCE和CLOSE不需要调整，因为reduce_only=True不受最小金额限制

                # 打印详细的下单数据
                logger.debug(
                    f"准备下单: #{params.config_id} {params.symbol} {params.side} "
                    f"{adjusted_size:.8f}@{price:.4f}=${order_value:.2f} "
                    f"{params.leverage}x {params.margin_type} "
                    f"reduce={params.reduce_only} type={params.trade_type.value if hasattr(params.trade_type, 'value') else params.trade_type}"
                )

                # 执行下单（根据配置选择使用旧方法或新方法）
                if self._use_order_service:
                    # 使用 UnifiedOrderService（渐进式重构新路径）
                    order_result = await self._place_order_with_order_service(
                        order_service=order_service,
                        symbol=params.symbol,
                        side=params.side,
                        size=adjusted_size,
                        reduce_only=params.reduce_only,
                        leverage=params.leverage,
                        margin_type=params.margin_type,
                    )
                else:
                    # 使用旧的 BinanceService（保留兼容性）
                    max_notional_retries = 1
                    for notional_attempt in range(max_notional_retries + 1):
                        order_result = await self._place_order(
                            binance_service=binance_service,
                            symbol=params.symbol,
                            side=params.side,
                            size=adjusted_size,
                            reduce_only=params.reduce_only
                        )

                        # 如果是 MIN_NOTIONAL_UPDATED 错误，重新调整金额并重试
                        if (not order_result.get("success") and
                            order_result.get("error_type") == "MIN_NOTIONAL_UPDATED" and
                            notional_attempt < max_notional_retries):

                            updated_min_notional = order_result.get("min_notional")
                            if updated_min_notional and price > 0:
                                logger.info(
                                    f"检测到最小金额更新为 ${updated_min_notional} USDT "
                                    f"(原缓存: ${min_notional} USDT)，重新调整订单..."
                                )

                                # 更新min_notional变量，避免后续逻辑使用旧值
                                min_notional = updated_min_notional

                                # 对开仓/加仓进行调整
                                if params.trade_type in (TradeType.OPEN, TradeType.ADD):
                                    # 使用新的最小金额重新计算
                                    min_size = updated_min_notional / price
                                    adjusted_size = await self._adjust_precision(
                                        binance_service=binance_service,
                                        symbol=params.symbol,
                                        size=min_size,
                                        price=price
                                    )

                                    params.size = adjusted_size
                                    order_value = adjusted_size * price

                                    logger.info(
                                        f"已调整订单: 数量={adjusted_size:.8f}, "
                                        f"金额=${order_value:.2f}, 重试中..."
                                    )
                                    continue  # 重试
                                else:
                                    # 减仓/平仓不应该遇到-4164错误（因为reduce_only=True）
                                    # 如果遇到了，说明有问题，记录日志
                                    logger.error(
                                        f"异常：reduce_only订单遇到-4164错误: "
                                        f"trade_type={params.trade_type}, reduce_only={params.reduce_only}"
                                    )
                                    break
                            else:
                                break
                        else:
                            break

                if order_result.get("success"):
                    self._successful_orders += 1

                    # 熔断器：记录成功
                    await self._circuit_breaker.record_success(params.user_id)

                    # 统计服务：更新成功笔数（使用缓存的 config）
                    if cached_config:
                        await self._statistics_service.update_trade_stats(cached_config, success=True, db=db)

                    # 获取成交数据
                    filled_size = float(order_result.get("executedQty", 0))
                    filled_price = float(order_result.get("avgPrice", 0))
                    filled_value = filled_size * filled_price

                    # 更新持仓（会判断实际的trade_type）
                    actual_trade_type = await self._update_position(
                        params=params,
                        order_result=order_result,
                        db=db
                    )
                    if actual_trade_type is None:
                        raise ValueError("更新持仓后未识别到有效交易类型")

                    # 保存交易记录
                    await self._save_trade_record(
                        params=params,
                        order_result=order_result,
                        db=db,
                        trade_type=actual_trade_type
                    )

                    # 查询持仓以获取实际的trade_type
                    position = (await db.execute(
                        select(HLCopyPosition).where(
                            HLCopyPosition.config_id == params.config_id,
                            HLCopyPosition.symbol == params.symbol
                        ).order_by(HLCopyPosition.id.desc())
                    )).scalar_one_or_none()

                    # 根据持仓状态判断实际的trade_type
                    # 如果持仓刚关闭，说明是平仓；如果还开着，根据原trade_type判断
                    actual_trade_type = actual_trade_type.value

                    # 更新用户余额缓存（只处理保证金，PnL由同步服务处理）
                    margin = filled_value

                    # 重新获取用户并加锁（仅在更新余额时持有锁）
                    lock_start = time.time()
                    user_locked = (await db.execute(
                        select(HLUser).where(
                            HLUser.id == params.user_id
                        ).with_for_update()
                    )).scalar_one_or_none()

                    lock_wait_time = (time.time() - lock_start) * 1000
                    if lock_wait_time > 10:
                        logger.warning(f"用户 {params.user_id} 锁等待时间: {lock_wait_time:.2f}ms")

                    if not user_locked:
                        logger.error(f"余额更新失败: 用户不存在 user_id={params.user_id}")
                    else:
                        if actual_trade_type in ("open", "add"):
                            # 开仓/加仓：扣除保证金
                            new_balance = (user_locked.binance_balance or 0) - margin
                            user_locked.binance_balance = max(0, new_balance)
                            logger.debug(f"开仓扣款: 保证金=${margin:.2f}, 余额 -> ${float(user_locked.binance_balance):.2f}")
                        elif actual_trade_type in ("close", "reduce"):
                            # 平仓/减仓：返还保证金
                            user_locked.binance_balance = (user_locked.binance_balance or 0) + margin
                            logger.debug(f"平仓返还: 保证金=${margin:.2f}, 余额 -> ${float(user_locked.binance_balance):.2f}")

                        await db.commit()

                        # 交易成功后立即更新SignalProcessor的余额缓存
                        # 避免同一批次的其他配置查询数据库
                        signal_processor = get_signal_processor()
                        signal_processor.set_user_balance(params.user_id, float(user_locked.binance_balance or 0))

                        # 检查余额是否过低，自动暂停配置
                        await self._check_and_pause_low_balance(user_locked, db)

                    # 止盈止损处理（使用缓存的 config）
                    if cached_config and position:
                        if actual_trade_type == "open":
                            # 开仓：下止盈止损单
                            await self._place_tp_sl_orders(
                                position=position,
                                config=cached_config,
                                binance_service=binance_service,
                                entry_price=position.avg_entry_price,
                                symbol=params.symbol,
                                db=db
                            )
                        elif actual_trade_type == "close":
                            # 平仓：取消所有止盈止损单
                            await self._cancel_tp_sl_orders(
                                position=position,
                                binance_service=binance_service,
                                symbol=params.symbol,
                                db=db
                            )
                        elif actual_trade_type == "add":
                            # 加仓：取消旧止盈止损，按新均价重新设置
                            await self._cancel_tp_sl_orders(
                                position=position,
                                binance_service=binance_service,
                                symbol=params.symbol,
                                db=db
                            )
                            await self._place_tp_sl_orders(
                                position=position,
                                config=cached_config,
                                binance_service=binance_service,
                                entry_price=position.avg_entry_price,
                                symbol=params.symbol,
                                db=db
                            )

                    # 打印交易成功日志
                    execution_time = (time.time() - start_time) * 1000
                    self._total_execution_time_ms += execution_time

                    # 获取用户名
                    username = user.username if user else f"user_{params.user_id}"

                    # 获取 KOL 信息
                    kol_wallet = params.kol_trade.wallet[:8] if params.kol_trade else "unknown"
                    kol_size = params.kol_trade.size if params.kol_trade else 0
                    kol_value = params.kol_trade.value if params.kol_trade else 0
                    kol_direction = "买入" if params.kol_trade and params.kol_trade.is_buyer else "卖出"

                    # 智能价格格式化
                    def fmt_price(p: float) -> str:
                        if p >= 100:
                            return f"{p:.2f}"
                        elif p >= 1:
                            return f"{p:.4f}"
                        elif p >= 0.01:
                            return f"{p:.6f}"
                        else:
                            return f"{p:.8f}"

                    # 持仓方向
                    if actual_trade_type == "open":
                        position_side_str = "多" if params.side == "BUY" else "空"
                    elif position and position.side:
                        position_side_str = "多" if position.side == "LONG" else "空"
                    else:
                        if actual_trade_type in ("reduce", "close"):
                            position_side_str = "空" if params.side == "BUY" else "多"
                        else:
                            position_side_str = "多" if params.side == "BUY" else "空"

                    trade_type_cn = {"open": "开仓", "add": "加仓", "reduce": "减仓", "close": "平仓"}.get(actual_trade_type, actual_trade_type)

                    # 打印日志
                    if actual_trade_type == "close":
                        # 平仓日志
                        logger.info(
                            f"\033[1m{trade_type_cn}成功\033[0m\n"
                            f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                            f"    \033[1m{params.symbol}\033[0m {position_side_str} | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(filled_price)} 价值=${kol_value:.2f}\n"
                            f"    平仓: {filled_size:.6f}@{fmt_price(filled_price)}=${filled_value:.2f} | 订单ID: {order_result.get('orderId')}"
                        )
                    elif actual_trade_type == "reduce":
                        # 减仓日志
                        remaining = position.total_size if position else 0
                        logger.info(
                            f"\033[1m{trade_type_cn}成功\033[0m\n"
                            f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                            f"    \033[1m{params.symbol}\033[0m {position_side_str} {params.leverage}x | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(filled_price)} 价值=${kol_value:.2f}\n"
                            f"    减仓: {filled_size:.6f}@{fmt_price(filled_price)}=${filled_value:.2f} | 剩余: {remaining:.6f} | 订单ID: {order_result.get('orderId')}"
                        )
                    else:
                        # 开仓/加仓日志
                        total_size = position.total_size if position else filled_size
                        avg_price = position.avg_entry_price if position else filled_price
                        logger.info(
                            f"\033[1m{trade_type_cn}成功\033[0m\n"
                            f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                            f"    \033[1m{params.symbol}\033[0m {position_side_str} \033[1m{params.leverage}x\033[0m | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(filled_price)} 价值=${kol_value:.2f}\n"
                            f"    {trade_type_cn}: {filled_size:.6f}@{fmt_price(filled_price)}=${filled_value:.2f} | 保证金: ${margin:.2f}\n"
                            f"    持仓: {total_size:.6f} | 均价: ${fmt_price(avg_price)} | 订单ID: {order_result.get('orderId')}"
                        )

                    execution_time = (time.time() - start_time) * 1000
                    self._total_execution_time_ms += execution_time

                    return TradeResult(
                        config_id=params.config_id,
                        user_id=params.user_id,
                        success=True,
                        order_id=order_result.get("orderId"),
                        filled_size=filled_size,
                        filled_price=filled_price,
                        execution_time_ms=execution_time
                    )
                else:
                    self._failed_orders += 1

                    # 熔断器：记录失败
                    # 从 order_result 获取错误类型，如果没有则默认为 UNKNOWN
                    error_type = order_result.get("error_type", "UNKNOWN")

                    # MIN_NOTIONAL_UPDATED 不应触发熔断
                    if error_type == "MIN_NOTIONAL_UPDATED":
                        error_type = "INVALID_QUANTITY"

                    await self._record_failure_safely(params.user_id, error_type, db)

                    # 统计服务：更新失败笔数（使用缓存的 config）
                    if cached_config:
                        await self._statistics_service.update_trade_stats(cached_config, success=False, db=db)
                        await db.commit()

                    return self._create_error_result(
                        params,
                        order_result.get("error", "下单失败"),
                        start_time
                    )

        except BinanceAPIError as e:
            self._failed_orders += 1

            # 检查是否是无效交易对错误 (-1121)
            error_str = str(e)
            error_type = "BINANCE_API_ERROR"

            if "-1121" in error_str or "Invalid symbol" in error_str:
                # 标记为无效交易对并永久缓存
                await mark_invalid_symbol(params.symbol)
                logger.warning(f"检测到无效交易对并已缓存: {params.symbol}")
                error_type = "INVALID_SYMBOL"

            # 熔断器：记录失败
            await self._record_failure_safely(params.user_id, error_type, db)

            return self._create_error_result(params, f"币安API错误: {e}", start_time)
        except Exception as e:
            self._failed_orders += 1

            # 熔断器：记录失败
            await self._record_failure_safely(params.user_id, "UNKNOWN", db)

            logger.exception(f"执行交易异常: {e}")
            return self._create_error_result(params, str(e), start_time)

    # ------------------------------------------------------------------
    # HL Agent 链上跟单执行
    # ------------------------------------------------------------------

    async def _execute_hl_agent_trade(
        self,
        params: TradeParams,
        db: AsyncSession,
        start_time: float,
        cached_config: HLCopyConfig,
    ) -> TradeResult:
        """HL Agent Key 链上跟单执行"""
        from sqlalchemy.orm import selectinload

        try:
            # 1. 获取钱包
            wallet = (await db.execute(
                select(HLUserWallet)
                .options(selectinload(HLUserWallet.auth_status))
                .where(
                    HLUserWallet.id == cached_config.funding_wallet_id,
                    HLUserWallet.user_id == cached_config.user_id,
                    HLUserWallet.is_active.is_(True),
                )
            )).scalar_one_or_none()
            if not wallet:
                return self._create_error_result(params, "资金钱包不可用", start_time)

            # 2. 符号转换 — 仅用于 HL API 调用，不修改 params.symbol
            coin = binance_symbol_to_hl_coin(params.symbol)

            # 3. 获取 OrderService（单例）
            order_service = self._get_hl_order_service()

            # 4. 下单
            side = "buy" if params.side == "BUY" else "sell"
            size_decimal = Decimal(str(params.size))

            hl_result = await order_service.place_order(
                wallet=wallet,
                coin=coin,
                side=side,
                size=size_decimal,
                reduce_only=params.reduce_only,
                leverage=params.leverage,
            )

            # 6. 转换结果为 dict
            order_dict = self._hl_order_result_to_dict(hl_result, fallback_size=params.size)

            if order_dict["success"]:
                self._successful_orders += 1

                # 7. 熔断器：记录成功
                await self._circuit_breaker.record_success(params.user_id)

                # 8. 统计服务
                await self._statistics_service.update_trade_stats(cached_config, success=True, db=db)

                # 9. 成交数据
                filled_size = float(order_dict["executedQty"])
                filled_price = float(order_dict["avgPrice"])
                filled_value = filled_size * filled_price

                # 10. 更新持仓（复用，params.symbol 保持 Binance 格式）
                actual_trade_type = await self._update_position(
                    params=params, order_result=order_dict, db=db
                )
                if actual_trade_type is None:
                    raise ValueError("更新持仓后未识别到有效交易类型")

                # 11. 保存交易记录（复用）
                await self._save_trade_record(
                    params=params, order_result=order_dict, db=db, trade_type=actual_trade_type
                )

                # 12. 查询持仓
                position = (await db.execute(
                    select(HLCopyPosition).where(
                        HLCopyPosition.config_id == params.config_id,
                        HLCopyPosition.symbol == params.symbol
                    ).order_by(HLCopyPosition.id.desc())
                )).scalar_one_or_none()

                actual_trade_type_str = actual_trade_type.value if hasattr(actual_trade_type, 'value') else actual_trade_type

                # 13. HL Agent 余额管理 — 跳过 binance_balance，查链上余额
                balance = await self._query_hl_balance(order_service, wallet)
                if balance is not None:
                    signal_processor = get_signal_processor()
                    signal_processor.set_user_balance(params.user_id, balance)

                    # 14. 低余额检查
                    await self._check_and_pause_low_balance_hl(
                        user_id=params.user_id, balance=balance, db=db
                    )
                else:
                    logger.warning(f"[HL Agent] 余额查询失败，跳过低余额检查: user={params.user_id}")

                # 15. TP/SL 处理
                if cached_config and position:
                    if actual_trade_type_str == "open":
                        await self._place_hl_tp_sl_orders(
                            position=position, config=cached_config,
                            order_service=order_service, wallet=wallet,
                            entry_price=position.avg_entry_price, coin=coin, db=db
                        )
                    elif actual_trade_type_str == "close":
                        await self._cancel_hl_tp_sl_orders(
                            position=position, order_service=order_service,
                            wallet=wallet, coin=coin, db=db
                        )
                    elif actual_trade_type_str == "add":
                        await self._cancel_hl_tp_sl_orders(
                            position=position, order_service=order_service,
                            wallet=wallet, coin=coin, db=db
                        )
                        await self._place_hl_tp_sl_orders(
                            position=position, config=cached_config,
                            order_service=order_service, wallet=wallet,
                            entry_price=position.avg_entry_price, coin=coin, db=db
                        )

                await db.commit()

                # 16. 日志 + 返回结果
                execution_time = (time.time() - start_time) * 1000
                self._total_execution_time_ms += execution_time

                username = f"user_{params.user_id}"
                kol_wallet = params.kol_trade.wallet[:8] if params.kol_trade else "unknown"
                trade_type_cn = {"open": "开仓", "add": "加仓", "reduce": "减仓", "close": "平仓"}.get(actual_trade_type_str, actual_trade_type_str)
                logger.info(
                    f"\033[1m[HL Agent] {trade_type_cn}成功\033[0m\n"
                    f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                    f"    {params.symbol} {side} {params.leverage}x | KOL {kol_wallet}...\n"
                    f"    {filled_size:.6f}@{filled_price:.4f}=${filled_value:.2f} | 订单ID: {order_dict['orderId']}"
                )

                return TradeResult(
                    config_id=params.config_id, user_id=params.user_id,
                    success=True, order_id=str(order_dict["orderId"]),
                    filled_size=filled_size, filled_price=filled_price,
                    execution_time_ms=execution_time
                )
            else:
                # 下单失败
                self._failed_orders += 1
                error_msg = hl_result.error or "HL Agent 下单失败"

                await self._circuit_breaker.record_failure(params.user_id, "HL_AGENT_ERROR", db)
                await self._statistics_service.update_trade_stats(cached_config, success=False, db=db)
                await db.commit()

                if "未找到永续币种" in str(error_msg):
                    await mark_invalid_symbol(coin, exchange="hyperliquid")

                return self._create_error_result(params, error_msg, start_time)

        except Exception as e:
            self._failed_orders += 1
            await self._record_failure_safely(params.user_id, "HL_AGENT_UNKNOWN", db)
            logger.exception(f"[HL Agent] 执行异常: {e}")
            return self._create_error_result(params, str(e), start_time)

    async def _query_hl_balance(
        self, order_service: HyperliquidOrderService, wallet: HLUserWallet
    ) -> Optional[float]:
        """通过 API client 查询 HL 链上可用余额，失败返回 None"""
        try:
            state = await order_service.api_client.get_clearinghouse_state(wallet.wallet_address)
            return float(state.get("withdrawable", 0))
        except Exception as e:
            logger.warning(f"[HL Agent] 查询余额失败: {e}")
            return None

    async def _check_and_pause_low_balance_hl(
        self, user_id: int, balance: float, db: AsyncSession
    ):
        """HL Agent 模式: 检查链上余额，过低则暂停 HL Agent 配置"""
        LOW_BALANCE_THRESHOLD = 5.0
        if balance > LOW_BALANCE_THRESHOLD:
            return

        result = await db.execute(
            select(HLCopyConfig).where(
                HLCopyConfig.user_id == user_id,
                HLCopyConfig.status == CopyStatus.ACTIVE,
                HLCopyConfig.execution_mode == CopyExecutionMode.HYPERLIQUID_AGENT.value,
            )
        )
        active_configs = result.scalars().all()
        if not active_configs:
            return

        for config in active_configs:
            config.status = CopyStatus.PAUSED
            config.stopped_at = datetime.now(timezone.utc)
            logger.warning(f"[HL Agent] 余额过低自动暂停: config={config.id}, balance=${balance:.2f}")

        await db.flush()

        for config in active_configs:
            await redis_client.set(
                get_copy_pause_reason_key(config.id),
                CopyPauseReason.LOW_BALANCE.value
            )

        signal_processor = get_signal_processor()
        for config in active_configs:
            signal_processor.remove_config(config.id)

    async def _place_hl_tp_sl_orders(
        self,
        position: HLCopyPosition,
        config: HLCopyConfig,
        order_service: HyperliquidOrderService,
        wallet: HLUserWallet,
        entry_price: float,
        coin: str,
        db: AsyncSession,
    ):
        """HL Agent: 下止盈止损触发单"""
        try:
            need_tp = config.take_profit_percent and config.take_profit_percent > 0
            need_sl = config.stop_loss_percent and config.stop_loss_percent > 0
            if not need_tp and not need_sl:
                return
            if not entry_price or entry_price <= 0:
                return

            close_side = "sell" if position.side == "LONG" else "buy"
            size_decimal = Decimal(str(position.total_size))

            # 止盈
            if need_tp and not position.tp_order_id:
                tp_pct = min(config.take_profit_percent, 99) if position.side == "SHORT" else config.take_profit_percent
                tp_pct = max(tp_pct, 0.1)
                if position.side == "LONG":
                    tp_price = entry_price * (1 + tp_pct / 100)
                else:
                    tp_price = entry_price * (1 - tp_pct / 100)
                try:
                    tp_result = await order_service.place_order(
                        wallet=wallet, coin=coin, side=close_side,
                        size=size_decimal, price=Decimal(str(round(tp_price, 2))),
                        order_type="trigger", reduce_only=True, tpsl="tp",
                    )
                    if tp_result.success and tp_result.order_id:
                        position.tp_order_id = str(tp_result.order_id)
                        await db.flush()
                        logger.info(f"[HL Agent] 止盈单: oid={tp_result.order_id} @{tp_price:.2f}")
                except Exception as e:
                    logger.warning(f"[HL Agent] 止盈单失败: {e}")

            # 止损
            if need_sl and not position.sl_order_id:
                sl_pct = min(config.stop_loss_percent, 99) if position.side == "LONG" else config.stop_loss_percent
                sl_pct = max(sl_pct, 0.1)
                if position.side == "LONG":
                    sl_price = entry_price * (1 - sl_pct / 100)
                else:
                    sl_price = entry_price * (1 + sl_pct / 100)
                try:
                    sl_result = await order_service.place_order(
                        wallet=wallet, coin=coin, side=close_side,
                        size=size_decimal, price=Decimal(str(round(sl_price, 2))),
                        order_type="trigger", reduce_only=True, tpsl="sl",
                    )
                    if sl_result.success and sl_result.order_id:
                        position.sl_order_id = str(sl_result.order_id)
                        await db.flush()
                        logger.info(f"[HL Agent] 止损单: oid={sl_result.order_id} @{sl_price:.2f}")
                except Exception as e:
                    logger.warning(f"[HL Agent] 止损单失败: {e}")

        except Exception as e:
            logger.exception(f"[HL Agent] 下止盈止损失败: {e}")

    async def _cancel_hl_tp_sl_orders(
        self,
        position: HLCopyPosition,
        order_service: HyperliquidOrderService,
        wallet: HLUserWallet,
        coin: str,
        db: AsyncSession,
    ):
        """HL Agent: 取消止盈止损触发单"""
        try:
            if position.tp_order_id:
                try:
                    await order_service.cancel_order(wallet, coin, int(position.tp_order_id))
                    position.tp_order_id = None
                    logger.info(f"[HL Agent] 止盈单已取消")
                except Exception as e:
                    logger.warning(f"[HL Agent] 取消止盈单失败: {e}")

            if position.sl_order_id:
                try:
                    await order_service.cancel_order(wallet, coin, int(position.sl_order_id))
                    position.sl_order_id = None
                    logger.info(f"[HL Agent] 止损单已取消")
                except Exception as e:
                    logger.warning(f"[HL Agent] 取消止损单失败: {e}")

            await db.flush()
        except Exception as e:
            logger.exception(f"[HL Agent] 取消止盈止损失败: {e}")

    async def _execute_demo_trade(
        self,
        params: TradeParams,
        db: AsyncSession,
        start_time: float,
        cached_config: Optional[HLCopyConfig] = None
    ) -> TradeResult:
        """执行 Demo 模拟交易"""
        try:
            # 模拟延迟
            await asyncio.sleep(0.01)

            price = params.kol_trade.price if params.kol_trade else 0
            order_value = params.size * price

            # 获取用户信息
            user = (await db.execute(select(HLUser).where(HLUser.id == params.user_id))).scalar_one_or_none()
            if not user:
                return self._create_error_result(params, "用户不存在", start_time)

            # 计算保证金和手续费
            margin = order_value
            fee = order_value * 0.0005  # 0.05% taker fee

            trade_type = params.trade_type
            if isinstance(trade_type, str):
                trade_type = TradeType(trade_type)

            if trade_type in (TradeType.OPEN, TradeType.ADD):
                required = margin + fee
                current_balance = self._get_user_balance_value(user, is_demo=True)
                if current_balance < required:
                    return self._create_error_result(
                        params,
                        f"模拟余额不足: 需要 ${required:.2f}, 当前 ${current_balance:.2f}",
                        start_time
                    )

            # 先更新持仓（这会计算正确的 PnL 和 trade_type）
            actual_trade_type = await self._update_position(
                params,
                {"executedQty": params.size, "avgPrice": price},
                db,
                is_demo=True
            )
            if actual_trade_type is None:
                return self._create_error_result(params, "持仓更新失败，无法完成模拟交易", start_time)

            # 查询更新后的持仓（包括刚关闭的）
            position = (await db.execute(
                select(HLCopyPosition).where(
                    HLCopyPosition.config_id == params.config_id,
                    HLCopyPosition.symbol == params.symbol
                ).order_by(HLCopyPosition.id.desc())
            )).scalar_one_or_none()

            # 根据持仓变化更新 demo_balance
            current_balance = self._get_user_balance_value(user, is_demo=True)

            if actual_trade_type in (TradeType.OPEN, TradeType.ADD):
                # 开仓/加仓：扣除保证金和手续费
                required = margin + fee
                new_balance = current_balance - required
                self._set_demo_balance_value(user, new_balance)
                logger.debug(
                    f"[DEMO] 开仓扣款: 保证金=${margin:.2f}, 手续费=${fee:.4f}, "
                    f"余额 ${current_balance:.2f} -> ${new_balance:.2f}"
                )

            elif actual_trade_type in (TradeType.REDUCE, TradeType.CLOSE):
                # 减仓/平仓：计算这笔交易的盈亏（不使用累积的position.realized_pnl）
                realized_pnl = 0
                if position and position.avg_entry_price and price:
                    # 计算这笔交易的盈亏
                    if position.side == "LONG":
                        realized_pnl = (price - position.avg_entry_price) * params.size
                    else:
                        realized_pnl = (position.avg_entry_price - price) * params.size

                # 计算应返还的保证金（跟单不使用杠杆）
                if position and position.avg_entry_price:
                    # 保证金 = 交易价值
                    entry_value = params.size * position.avg_entry_price
                    # 跟单不使用杠杆，保证金就是交易价值
                    margin = entry_value
                else:
                    # 找不到持仓信息，使用当前价格（降级处理）
                    margin = order_value

                logger.debug(f"[DEMO] 平仓/减仓盈亏: 这笔交易PnL=${realized_pnl:.2f} (size={params.size}, entry={position.avg_entry_price if position else 0:.4f}, exit={price:.4f}), 返还保证金=${margin:.2f}")

                # 返还保证金 + 盈亏 - 手续费
                new_balance = current_balance + margin + realized_pnl - fee

                # 防御性检查：拒绝写入会导致数据库溢出的异常值
                # 数据库 demo_balance 字段为 Numeric(28,8)，最大值 10^20 - 1
                MAX_SAFE_BALANCE = 10 ** 20 - 1
                MIN_SAFE_BALANCE = -10000.0
                if new_balance > MAX_SAFE_BALANCE or new_balance < MIN_SAFE_BALANCE:
                    logger.error(
                        f"[DEMO] 余额异常，跳过写入: current={current_balance:.2f}, margin={margin:.2f}, "
                        f"pnl={realized_pnl:.2f}, fee={fee:.4f}, new_balance={new_balance:.2f} "
                        f"(valid range: [{MIN_SAFE_BALANCE}, {MAX_SAFE_BALANCE}])"
                    )
                    # 回滚用户余额变更，不写入异常值
                    await db.rollback()
                    return self._create_error_result(
                        params,
                        f"余额计算异常: ${new_balance:.2f}，已跳过写入",
                        start_time
                    )

                self._set_demo_balance_value(user, new_balance)
                logger.debug(
                    f"[DEMO] 平仓结算: 保证金=${margin:.2f}, PnL=${realized_pnl:.2f}, "
                    f"手续费=${fee:.4f}, 余额 ${current_balance:.2f} -> ${new_balance:.2f}"
                )

            username = user.username if user else f"user_{params.user_id}"

            # 使用传入的 cached_config，不再查询
            config = cached_config
            kol_wallet = params.kol_trade.wallet[:8] if params.kol_trade else "unknown"

            # 保存模拟交易记录（关联position_id）
            trade_type_value = actual_trade_type.value if isinstance(actual_trade_type, TradeType) else actual_trade_type

            # 检查：如果是 reduce 但持仓已经完全关闭，应该记录为 close
            if trade_type_value == "reduce" and position and position.status == "closed":
                trade_type_value = "close"
                logger.debug(
                    f"[DEMO] 减仓导致完全平仓，trade记录类型: reduce -> close "
                    f"(config={params.config_id}, symbol={params.symbol}, position_id={position.id})"
                )

            source_wallet = params.kol_trade.wallet if params.kol_trade else ""
            demo_order_id = f"DEMO_{int(time.time() * 1000)}_{params.config_id}"

            # 对于减仓/平仓，计算这笔交易的盈亏
            trade_pnl = 0.0
            if trade_type_value in ("reduce", "close") and position and position.avg_entry_price:
                if position.side == "LONG":
                    trade_pnl = (price - position.avg_entry_price) * params.size
                else:
                    trade_pnl = (position.avg_entry_price - price) * params.size

            trade = HLCopyTrade(
                config_id=params.config_id,
                position_id=position.id if position else None,
                symbol=params.symbol,
                side=params.side,
                size=params.size,
                price=price,
                order_value=params.size * price,
                trade_type=trade_type_value,
                source_wallet=source_wallet,
                binance_order_id=demo_order_id,
                status="executed",
                pnl=trade_pnl,  # 保存这笔交易的盈亏
                fee=fee,  # 保存手续费
                margin=margin,  # 保存保证金（开仓/加仓时扣除的，减仓/平仓时返还的）
                leverage=params.leverage,  # 保存杠杆
                executed_at=datetime.now(timezone.utc),
                created_at=datetime.now(timezone.utc)
            )
            db.add(trade)
            await db.commit()

            execution_time = (time.time() - start_time) * 1000
            self._successful_orders += 1
            self._total_execution_time_ms += execution_time

            # 熔断器：记录成功
            await self._circuit_breaker.record_success(params.user_id)

            # 智能价格格式化：根据价格大小自动选择小数位
            def fmt_price(p: float) -> str:
                if p >= 100:
                    return f"{p:.2f}"
                elif p >= 1:
                    return f"{p:.4f}"
                elif p >= 0.01:
                    return f"{p:.6f}"
                else:
                    return f"{p:.8f}"

            # 开仓时：BUY=多，SELL=空
            # 加仓/减仓/平仓时：从持仓记录获取方向
            if trade_type_value == "open":
                position_side_str = "多" if params.side == "BUY" else "空"
            elif position and position.side:
                position_side_str = "多" if position.side == "LONG" else "空"
            else:
                # 减仓/平仓时：BUY=平空(空)，SELL=平多(多)
                if trade_type_value in ("reduce", "close"):
                    position_side_str = "空" if params.side == "BUY" else "多"
                else:
                    position_side_str = "多" if params.side == "BUY" else "空"

            trade_type_cn = {"open": "开仓", "add": "加仓", "reduce": "减仓", "close": "平仓"}.get(trade_type_value, trade_type_value)

            # KOL 交易信息
            kol_size = params.kol_trade.size if params.kol_trade else 0
            kol_value = params.kol_trade.value if params.kol_trade else 0
            kol_direction = "买入" if params.kol_trade and params.kol_trade.is_buyer else "卖出"

            # 构建日志
            if trade_type_value == "close":
                pnl = position.realized_pnl if position else realized_pnl
                logger.info(
                    f"[DEMO] \033[1m{trade_type_cn}成功\033[0m\n"
                    f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                    f"    \033[1m{params.symbol}\033[0m {position_side_str} | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(price)} 价值=${kol_value:.2f}\n"
                    f"    平仓: {params.size:.6f}@{fmt_price(price)}=${order_value:.2f} | \033[1mPnL: ${pnl:.2f}\033[0m"
                )
            elif trade_type_value == "reduce":
                remaining = position.total_size if position else 0
                pnl = position.realized_pnl if position else realized_pnl
                logger.info(
                    f"[DEMO] \033[1m{trade_type_cn}成功\033[0m\n"
                    f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                    f"    \033[1m{params.symbol}\033[0m {position_side_str} {params.leverage}x | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(price)} 价值=${kol_value:.2f}\n"
                    f"    减仓: {params.size:.6f}@{fmt_price(price)}=${order_value:.2f} | 剩余: {remaining:.6f} | PnL: ${pnl:.2f}"
                )
            else:
                # 开仓/加仓
                total_size = position.total_size if position else params.size
                avg_price = position.avg_entry_price if position else price
                logger.info(
                    f"[DEMO] \033[1m{trade_type_cn}成功\033[0m\n"
                    f"    用户: [{params.user_id}]{username} | 配置: #{params.config_id}\n"
                    f"    \033[1m{params.symbol}\033[0m {position_side_str} \033[1m{params.leverage}x\033[0m | KOL {kol_wallet}... {kol_direction} {kol_size:.4f}@{fmt_price(price)} 价值=${kol_value:.2f}\n"
                    f"    {trade_type_cn}: {params.size:.6f}@{fmt_price(price)}=${order_value:.2f} | 保证金: ${margin:.2f}\n"
                    f"    持仓: {total_size:.6f} | 均价: ${fmt_price(avg_price)}"
                )

            # Demo交易成功后也更新SignalProcessor的余额缓存
            signal_processor = get_signal_processor()
            signal_processor.set_user_balance(
                params.user_id,
                self._get_user_balance_value(user, is_demo=True)
            )

            # 检查余额是否过低，自动暂停配置
            await self._check_and_pause_low_balance(user, db)

            # Demo用户止盈止损处理（使用 cached_config，不再查询）
            # 注意：需要重新查询 position，因为 _update_position 可能会关闭持仓
            position = (await db.execute(
                select(HLCopyPosition).where(
                    HLCopyPosition.config_id == params.config_id,
                    HLCopyPosition.symbol == params.symbol,
                    HLCopyPosition.status == "open"
                )
            )).scalar_one_or_none()

            # 使用传入的 cached_config
            if cached_config and position:
                if trade_type_value == "open":
                    # 开仓：记录止盈止损
                    await self._place_demo_tp_sl_orders(
                        position=position,
                        config=cached_config,
                        entry_price=position.avg_entry_price,
                        symbol=params.symbol,
                        db=db
                    )
                elif trade_type_value == "close":
                    # 平仓：清除止盈止损
                    position.tp_order_id = None
                    position.sl_order_id = None
                    await db.commit()
                elif trade_type_value == "add":
                    # 加仓：清除旧止盈止损，按新均价重新设置
                    position.tp_order_id = None
                    position.sl_order_id = None
                    await db.commit()
                    await self._place_demo_tp_sl_orders(
                        position=position,
                        config=cached_config,
                        entry_price=position.avg_entry_price,
                        symbol=params.symbol,
                        db=db
                    )

            return TradeResult(
                config_id=params.config_id,
                user_id=params.user_id,
                success=True,
                order_id=demo_order_id,
                filled_size=params.size,
                filled_price=price,
                execution_time_ms=execution_time
            )
        except Exception as e:
            self._failed_orders += 1

            # 熔断器：记录失败
            await self._record_failure_safely(params.user_id, "DEMO_ERROR", db)

            logger.exception(f"模拟交易异常: {e}")
            return self._create_error_result(params, str(e), start_time)

    async def _get_binance_service(self, user: HLUser, config: HLCopyConfig) -> BinanceService:
        """获取用户的 BinanceService（带 API 密钥）

        根据 KOL 的 is_testnet 设置决定使用生产网还是测试网
        """
        cache_key = f"{user.id}:{config.id}"

        if cache_key in self._binance_services:
            return self._binance_services[cache_key]

        # 解密 API 密钥
        api_key = encryption_service.decrypt_if_needed(user.binance_api_key)
        api_secret = encryption_service.decrypt_if_needed(user.binance_api_secret)

        # 根据 KOL 的 is_testnet 决定使用生产网还是测试网
        is_testnet = False
        if config.source_platform == "binance" and config.kol_account_id:
            # 查询 KOL 账户获取 is_testnet
            kol_account = await self._get_kol_account(config.kol_account_id)
            if kol_account:
                is_testnet = kol_account.is_testnet

        # 创建服务并存储密钥
        service = BinanceService(is_testnet=is_testnet)
        service._api_key = api_key
        service._secret_key = api_secret

        self._binance_services[cache_key] = service

        return service

    async def _get_kol_account(self, kol_account_id: int):
        """获取 KOL 账户信息"""
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(BinanceKolAccount).where(BinanceKolAccount.id == kol_account_id)
            )
            return result.scalar_one_or_none()

    async def _get_order_service_for_config(
        self,
        config: HLCopyConfig,
        api_key: str,
        api_secret: str
    ):
        """获取用户的 UnifiedOrderService（渐进式重构支持）

        根据 config.source_platform 决定使用哪个交易所的 OrderService。
        目前只支持 binance，未来可以扩展到其他交易所。
        """
        exchange_type = config.source_platform or "binance"
        is_testnet = False

        # 根据 KOL 的 is_testnet 决定使用生产网还是测试网
        if exchange_type == "binance" and config.kol_account_id:
            kol_account = await self._get_kol_account(config.kol_account_id)
            if kol_account:
                is_testnet = kol_account.is_testnet

        return get_order_service(
            exchange_type=exchange_type,
            api_key=api_key,
            api_secret=api_secret,
            is_testnet=is_testnet
        )

    async def _place_order_with_order_service(
        self,
        order_service,
        symbol: str,
        side: str,
        size: float,
        reduce_only: bool,
        leverage: Optional[int] = 10,
        margin_type: str = 'CROSSED',
    ) -> Dict[str, Any]:
        """使用 UnifiedOrderService 下单（渐进式重构支持）

        这是新的下单方法，逐步替代 _place_order。
        目前只支持市价单和 reduce_only 订单。

        Args:
            order_service: UnifiedOrderService 实例
            symbol: 交易对
            side: BUY / SELL
            size: 数量
            reduce_only: 是否只减仓
            leverage: 杠杆倍数（仅开仓时使用）
            margin_type: 保证金模式（仅开仓时使用）

        Returns:
            Dict: 包含 success, orderId, avgPrice, executedQty 等
        """
        # 对冲模式下的 positionSide：
        # - 开仓：BUY -> LONG, SELL -> SHORT
        # - 平仓：SELL -> LONG (平多), BUY -> SHORT (平空)
        if reduce_only:
            position_side = 'LONG' if side == 'SELL' else 'SHORT'
        else:
            position_side = 'LONG' if side == 'BUY' else 'SHORT'

        try:
            if reduce_only:
                # 平仓/减仓：传入 size，部分平；size=0 时全平
                result = await order_service.close_position(
                    symbol=symbol,
                    side=side,
                    size=size,
                    position_side=position_side
                )
            else:
                # 开仓/加仓：透传真实的 leverage 和 margin_type
                result = await order_service.open_position(
                    symbol=symbol,
                    side=side,
                    size=size,
                    leverage=leverage,
                    margin_type=margin_type,
                    position_side=position_side
                )

            # 转换 UnifiedOrderService 返回格式为 TradeExecutor 期望的格式
            return {
                "success": True,
                "orderId": result.get('id'),
                "avgPrice": result.get('average', 0),
                "executedQty": result.get('filled', result.get('size', size))
            }

        except ValueError as e:
            # UnifiedOrderService 抛出 ValueError（如无持仓）
            return {
                "success": False,
                "error": str(e),
                "error_type": "VALIDATION_ERROR"
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "error_type": "ORDER_SERVICE_ERROR"
            }

    async def _setup_leverage_and_margin(
        self,
        binance_service: BinanceService,
        user_id: int,
        symbol: str,
        leverage: int,
        margin_type: str
    ):
        """设置杠杆和保证金类型"""
        # 检查杠杆缓存
        if not await self._settings_cache.is_leverage_cached(user_id, symbol, leverage):
            try:
                await binance_service.change_leverage(
                    symbol, leverage,
                    binance_service._api_key, binance_service._secret_key
                )
                await self._settings_cache.set_cached_leverage(user_id, symbol, leverage)
            except BinanceAPIError as e:
                error_msg = str(e)
                # 如果币安返回"无需修改"，说明已经是目标杠杆，直接设置缓存
                if "No need to change leverage" in error_msg:
                    await self._settings_cache.set_cached_leverage(user_id, symbol, leverage)
                    logger.debug(f"杠杆已是目标值，设置缓存: {symbol} {leverage}x")
                # 如果有未成交订单，无法修改杠杆，但不影响交易（假设当前杠杆可用）
                elif "-4067" in error_msg or "open orders" in error_msg.lower():
                    logger.debug(f"有未成交订单，跳过杠杆设置: {symbol} {leverage}x")
                else:
                    logger.warning(f"设置杠杆失败: {e}")

        # 检查保证金类型缓存
        if not await self._settings_cache.is_margin_type_cached(user_id, symbol, margin_type):
            try:
                await binance_service.change_margin_type(
                    symbol, margin_type,
                    binance_service._api_key, binance_service._secret_key
                )
                await self._settings_cache.set_cached_margin_type(user_id, symbol, margin_type)
            except BinanceAPIError as e:
                error_msg = str(e)
                # 如果币安返回"无需修改"，说明已经是目标保证金类型，直接设置缓存
                if "No need to change margin type" in error_msg:
                    await self._settings_cache.set_cached_margin_type(user_id, symbol, margin_type)
                    logger.debug(f"保证金类型已是目标值，设置缓存: {symbol} {margin_type}")
                # 如果有未成交订单，无法修改保证金类型，但不影响交易（假设当前保证金类型可用）
                elif "-4067" in error_msg or "open orders" in error_msg.lower():
                    logger.debug(f"有未成交订单，跳过保证金类型设置: {symbol} {margin_type}")
                else:
                    logger.warning(f"设置保证金类型失败: {e}")

    async def _adjust_precision(
        self,
        binance_service: BinanceService,
        symbol: str,
        size: float,
        price: float
    ) -> float:
        """调整数量精度"""
        # 尝试从缓存获取精度
        precision = await self._precision_cache.get_precision(symbol)

        if precision is None:
            # 从币安获取精度
            try:
                exchange_info = await binance_service.get_exchange_info()
                for s in exchange_info.get("symbols", []):
                    if s.get("symbol") == symbol:
                        precision = s.get("quantityPrecision", 3)
                        await self._precision_cache.set_precision(symbol, precision)
                        break
            except Exception as e:
                logger.warning(f"获取精度失败: {e}")
                precision = self._precision_cache.get_default_precision(symbol, price)

        # 调整精度
        if precision is not None:
            decimal_size = Decimal(str(size))
            adjusted = decimal_size.quantize(
                Decimal(10) ** -precision,
                rounding=ROUND_DOWN
            )
            return float(adjusted)

        return size

    async def _get_min_notional(
        self,
        binance_service: BinanceService,
        symbol: str
    ) -> float:
        """获取交易对的最小下单金额（notional）

        缓存策略：
        1. 优先从本地缓存读取
        2. 本地缓存未命中时从Redis读取
        3. Redis未命中时从API获取并永久缓存
        4. 当遇到-4164错误时，_place_order会自动更新缓存
        """
        # 尝试从 Redis 缓存获取（使用 precision_cache 的 Redis 连接）
        cache_key = f"binance:min_notional:{symbol}"

        try:
            # 先查本地缓存
            local_key = f"min_notional:{symbol}"
            if local_key in self._precision_cache._local_cache:
                cached_value = self._precision_cache._local_cache[local_key]
                logger.debug(f"从本地缓存获取最小金额: {symbol} = ${cached_value}")
                return cached_value

            # 查 Redis 缓存
            cached_value = await redis_client.get(cache_key)
            if cached_value is not None:
                min_notional = float(cached_value)
                self._precision_cache._local_cache[local_key] = min_notional
                logger.debug(f"从Redis缓存获取最小金额: {symbol} = ${min_notional}")
                return min_notional
        except Exception as e:
            logger.debug(f"获取最小下单金额缓存失败: {e}")

        # 从币安获取
        try:
            logger.info(f"从API获取最小金额: {symbol}")
            exchange_info = await binance_service.get_exchange_info()
            for s in exchange_info.get("symbols", []):
                if s.get("symbol") == symbol:
                    # 查找 MIN_NOTIONAL 过滤器
                    filters = s.get("filters", [])
                    for f in filters:
                        if f.get("filterType") == "MIN_NOTIONAL":
                            min_notional = float(f.get("notional", MIN_ORDER_VALUE))

                            # 永久缓存到 Redis
                            try:
                                await redis_client.set(cache_key, str(min_notional))
                                self._precision_cache._local_cache[local_key] = min_notional
                                logger.info(f"缓存最小下单金额: {symbol} = ${min_notional} USDT")
                            except Exception as e:
                                logger.debug(f"缓存最小下单金额失败: {e}")

                            return min_notional
                    break
        except Exception as e:
            logger.warning(f"获取最小下单金额失败: {e}")

        # 默认返回 MIN_ORDER_VALUE
        logger.warning(f"使用默认最小金额: {symbol} = ${MIN_ORDER_VALUE} USDT")
        return MIN_ORDER_VALUE

    async def _place_order(
        self,
        binance_service: BinanceService,
        symbol: str,
        side: str,
        size: float,
        reduce_only: bool,
        max_retries: int = 2
    ) -> Dict[str, Any]:
        """下单"""
        last_error = None
        rate_limit_queue = get_rate_limit_queue()

        # 对冲模式下的 positionSide：
        # - 开仓：BUY -> LONG, SELL -> SHORT
        # - 平仓：SELL -> LONG (平多), BUY -> SHORT (平空)
        if reduce_only:
            position_side = 'LONG' if side == 'SELL' else 'SHORT'
        else:
            position_side = 'LONG' if side == 'BUY' else 'SHORT'

        for attempt in range(max_retries + 1):
            try:
                # 检查是否被限流
                await rate_limit_queue.wait_if_rate_limited(str(binance_service._api_key[:8]))

                result = await binance_service.place_order(
                    symbol=symbol,
                    side=side,
                    order_type='MARKET',
                    quantity=size,
                    api_key=binance_service._api_key,
                    secret_key=binance_service._secret_key,
                    position_side=position_side,
                    reduce_only=reduce_only
                )

                # 成功
                if attempt > 0:
                    logger.info(f"✅ 下单重试成功 (第 {attempt + 1} 次): {symbol} {side} {size}")

                return {"success": True, **result}

            except BinanceAPIError as e:
                last_error = e
                classification = classify_binance_error(e)

                # 特殊处理：-4164 订单价值过小错误
                if classification.original_code == -4164:
                    # 尝试从错误信息中提取最小金额要求
                    import re
                    error_msg = classification.original_message or str(e)

                    # 匹配类似 "no smaller than 20" 的模式
                    match = re.search(r'no smaller than (\d+(?:\.\d+)?)', error_msg, re.IGNORECASE)
                    if match:
                        required_notional = float(match.group(1))
                        logger.warning(
                            f"订单价值过小: {symbol} 当前金额不足，"
                            f"币安要求最小 ${required_notional} USDT"
                        )

                        # 更新缓存
                        try:
                            cache_key = f"binance:min_notional:{symbol}"
                            local_key = f"min_notional:{symbol}"

                            await redis_client.set(cache_key, str(required_notional))
                            self._precision_cache._local_cache[local_key] = required_notional

                            logger.info(
                                f"已更新 {symbol} 的最小下单金额缓存: ${required_notional} USDT"
                            )
                        except Exception as cache_error:
                            logger.debug(f"更新缓存失败: {cache_error}")

                        # 返回错误，让上层重新计算并调整
                        return {
                            "success": False,
                            "error": str(e),
                            "error_type": "MIN_NOTIONAL_UPDATED",
                            "is_retryable": False,
                            "min_notional": required_notional,
                            "error_message": f"订单价值过小，最小要求 ${required_notional} USDT（已更新缓存）"
                        }
                    else:
                        logger.warning(f"订单价值过小但无法提取最小金额: {error_msg}")

                # 记录详细错误日志
                if classification.error_type == BinanceErrorType.INSUFFICIENT_MARGIN:
                    logger.warning(f"保证金不足: {symbol} {side} {size}")
                elif classification.error_type == BinanceErrorType.RATE_LIMITED:
                    logger.warning(f"API限流: {symbol} {side} {size}")
                    # 设置限流状态
                    is_global = classification.original_code == -1003
                    rate_limit_queue.set_rate_limited(
                        classification.retry_after_seconds,
                        str(binance_service._api_key[:8]),
                        is_global
                    )
                elif classification.error_type == BinanceErrorType.INVALID_QUANTITY:
                    logger.warning(f"数量无效: {symbol} {side} {size}")
                else:
                    logger.warning(f"下单失败 [{classification.error_type.value}]: {classification.message}")

                # 判断是否可重试
                if not classification.is_retryable:
                    return {
                        "success": False,
                        "error": str(e),
                        "error_type": classification.error_type.value,
                        "is_retryable": False,
                        "error_message": classification.message
                    }

                # 检查是否还有重试次数
                if attempt >= max_retries:
                    logger.error(f"下单超过最大重试次数 ({max_retries}): {symbol} {side} {size}")
                    return {
                        "success": False,
                        "error": str(e),
                        "error_type": classification.error_type.value,
                        "is_retryable": True,
                        "error_message": f"{classification.message} (已重试 {max_retries} 次)"
                    }

                # 计算延迟时间
                base_delay = 1.0
                delay = min(base_delay * (2 ** attempt), 10.0)

                if classification.retry_after_seconds > delay:
                    delay = classification.retry_after_seconds

                logger.info(f"下单将在 {delay:.1f} 秒后重试 (第 {attempt + 2}/{max_retries + 1} 次)...")
                await asyncio.sleep(delay)

            except Exception as e:
                return {"success": False, "error": str(e)}

        return {"success": False, "error": str(last_error) if last_error else "未知错误"}

    async def _place_tp_sl_orders(
        self,
        position: HLCopyPosition,
        config: HLCopyConfig,
        binance_service: BinanceService,
        entry_price: float,
        symbol: str,
        db: AsyncSession
    ):
        """下止盈止损单"""
        try:
            # 检查是否需要下止盈止损单
            has_tp = position.tp_order_id
            has_sl = position.sl_order_id
            need_tp = config.take_profit_percent and config.take_profit_percent > 0
            need_sl = config.stop_loss_percent and config.stop_loss_percent > 0

            # 如果已有止盈止损单，跳过
            if (need_tp and has_tp) and (need_sl and has_sl):
                logger.debug(f"跳过止盈止损单（已存在）: TP={position.tp_order_id}, SL={position.sl_order_id}")
                return

            # 验证入场价格
            if not entry_price or entry_price <= 0:
                logger.warning(f"跳过止盈止损单（入场价格无效）: entry_price={entry_price}")
                return

            position_side = position.side  # LONG or SHORT
            close_side = "SELL" if position_side == "LONG" else "BUY"

            # 止盈单
            if need_tp and not has_tp:
                tp_percent = config.take_profit_percent

                # 限制止盈百分比：最小 0.1%
                if tp_percent < 0.1:
                    tp_percent = 0.1

                if position_side == "LONG":
                    # 多头止盈：价格上涨触发
                    tp_price = entry_price * (1 + tp_percent / 100)
                else:
                    # 空头止盈：价格下跌触发，最大 99%
                    if tp_percent >= 100:
                        tp_percent = 99
                    tp_price = entry_price * (1 - tp_percent / 100)

                tp_price = round(tp_price, 2)

                if tp_price > 0:
                    try:
                        tp_result = await binance_service.place_order(
                            symbol=symbol,
                            side=close_side,
                            order_type='TAKE_PROFIT_MARKET',
                            quantity=0,  # closePosition=True 时不需要数量
                            api_key=binance_service._api_key,
                            secret_key=binance_service._secret_key,
                            stop_price=tp_price,
                            position_side=position_side,
                            close_position=True  # 触发时平掉全部仓位
                        )

                        tp_order_id = tp_result.get('algoId') or tp_result.get('orderId')
                        if tp_order_id:
                            position.tp_order_id = str(tp_order_id)
                            await db.commit()
                            logger.info(f"止盈单(全仓): algoId={tp_order_id}, @ {tp_price} ({tp_percent}%)")
                    except Exception as e:
                        logger.warning(f"止盈单失败: {e}")
                else:
                    logger.warning(f"跳过止盈单（价格无效）: tp_price={tp_price}")

            # 止损单
            if need_sl and not has_sl:
                sl_percent = config.stop_loss_percent

                # 限制止损百分比：最小 0.1%
                if sl_percent < 0.1:
                    sl_percent = 0.1

                if position_side == "LONG":
                    # 多头止损：价格下跌触发，最大 99%
                    if sl_percent >= 100:
                        sl_percent = 99
                    sl_price = entry_price * (1 - sl_percent / 100)
                else:
                    # 空头止损：价格上涨触发
                    sl_price = entry_price * (1 + sl_percent / 100)

                sl_price = round(sl_price, 2)

                if sl_price > 0:
                    try:
                        sl_result = await binance_service.place_order(
                            symbol=symbol,
                            side=close_side,
                            order_type='STOP_MARKET',
                            quantity=0,  # closePosition=True 时不需要数量
                            api_key=binance_service._api_key,
                            secret_key=binance_service._secret_key,
                            stop_price=sl_price,
                            position_side=position_side,
                            close_position=True  # 触发时平掉全部仓位
                        )

                        sl_order_id = sl_result.get('algoId') or sl_result.get('orderId')
                        if sl_order_id:
                            position.sl_order_id = str(sl_order_id)
                            await db.commit()
                            logger.info(f"止损单(全仓): algoId={sl_order_id}, @ {sl_price} ({sl_percent}%)")
                    except Exception as e:
                        logger.warning(f"止损单失败: {e}")
                else:
                    logger.warning(f"跳过止损单（价格无效）: sl_price={sl_price}")

        except Exception as e:
            logger.exception(f"下止盈止损单失败: {e}")

    async def _cancel_tp_sl_orders(
        self,
        position: HLCopyPosition,
        binance_service: BinanceService,
        symbol: str,
        db: AsyncSession
    ):
        """取消止盈止损单"""
        try:
            if position.tp_order_id:
                try:
                    await binance_service.cancel_order(
                        symbol=symbol,
                        order_id=position.tp_order_id,
                        api_key=binance_service._api_key,
                        secret_key=binance_service._secret_key,
                        is_algo_order=True
                    )
                    logger.info(f"止盈单取消: algoId={position.tp_order_id}")
                    position.tp_order_id = None
                except Exception as e:
                    logger.warning(f"止盈单取消失败: {e}")

            if position.sl_order_id:
                try:
                    await binance_service.cancel_order(
                        symbol=symbol,
                        order_id=position.sl_order_id,
                        api_key=binance_service._api_key,
                        secret_key=binance_service._secret_key,
                        is_algo_order=True
                    )
                    logger.info(f"止损单取消: algoId={position.sl_order_id}")
                    position.sl_order_id = None
                except Exception as e:
                    logger.warning(f"止损单取消失败: {e}")

            await db.commit()
        except Exception as e:
            logger.exception(f"取消止盈止损单失败: {e}")

    async def _place_demo_tp_sl_orders(
        self,
        position: HLCopyPosition,
        config: HLCopyConfig,
        entry_price: float,
        symbol: str,
        db: AsyncSession
    ):
        """Demo用户：记录止盈止损（不实际下单）"""
        try:
            # 检查是否需要止盈止损
            has_tp = position.tp_order_id
            has_sl = position.sl_order_id
            need_tp = config.take_profit_percent and config.take_profit_percent > 0
            need_sl = config.stop_loss_percent and config.stop_loss_percent > 0

            # 如果已有止盈止损，跳过
            if (need_tp and has_tp) and (need_sl and has_sl):
                logger.debug(f"[DEMO] 跳过止盈止损（已存在）: TP={position.tp_order_id}, SL={position.sl_order_id}")
                return

            # 验证入场价格
            if not entry_price or entry_price <= 0:
                logger.warning(f"[DEMO] 跳过止盈止损（入场价格无效）: entry_price={entry_price}")
                return

            position_side = position.side  # LONG or SHORT

            # 止盈
            if need_tp and not has_tp:
                tp_percent = config.take_profit_percent

                if tp_percent < 0.1:
                    tp_percent = 0.1

                if position_side == "LONG":
                    tp_price = entry_price * (1 + tp_percent / 100)
                else:
                    if tp_percent >= 100:
                        tp_percent = 99
                    tp_price = entry_price * (1 - tp_percent / 100)

                if tp_price > 0:
                    position.tp_order_id = f"DEMO_TP_{int(time.time() * 1000)}_{config.id}"
                    logger.info(f"[DEMO] 记录止盈: {tp_price:.4f} ({tp_percent}%)")
                else:
                    logger.warning(f"[DEMO] 跳过止盈（价格无效）: tp_price={tp_price}")

            # 止损
            if need_sl and not has_sl:
                sl_percent = config.stop_loss_percent

                if sl_percent < 0.1:
                    sl_percent = 0.1

                if position_side == "LONG":
                    if sl_percent >= 100:
                        sl_percent = 99
                    sl_price = entry_price * (1 - sl_percent / 100)
                else:
                    sl_price = entry_price * (1 + sl_percent / 100)

                if sl_price > 0:
                    position.sl_order_id = f"DEMO_SL_{int(time.time() * 1000)}_{config.id}"
                    logger.info(f"[DEMO] 记录止损: {sl_price:.4f} ({sl_percent}%)")
                else:
                    logger.warning(f"[DEMO] 跳过止损（价格无效）: sl_price={sl_price}")

            await db.commit()

        except Exception as e:
            logger.warning(f"[DEMO] 记录止盈止损失败: {e}")

    async def _save_trade_record(
        self,
        params: TradeParams,
        order_result: Dict,
        db: AsyncSession,
        trade_type: Optional[TradeType] = None
    ):
        """保存交易记录"""
        try:
            price = float(order_result.get("avgPrice", 0))
            size = float(order_result.get("executedQty", 0))
            source_wallet = params.kol_trade.wallet if params.kol_trade else ""

            # 查找关联的 Position（包括刚关闭的）
            position = (await db.execute(
                select(HLCopyPosition).where(
                    HLCopyPosition.config_id == params.config_id,
                    HLCopyPosition.symbol == params.symbol
                ).order_by(HLCopyPosition.id.desc())
            )).scalar_one_or_none()

            # 确定实际的 trade_type
            # 如果是 reduce 但持仓已经完全关闭，应该记录为 close
            resolved_trade_type = trade_type or params.trade_type
            trade_type_value = (
                resolved_trade_type.value
                if isinstance(resolved_trade_type, TradeType)
                else resolved_trade_type
            )
            if trade_type_value == "reduce" and position and position.status == "closed":
                trade_type_value = "close"
                logger.debug(
                    f"减仓导致完全平仓，trade记录类型: reduce -> close "
                    f"(config={params.config_id}, symbol={params.symbol}, position_id={position.id})"
                )

            # 对于减仓/平仓，计算这笔交易的盈亏（真实用户的手续费由同步服务更新）
            trade_pnl = 0.0
            if trade_type_value in ("reduce", "close") and position and position.avg_entry_price:
                if position.side == "LONG":
                    trade_pnl = (price - position.avg_entry_price) * size
                else:
                    trade_pnl = (position.avg_entry_price - price) * size

            trade = HLCopyTrade(
                config_id=params.config_id,
                position_id=position.id if position else None,
                symbol=params.symbol,
                side=params.side,
                size=size,
                price=price,
                leverage=params.leverage,
                order_value=size * price,
                trade_type=trade_type_value,
                source_wallet=source_wallet,
                binance_order_id=str(order_result.get("orderId", "")),
                status="executed",
                pnl=trade_pnl,  # 保存这笔交易的盈亏
                executed_at=datetime.now(timezone.utc),
                created_at=datetime.now(timezone.utc),
            )
            db.add(trade)
            await db.flush()
        except Exception as e:
            logger.exception(f"保存交易记录失败: {e}")
            raise

    async def _update_position(
        self,
        params: TradeParams,
        order_result: Dict,
        db: AsyncSession,
        is_demo: bool = False
    ) -> Optional[TradeType]:
        """更新持仓"""
        try:
            filled_size = float(order_result.get("executedQty", 0))
            filled_price = float(order_result.get("avgPrice", 0))

            if filled_size <= 0:
                return None

            # 计算交易价值和手续费
            trade_value = filled_size * filled_price
            # Demo 用户使用预估手续费，真实用户手续费由同步服务更新
            trade_fee = trade_value * 0.0005 if is_demo else 0

            lock_key = params.config_id * 1000000 + (abs(hash(params.symbol)) % 1000000)
            from sqlalchemy import text
            await db.execute(text(f"SELECT pg_advisory_xact_lock({lock_key})"))

            # 查询现有持仓
            position = (await db.execute(
                select(HLCopyPosition).where(
                    HLCopyPosition.config_id == params.config_id,
                    HLCopyPosition.symbol == params.symbol,
                    HLCopyPosition.status == "open"
                )
            )).scalar_one_or_none()

            # 确定实际交易类型
            # 优先使用 signal_processor 判断的类型，只在必要时调整
            original_trade_type = params.trade_type
            if isinstance(original_trade_type, str):
                original_trade_type = TradeType(original_trade_type)

            # 根据数据库实际状态验证和调整
            trade_position_side = "LONG" if params.side == "BUY" else "SHORT"

            if position:
                # 有持仓，验证方向
                if position.side == trade_position_side:
                    # 同向操作
                    if original_trade_type in (TradeType.REDUCE, TradeType.CLOSE):
                        # signal_processor 判断为减仓/平仓，但实际是同向
                        # 这是异常情况，记录日志
                        logger.warning(
                            f"交易类型异常: signal判断为{original_trade_type.value}，但实际是同向操作 "
                            f"(config={params.config_id}, symbol={params.symbol})"
                        )
                        actual_trade_type = TradeType.ADD
                    else:
                        # OPEN 或 ADD，保持不变
                        actual_trade_type = original_trade_type if original_trade_type != TradeType.OPEN else TradeType.ADD
                else:
                    # 反向操作（减仓/平仓）
                    if original_trade_type in (TradeType.OPEN, TradeType.ADD):
                        # signal_processor 判断为开仓/加仓，但实际是反向
                        # 这是异常情况，记录日志
                        logger.warning(
                            f"交易类型异常: signal判断为{original_trade_type.value}，但实际是反向操作 "
                            f"(config={params.config_id}, symbol={params.symbol})"
                        )
                        # 根据成交数量判断是减仓还是平仓
                        epsilon = 1e-8
                        if filled_size >= position.total_size - epsilon:
                            actual_trade_type = TradeType.CLOSE
                        else:
                            actual_trade_type = TradeType.REDUCE
                    else:
                        # REDUCE 或 CLOSE
                        # 根据实际成交数量判断是否完全平仓
                        # 使用相对误差避免浮点数精度问题（0.1%容差）
                        epsilon = max(position.total_size * 0.001, 1e-8)
                        if original_trade_type == TradeType.CLOSE or filled_size >= position.total_size - epsilon:
                            actual_trade_type = TradeType.CLOSE
                        else:
                            actual_trade_type = TradeType.REDUCE
            else:
                # 无持仓
                if original_trade_type in (TradeType.REDUCE, TradeType.CLOSE):
                    # signal_processor 判断为减仓/平仓，但没有持仓
                    # 这是异常情况，记录日志并跳过
                    logger.warning(
                        f"交易类型异常: signal判断为{original_trade_type.value}，但无持仓 "
                        f"(config={params.config_id}, symbol={params.symbol})"
                    )
                    return None
                actual_trade_type = TradeType.OPEN

            # 记录类型调整（如果有）
            if actual_trade_type != original_trade_type:
                logger.debug(
                    f"交易类型调整: {original_trade_type.value} -> {actual_trade_type.value} "
                    f"(config={params.config_id}, symbol={params.symbol})"
                )

            # 更新 trade 记录的 trade_type（如果类型被调整）
            if actual_trade_type != original_trade_type:
                # 通过订单ID查询 trade 记录
                order_id = order_result.get("orderId") or order_result.get("clientOrderId")
                if order_id:
                    recent_trade = (await db.execute(
                        select(HLCopyTrade).where(
                            HLCopyTrade.binance_order_id == str(order_id)
                        )
                    )).scalar_one_or_none()

                    if recent_trade:
                        recent_trade.trade_type = actual_trade_type.value
                        logger.debug(
                            f"更新 trade 记录类型: {original_trade_type.value} -> {actual_trade_type.value} "
                            f"(trade_id={recent_trade.id}, order_id={order_id})"
                        )

            if actual_trade_type == TradeType.CLOSE:
                # 平仓
                if position:
                    # 计算已实现盈亏
                    close_size = position.total_size  # 平仓的实际数量

                    position.status = "closed"
                    position.closed_at = datetime.now(timezone.utc)
                    position.avg_exit_price = filled_price
                    position.total_size = 0  # 平仓后数量归零
                    position.total_volume = (position.total_volume or 0) + trade_value
                    position.total_fee = (position.total_fee or 0) + trade_fee
                    position.trade_count = (position.trade_count or 0) + 1

                    # 计算持仓时长
                    if position.opened_at:
                        # 确保两个datetime都有时区信息
                        opened_at = position.opened_at
                        if opened_at.tzinfo is None:
                            from datetime import timezone as tz
                            opened_at = opened_at.replace(tzinfo=tz.utc)

                        delta = position.closed_at - opened_at
                        days = delta.days
                        hours, remainder = divmod(delta.seconds, 3600)
                        minutes = remainder // 60
                        if days > 0:
                            position.holding_time = f"{days}d {hours}h {minutes}m"
                        elif hours > 0:
                            position.holding_time = f"{hours}h {minutes}m"
                        else:
                            position.holding_time = f"{minutes}m"

                    # Demo 用户：计算已实现盈亏（累加，因为之前可能有reduce）
                    # 手续费已存储在 total_fee，API 返回时统一扣除
                    if is_demo and position.avg_entry_price and filled_price:
                        if position.side == "LONG":
                            close_pnl = (filled_price - position.avg_entry_price) * close_size
                        else:
                            close_pnl = (position.avg_entry_price - filled_price) * close_size
                        position.realized_pnl = (position.realized_pnl or 0) + close_pnl

                    # 统计服务：仓位关闭，更新配置统计
                    config = (await db.execute(select(HLCopyConfig).where(HLCopyConfig.id == params.config_id))).scalar_one_or_none()
                    if config:
                        await self._statistics_service.update_config_stats(config, position, db)

            elif actual_trade_type == TradeType.REDUCE:
                # 减仓
                if position:
                    position.total_volume = (position.total_volume or 0) + trade_value
                    position.total_fee = (position.total_fee or 0) + trade_fee
                    position.trade_count = (position.trade_count or 0) + 1

                    # Demo 用户：计算这次减仓的盈亏（不含手续费，与真实用户保持一致）
                    if is_demo and position.avg_entry_price and filled_price:
                        if position.side == "LONG":
                            reduce_pnl = (filled_price - position.avg_entry_price) * filled_size
                        else:
                            reduce_pnl = (position.avg_entry_price - filled_price) * filled_size
                        position.realized_pnl = (position.realized_pnl or 0) + reduce_pnl

                    position.total_size = max(0, position.total_size - filled_size)
                    if position.total_size <= 0:
                        position.status = "closed"
                        position.closed_at = datetime.now(timezone.utc)
                        position.avg_exit_price = filled_price

                        # 计算持仓时长
                        if position.opened_at:
                            # 确保两个datetime都有时区信息
                            opened_at = position.opened_at
                            if opened_at.tzinfo is None:
                                from datetime import timezone as tz
                                opened_at = opened_at.replace(tzinfo=tz.utc)

                            delta = position.closed_at - opened_at
                            days = delta.days
                            hours, remainder = divmod(delta.seconds, 3600)
                            minutes = remainder // 60
                            if days > 0:
                                position.holding_time = f"{days}d {hours}h {minutes}m"
                            elif hours > 0:
                                position.holding_time = f"{hours}h {minutes}m"
                            else:
                                position.holding_time = f"{minutes}m"

                        # 统计服务：减仓导致完全平仓，更新配置统计
                        config = (await db.execute(select(HLCopyConfig).where(HLCopyConfig.id == params.config_id))).scalar_one_or_none()
                        if config:
                            await self._statistics_service.update_config_stats(config, position, db)


            elif actual_trade_type == TradeType.OPEN:
                # 开仓
                if position:
                    old_value = position.total_size * position.avg_entry_price
                    new_value = filled_size * filled_price
                    position.total_size += filled_size
                    position.avg_entry_price = (old_value + new_value) / position.total_size
                    position.total_volume = (position.total_volume or 0) + trade_value
                    position.total_fee = (position.total_fee or 0) + trade_fee
                    position.trade_count = (position.trade_count or 0) + 1
                    if position.total_size > (position.max_size or 0):
                        position.max_size = position.total_size
                    # 跟单不使用杠杆，max_leverage 保持为 1
                    position.max_leverage = 1
                else:
                    # 新建持仓
                    position_side = "LONG" if params.side == "BUY" else "SHORT"
                    position = HLCopyPosition(
                        config_id=params.config_id,
                        symbol=params.symbol,
                        side=position_side,
                        total_size=filled_size,
                        avg_entry_price=filled_price,
                        max_leverage=1,
                        max_size=filled_size,
                        total_volume=trade_value,
                        total_fee=trade_fee,
                        trade_count=1,
                        status="open",
                        opened_at=datetime.now(timezone.utc),
                        created_at=datetime.now(timezone.utc)
                    )
                    db.add(position)

            elif actual_trade_type == TradeType.ADD:
                # 加仓
                if position:
                    old_value = position.total_size * position.avg_entry_price
                    new_value = filled_size * filled_price
                    position.total_size += filled_size
                    position.avg_entry_price = (old_value + new_value) / position.total_size
                    position.total_volume = (position.total_volume or 0) + trade_value
                    position.total_fee = (position.total_fee or 0) + trade_fee
                    position.trade_count = (position.trade_count or 0) + 1
                    # 更新最大持仓
                    if position.total_size > (position.max_size or 0):
                        position.max_size = position.total_size
                else:
                    logger.warning(f"加仓但无持仓，创建新持仓: config={params.config_id}, symbol={params.symbol}")
                    position_side = "LONG" if params.side == "BUY" else "SHORT"
                    position = HLCopyPosition(
                        config_id=params.config_id,
                        symbol=params.symbol,
                        side=position_side,
                        total_size=filled_size,
                        avg_entry_price=filled_price,
                        max_leverage=params.leverage,
                        max_size=filled_size,
                        total_volume=trade_value,
                        total_fee=trade_fee,
                        trade_count=1,
                        status="open",
                        opened_at=datetime.now(timezone.utc),
                        created_at=datetime.now(timezone.utc)
                    )
                    db.add(position)

            await db.flush()
            return actual_trade_type

        except Exception as e:
            logger.exception(f"更新持仓失败: {e}")
            raise

    async def _check_and_pause_low_balance(self, user: HLUser, db: AsyncSession):
        """检查用户余额，如果过低则暂停所有跟单配置"""
        try:
            # 获取当前余额
            current_balance = self._get_user_balance_value(user, is_demo=bool(user.is_demo))

            # 检查余额阈值
            LOW_BALANCE_THRESHOLD = 5.0

            if current_balance <= LOW_BALANCE_THRESHOLD:
                # 查询该用户所有活跃的非 HL Agent 跟单配置
                result = await db.execute(
                    select(HLCopyConfig).where(
                        HLCopyConfig.user_id == user.id,
                        HLCopyConfig.status == CopyStatus.ACTIVE,
                        HLCopyConfig.execution_mode != CopyExecutionMode.HYPERLIQUID_AGENT.value,
                    )
                )
                active_configs = result.scalars().all()

                if active_configs:
                    # 暂停所有配置
                    for config in active_configs:
                        config.status = CopyStatus.PAUSED
                        config.stopped_at = datetime.now(timezone.utc)
                        logger.warning(
                            f"余额过低，自动暂停配置: user_id={user.id}, "
                            f"config_id={config.id}, 余额=${current_balance:.2f}"
                        )

                    await db.commit()

                    for config in active_configs:
                        await redis_client.set(
                            get_copy_pause_reason_key(config.id),
                            CopyPauseReason.LOW_BALANCE.value
                        )

                    # 从 SignalProcessor 中移除配置
                    signal_processor = get_signal_processor()
                    for config in active_configs:
                        signal_processor.remove_config(config.id)

                    logger.error(
                        f"用户余额不足，已暂停所有跟单: "
                        f"user_id={user.id}, username={user.username}, "
                        f"余额=${current_balance:.2f}, 暂停配置数={len(active_configs)}"
                    )

        except Exception as e:
            logger.exception(f"检查余额保护失败: {e}")

    async def _ensure_funding_wallet_runtime_ready(
        self,
        cached_config: HLCopyConfig,
        db: AsyncSession,
    ) -> Tuple[Optional[str], Optional[HLUserWallet]]:
        """运行时校验配置绑定的资金钱包仍然有效

        Returns:
            (error_message, wallet): 成功时 error=None, wallet=钱包对象；失败时 error=原因, wallet=None
        """
        # 只有新的 Hyperliquid Agent 跟单方式才需要经过资金钱包运行时门禁。
        # 旧的币安执行链路继续保留，不能因为新增功能被额外拦截。
        if getattr(cached_config, "execution_mode", CopyExecutionMode.BINANCE.value) != CopyExecutionMode.HYPERLIQUID_AGENT.value:
            return None, None

        if not getattr(cached_config, "activation_required_snapshot", False):
            return None, None

        try:
            wallet = await CopyTradeAccessService(db).assert_config_runtime_ready(cached_config)
            return None, wallet
        except ValueError as exc:
            error_message = str(exc)

            try:
                from app.services.hyperliquid.copy_trade import get_follow_master

                await get_follow_master().remove_config(
                    cached_config.id,
                    CopyStatus.PAUSED,
                    CopyPauseReason.FUNDING_WALLET_INVALID,
                )
            except Exception as pause_error:
                logger.exception(
                    "资金钱包运行时门禁失败后自动暂停配置异常: "
                    f"config_id={cached_config.id}, user_id={cached_config.user_id}, error={pause_error}"
                )
            else:
                logger.warning(
                    "资金钱包运行时门禁未通过，已自动暂停跟单配置: "
                    f"config_id={cached_config.id}, user_id={cached_config.user_id}, reason={error_message}"
                )

            return error_message, None

    def _create_error_result(
        self,
        params: TradeParams,
        error_message: str,
        start_time: float
    ) -> TradeResult:
        """创建错误结果"""
        execution_time = (time.time() - start_time) * 1000
        self._total_execution_time_ms += execution_time

        return TradeResult(
            config_id=params.config_id,
            user_id=params.user_id,
            success=False,
            error_message=error_message,
            execution_time_ms=execution_time
        )

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        avg_time = (
            self._total_execution_time_ms / self._total_orders
            if self._total_orders > 0 else 0
        )

        return {
            "total_orders": self._total_orders,
            "successful_orders": self._successful_orders,
            "failed_orders": self._failed_orders,
            "success_rate": self._successful_orders / self._total_orders if self._total_orders > 0 else 0,
            "avg_execution_time_ms": avg_time,
            "cached_services": len(self._binance_services),
        }

    def clear_service_cache(self, user_id: Optional[int] = None):
        """清除 BinanceService 缓存"""
        if user_id:
            self._binance_services.pop(user_id, None)
        else:
            self._binance_services.clear()


# 全局单例
_trade_executor: Optional[TradeExecutor] = None


def get_trade_executor() -> TradeExecutor:
    """获取 TradeExecutor 单例"""
    global _trade_executor
    if _trade_executor is None:
        _trade_executor = TradeExecutor()
    return _trade_executor
