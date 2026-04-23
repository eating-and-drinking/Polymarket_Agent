"""
跟单订单手续费同步服务
"""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, List, Set, Tuple
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import (
    BinanceKolAccount,
    CopyExecutionMode,
    HLCopyTrade,
    HLCopyConfig,
    HLCopyPosition,
    HLUser,
)
from app.models.risk_config import AccountRiskConfig, RiskTriggerHistory
from app.services.binance.trading_service import BinanceService
from app.utils.encryption import encryption_service
from app.core.rate_limiter_integration import WeightContext
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

# Redis key前缀
REDIS_KEY_PREFIX = "commission_sync"
REDIS_KEY_PENDING = f"{REDIS_KEY_PREFIX}:pending"  # 待同步队列（Set）
REDIS_KEY_LAST_TRADE = f"{REDIS_KEY_PREFIX}:last_trade"  # 用户×交易对的last_trade_id


class CopyTradeCommissionService:
    """
    跟单订单手续费同步服务
    """
    
    def __init__(self):
        self.is_running = False
        self.task: Optional[asyncio.Task] = None
        self.quick_interval = 15
        self.slow_interval = 180
        self.max_api_calls_per_round = 20
        self.loop_counter = 0

    async def _resolve_is_testnet_for_config(self, db: AsyncSession, config: Optional[HLCopyConfig]) -> bool:
        """Mirror trade_executor routing: Binance source follows the KOL account network."""
        if not config or config.source_platform != "binance" or not config.kol_account_id:
            return False

        result = await db.execute(
            select(BinanceKolAccount.is_testnet).where(BinanceKolAccount.id == config.kol_account_id)
        )
        return bool(result.scalar_one_or_none())

    async def _configure_binance_service_for_config(
        self,
        db: AsyncSession,
        config: Optional[HLCopyConfig],
        binance_service: BinanceService,
    ) -> None:
        """Switch the shared BinanceService to the correct network for the current config."""
        is_testnet = await self._resolve_is_testnet_for_config(db, config)
        await self._configure_binance_service_for_network(is_testnet, binance_service)

    async def _configure_binance_service_for_network(
        self,
        is_testnet: bool,
        binance_service: BinanceService,
    ) -> None:
        """Switch the shared BinanceService to the requested network."""
        if binance_service.is_testnet == is_testnet:
            return

        routed_service = BinanceService(is_testnet=is_testnet)
        binance_service.base_url = routed_service.base_url
        binance_service.ws_url = routed_service.ws_url
        binance_service.is_testnet = routed_service.is_testnet

    async def _get_last_trade_cursor(
        self,
        user_id: int,
        symbol: str,
        is_testnet: bool,
    ) -> Tuple[str, Optional[int]]:
        """Store last-trade cursors per network and fall back to the legacy key for old data."""
        redis_key = f"{REDIS_KEY_LAST_TRADE}:{user_id}:{symbol}:{'testnet' if is_testnet else 'prod'}"
        last_trade_id = await redis_client.get(redis_key)

        if not last_trade_id:
            legacy_key = f"{REDIS_KEY_LAST_TRADE}:{user_id}:{symbol}"
            last_trade_id = await redis_client.get(legacy_key)

        return redis_key, int(last_trade_id) if last_trade_id else None
    
    async def start(self):
        """启动服务"""
        if self.is_running:
            logger.warning("跟单手续费同步服务已在运行中")
            return
        
        self.is_running = True
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run_loop())
            logger.info("跟单手续费同步服务已启动")
    
    async def stop(self):
        """停止服务"""
        self.is_running = False
        
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        
        logger.info("跟单手续费同步服务已停止")
    
    async def notify_order_executed(self, user_id: int, symbol: str):
        """订单成交时调用，触发同步"""
        try:
            # 添加到待同步队列
            sync_key = f"{user_id}:{symbol}"
            await redis_client.sadd(REDIS_KEY_PENDING, sync_key)
            logger.debug(f"添加待同步: user={user_id}, symbol={symbol}")
        except Exception as e:
            logger.exception(f"添加待同步失败: {e}")
    
    async def _run_loop(self):
        """主循环"""
        logger.debug("跟单手续费同步服务")
        
        last_db_scan_time = 0  # 上次数据库扫描时间

        while self.is_running:
            try:
                self.loop_counter += 1
                current_time = asyncio.get_event_loop().time()
                
                # 1. 检查Redis队列是否有任务
                pending_count = await self._get_pending_count()
                
                # 2. 如果队列为空且距离上次扫描超过5分钟，执行兜底扫描
                if pending_count == 0 and (current_time - last_db_scan_time) >= self.slow_interval:
                    await self._scan_pending_orders_to_redis()
                    last_db_scan_time = current_time
                    pending_count = await self._get_pending_count()
                
                # 3. 如果有任务，执行同步
                commission_count = 0
                if pending_count > 0:
                    commission_count = await self._sync_commissions()
                
                # 4. 同步止盈止损订单状态（每轮都检查）
                tpsl_count = await self._sync_tpsl_order_status()
                
                if commission_count > 0 or tpsl_count > 0:
                    logger.info(f"跟单同步完成: 手续费 {commission_count} 条, 止盈止损 {tpsl_count} 条")
                elif self.loop_counter % 30 == 0:
                    # 每30次循环打印一次心跳（5分钟）
                    logger.debug("跟单同步服务运行中...")
                
                # 5. 动态调整等待时间
                # 有任务：快速轮询（10秒）
                # 无任务：慢速等待（90秒，止盈止损检查）
                wait_time = self.quick_interval if pending_count > 0 else 90
                await asyncio.sleep(wait_time)
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"跟单手续费同步循环出错: {e}")
                await asyncio.sleep(self.quick_interval)
    
    async def _get_pending_count(self) -> int:
        """获取待同步队列长度"""
        try:
            pending_set = await redis_client.smembers(REDIS_KEY_PENDING)
            return len(pending_set) if pending_set else 0
        except Exception:
            return 0
    
    async def _scan_pending_orders_to_redis(self):
        """扫描数据库，将待同步订单添加到Redis队列（仅真实用户）"""
        try:
            async with AsyncSessionLocal() as db:
                try:
                    time_threshold = datetime.now(timezone.utc) - timedelta(days=3)

                    result = await db.execute(
                        select(HLCopyTrade).join(
                            HLCopyConfig, HLCopyTrade.config_id == HLCopyConfig.id
                        ).where(
                            and_(
                                HLCopyTrade.status == 'executed',
                                HLCopyTrade.fee == 0.0,
                                HLCopyTrade.binance_order_id.isnot(None),
                                ~HLCopyTrade.binance_order_id.like('DEMO_%'),
                                HLCopyTrade.executed_at >= time_threshold,
                                HLCopyConfig.execution_mode != CopyExecutionMode.HYPERLIQUID_AGENT.value,
                            )
                        ).limit(200)
                    )
                    pending_trades = result.scalars().all()

                    if not pending_trades:
                        return

                    logger.info(f"兜底扫描 {len(pending_trades)} 条待同步订单（已排除Demo用户）")

                    sync_keys = []
                    for trade in pending_trades:
                        config = (await db.execute(
                            select(HLCopyConfig).where(HLCopyConfig.id == trade.config_id)
                        )).scalar_one_or_none()
                        if config:
                            user = (await db.execute(
                                select(HLUser).where(HLUser.id == config.user_id)
                            )).scalar_one_or_none()
                            if user and user.is_demo:
                                continue
                            sync_keys.append(f"{config.user_id}:{trade.symbol}")

                    for sync_key in sync_keys:
                        await redis_client.sadd(REDIS_KEY_PENDING, sync_key)

                except Exception as e:
                    logger.exception(f"兜底扫描失败: {e}")
        except Exception as e:
            logger.exception(f"添加待同步到Redis失败: {e}")
    
    async def _sync_commissions(self) -> int:
        """同步手续费"""
        updated_count = 0
        api_call_count = 0

        async with AsyncSessionLocal() as db:
            try:
                pending_set = await redis_client.smembers(REDIS_KEY_PENDING)

                if not pending_set:
                    return 0

                logger.debug(f"待同步队列: {len(pending_set)} 个用户×交易对组合")

                sync_groups: Dict[int, Set[str]] = {}
                for sync_key in pending_set:
                    try:
                        user_id_str, symbol = sync_key.split(":", 1)
                        user_id = int(user_id_str)
                        if user_id not in sync_groups:
                            sync_groups[user_id] = set()
                        sync_groups[user_id].add(symbol)
                    except ValueError:
                        logger.warning(f"无效的同步key: {sync_key}")
                        await redis_client.srem(REDIS_KEY_PENDING, sync_key)

                for user_id, symbols in sync_groups.items():
                    if api_call_count >= self.max_api_calls_per_round:
                        logger.info(f"本轮API调用已达上限({self.max_api_calls_per_round})，剩余下一轮处理")
                        break

                    try:
                        user = (await db.execute(
                            select(HLUser).where(HLUser.id == user_id)
                        )).scalar_one_or_none()
                        if not user or not user.binance_api_key:
                            for symbol in symbols:
                                await redis_client.srem(REDIS_KEY_PENDING, f"{user_id}:{symbol}")
                            continue

                        if user.is_demo:
                            logger.debug(f"[DEMO] 跳过用户 {user_id} 的手续费同步（Demo用户手续费已在交易时计算）")
                            for symbol in symbols:
                                await redis_client.srem(REDIS_KEY_PENDING, f"{user_id}:{symbol}")
                            continue

                        try:
                            api_key = encryption_service.decrypt_if_needed(user.binance_api_key)
                            api_secret = encryption_service.decrypt_if_needed(user.binance_api_secret)
                        except Exception as decrypt_error:
                            logger.error(
                                f"用户 {user_id} ({user.username}) API密钥解密失败: {decrypt_error}\n"
                                f"可能原因: ENCRYPTION_KEY不匹配\n"
                                f"解决方案: 在系统中重新配置该用户的币安API密钥"
                            )
                            for symbol in symbols:
                                await redis_client.srem(REDIS_KEY_PENDING, f"{user_id}:{symbol}")
                            continue

                        binance_service = BinanceService()
                        await binance_service.initialize()

                        try:
                            for symbol in symbols:
                                if api_call_count >= self.max_api_calls_per_round:
                                    break

                                try:
                                    count = await self._sync_user_symbol(
                                        db, user, user_id, symbol,
                                        api_key, api_secret, binance_service
                                    )
                                    updated_count += count
                                    api_call_count += 1

                                    await redis_client.srem(REDIS_KEY_PENDING, f"{user_id}:{symbol}")

                                except Exception as e:
                                    logger.warning(f"同步 user={user_id} symbol={symbol} 失败: {e}")

                        finally:
                            await binance_service.close(caller="copy_trade_commission_v2")

                    except Exception as e:
                        logger.exception(f"处理用户 {user_id} 失败: {e}")
                        continue

                await db.commit()

            except Exception as e:
                logger.exception(f"同步手续费失败: {e}")
                await db.rollback()

        return updated_count
    
    async def _sync_user_symbol(
        self,
        db: AsyncSession,
        user: HLUser,
        user_id: int,
        symbol: str,
        api_key: str,
        api_secret: str,
        binance_service: BinanceService
    ) -> int:
        """同步单个用户在单个交易对上的手续费"""
        updated_count = 0

        # 1. 查询该用户在该交易对上的待同步订单
        result = await db.execute(
            select(HLCopyTrade, HLCopyConfig).join(
                HLCopyConfig, HLCopyTrade.config_id == HLCopyConfig.id
            ).where(
                and_(
                    HLCopyConfig.user_id == user_id,
                    HLCopyTrade.symbol == symbol,
                    HLCopyTrade.status == 'executed',
                    or_(
                        HLCopyTrade.fee == 0.0,
                        HLCopyTrade.fee.is_(None),
                        and_(
                            HLCopyTrade.trade_type.in_(['reduce', 'close']),
                            or_(
                                HLCopyTrade.pnl.is_(None),
                                HLCopyTrade.pnl == 0.0
                            )
                        )
                    ),
                    HLCopyTrade.binance_order_id.isnot(None)
                )
            )
        )
        pending_rows = result.all()
        if not pending_rows:
            return 0

        hl_agent_rows = [
            (order, config)
            for order, config in pending_rows
            if getattr(config, "execution_mode", CopyExecutionMode.BINANCE.value)
            == CopyExecutionMode.HYPERLIQUID_AGENT.value
        ]
        if hl_agent_rows:
            config_ids = sorted({config.id for _, config in hl_agent_rows if getattr(config, "id", None) is not None})
            logger.info(
                f"跳过 Binance 手续费同步: user_id={user_id}, symbol={symbol}, "
                f"configs={config_ids}, execution_mode={CopyExecutionMode.HYPERLIQUID_AGENT.value}"
            )

        pending_rows = [
            (order, config)
            for order, config in pending_rows
            if getattr(config, "execution_mode", CopyExecutionMode.BINANCE.value)
            != CopyExecutionMode.HYPERLIQUID_AGENT.value
        ]
        if not pending_rows:
            return 0

        orders_by_network: Dict[bool, List[HLCopyTrade]] = {}
        config_network_cache: Dict[int, bool] = {}

        for order, config in pending_rows:
            config_id = getattr(config, "id", None)
            if config_id is not None and config_id in config_network_cache:
                is_testnet = config_network_cache[config_id]
            else:
                is_testnet = await self._resolve_is_testnet_for_config(db, config)
                if config_id is not None:
                    config_network_cache[config_id] = is_testnet

            orders_by_network.setdefault(is_testnet, []).append(order)

        # 2. 按网络分别查询成交，避免同一 symbol 的不同环境互相覆盖
        for is_testnet, pending_orders in orders_by_network.items():
            await self._configure_binance_service_for_network(is_testnet, binance_service)
            redis_key, last_trade_id = await self._get_last_trade_cursor(user_id, symbol, is_testnet)

            try:
                async with WeightContext('get_account_trades', is_background=True):
                    trades_result = await binance_service.get_account_trades(
                        symbol=symbol,
                        api_key=api_key,
                        secret_key=api_secret,
                        from_id=last_trade_id + 1 if last_trade_id else None,
                        limit=1000
                    )
            except Exception as e:
                network_name = "testnet" if is_testnet else "prod"
                logger.warning(f"查询 {symbol} 成交记录失败 ({network_name}): {e}")
                continue

            if not trades_result:
                continue

            max_trade_id = last_trade_id or 0

            for order in pending_orders:
                order_id = order.binance_order_id

                # 检查是否找到匹配的订单
                matched = False
                total_commission = 0.0
                total_realized_pnl = 0.0
                for fill in trades_result:
                    trade_id = int(fill.get('id', 0))
                    if trade_id > max_trade_id:
                        max_trade_id = trade_id
                    if str(fill.get('orderId')) == order_id:
                        matched = True
                        total_commission += abs(float(fill.get('commission', 0)))
                        total_realized_pnl += float(fill.get('realizedPnl', 0))

                # 如果找到了匹配的订单，进行更新
                if matched:
                    # 记录更新前的值，用于计算增量（避免重复累加）
                    old_pnl = order.pnl or 0
                    old_fee = order.fee or 0

                    # 更新 Trade 的手续费
                    if total_commission > 0:
                        order.fee = total_commission

                    # 更新盈亏
                    if total_realized_pnl != 0:
                        # 币安API返回了盈亏，直接使用
                        order.pnl = total_realized_pnl
                        logger.debug(f"使用API返回的盈亏: trade_id={order.id}, pnl={total_realized_pnl:.2f}")
                    elif order.trade_type in ('reduce', 'close') and order.position_id:
                        # realizedPnl为0，但这是平仓/减仓订单，尝试手动计算
                        position = (await db.execute(
                            select(HLCopyPosition).where(HLCopyPosition.id == order.position_id)
                        )).scalar_one_or_none()
                        if position and position.avg_entry_price and order.entry_price:
                            if position.side == "LONG":
                                manual_pnl = (order.entry_price - position.avg_entry_price) * order.executed_quantity
                            else:
                                manual_pnl = (position.avg_entry_price - order.entry_price) * order.executed_quantity
                            order.pnl = manual_pnl
                            logger.warning(f"API返回realizedPnl=0，手动计算盈亏: trade_id={order.id}, pnl={manual_pnl:.2f}")

                    # 计算本次更新的增量（避免重复累加到position）
                    new_pnl = order.pnl or 0
                    new_fee = order.fee or 0
                    pnl_delta = new_pnl - old_pnl
                    fee_delta = new_fee - old_fee

                    # 同时更新 Position（只累加增量）
                    if order.position_id and (pnl_delta != 0 or fee_delta != 0):
                        position = (await db.execute(
                            select(HLCopyPosition).where(HLCopyPosition.id == order.position_id)
                        )).scalar_one_or_none()
                        if position:
                            if fee_delta != 0:
                                position.total_fee = (position.total_fee or 0) + fee_delta
                                logger.debug(f"Position {position.id} 手续费增量: +{fee_delta:.4f}")

                            if pnl_delta != 0:
                                position.realized_pnl = (position.realized_pnl or 0) + pnl_delta
                                logger.debug(f"Position {position.id} 盈亏增量: +{pnl_delta:.2f}")

                    # 更新用户余额（使用净盈亏增量）
                    net_pnl_delta = pnl_delta - fee_delta
                    if net_pnl_delta != 0:
                        # 重新获取用户并加锁
                        user_locked = (await db.execute(
                            select(HLUser).where(HLUser.id == user.id).with_for_update()
                        )).scalar_one_or_none()

                        if user_locked:
                            user_locked.binance_balance = (user_locked.binance_balance or 0) + net_pnl_delta

                    updated_count += 1
                    logger.debug(f"更新: trade_id={order.id}, fee={new_fee:.4f}, pnl={new_pnl:.2f}, 净盈亏增量={net_pnl_delta:.2f}")

            # 5. 更新last_trade_id到Redis（7天过期）
            if max_trade_id > (last_trade_id or 0):
                await redis_client.setex(redis_key, 7 * 24 * 3600, str(max_trade_id))

        return updated_count


    async def _sync_tpsl_order_status(self) -> int:
        """同步止盈止损订单状态"""
        updated_count = 0

        async with AsyncSessionLocal() as db:
            try:
                pending_tpsl = (await db.execute(
                    select(HLCopyTrade).where(
                        and_(
                            HLCopyTrade.status == 'pending',
                            HLCopyTrade.order_type.in_(['TakeProfit', 'StopLoss']),
                            HLCopyTrade.binance_order_id.isnot(None),
                            ~HLCopyTrade.binance_order_id.like('DEMO_%')
                        )
                    ).limit(50)
                )).scalars().all()

                partially_filled = (await db.execute(
                    select(HLCopyTrade).where(
                        and_(
                            HLCopyTrade.status == 'executed',
                            HLCopyTrade.executed_at.is_(None),
                            HLCopyTrade.order_type.in_(['TakeProfit', 'StopLoss']),
                            HLCopyTrade.binance_order_id.isnot(None),
                            ~HLCopyTrade.binance_order_id.like('DEMO_%')
                        )
                    ).limit(20)
                )).scalars().all()

                all_tpsl = pending_tpsl + partially_filled

                if not all_tpsl:
                    return 0

                logger.info(f"待同步止盈止损订单: {len(pending_tpsl)} 条待触发, {len(partially_filled)} 条部分成交")

                trades_by_user: Dict[int, List[Tuple[HLCopyTrade, Optional[HLCopyConfig]]]] = {}
                for trade in all_tpsl:
                    config = (await db.execute(
                        select(HLCopyConfig).where(HLCopyConfig.id == trade.config_id)
                    )).scalar_one_or_none()
                    if config:
                        if getattr(config, "execution_mode", CopyExecutionMode.BINANCE.value) == CopyExecutionMode.HYPERLIQUID_AGENT.value:
                            logger.info(
                                f"跳过 Binance 止盈止损同步: trade_id={trade.id}, config_id={config.id}, "
                                f"execution_mode={CopyExecutionMode.HYPERLIQUID_AGENT.value}"
                            )
                            continue
                        user_id = config.user_id
                        if user_id not in trades_by_user:
                            trades_by_user[user_id] = []
                        trades_by_user[user_id].append((trade, config))

                for user_id, user_trades in trades_by_user.items():
                    try:
                        user = (await db.execute(
                            select(HLUser).where(HLUser.id == user_id)
                        )).scalar_one_or_none()
                        if not user or not user.binance_api_key:
                            continue

                        if user.is_demo:
                            logger.debug(f"[DEMO] 跳过用户 {user_id} 的止盈止损同步（Demo用户）")
                            continue

                        api_key = encryption_service.decrypt_if_needed(user.binance_api_key)
                        api_secret = encryption_service.decrypt_if_needed(user.binance_api_secret)

                        binance_service = BinanceService()
                        await binance_service.initialize()

                        try:
                            for trade, config in user_trades:
                                try:
                                    await self._configure_binance_service_for_config(db, config, binance_service)
                                    order = None
                                    order_status = None

                                    try:
                                        async with WeightContext('get_algo_order', is_background=True):
                                            open_algo_orders = await binance_service._make_request(
                                                'GET',
                                                '/fapi/v1/openAlgoOrders',
                                                params={},
                                                signed=True,
                                                api_key=api_key,
                                                secret_key=api_secret
                                            )

                                        order_found = False
                                        for o in (open_algo_orders or []):
                                            if str(o.get('algoId')) == str(trade.binance_order_id):
                                                order_found = True
                                                order_status = o.get('algoStatus', 'NEW')
                                                order = o
                                                break

                                        if not order_found:
                                            async with WeightContext('get_all_algo_orders', is_background=True):
                                                all_algo_orders = await binance_service._make_request(
                                                    'GET',
                                                    '/fapi/v1/allAlgoOrders',
                                                    params={
                                                        'symbol': trade.symbol,
                                                        'limit': 50
                                                    },
                                                    signed=True,
                                                    api_key=api_key,
                                                    secret_key=api_secret
                                                )

                                            for o in (all_algo_orders or []):
                                                if str(o.get('algoId')) == str(trade.binance_order_id):
                                                    order = o
                                                    order_status = o.get('algoStatus')
                                                    break

                                            if not order:
                                                logger.info(f"止盈止损订单 {trade.binance_order_id} 未找到，标记为取消")
                                                trade.status = 'cancelled'
                                                updated_count += 1
                                                continue

                                    except Exception as e:
                                        logger.warning(f"查询止盈止损订单 {trade.binance_order_id} 失败: {e}")
                                        continue

                                    if not order_status:
                                        continue

                                    logger.debug(f"止盈止损订单 {trade.binance_order_id} 状态: {order_status}")

                                    if order_status in ['FILLED', 'TRIGGERED']:
                                        trade.status = 'executed'
                                        trade.executed_at = datetime.now()
                                        trade.executed_quantity = float(order.get('executedQty', 0) or trade.size)
                                        trade.entry_price = float(order.get('avgPrice', 0) or trade.price)
                                        trade.order_value = trade.executed_quantity * trade.entry_price

                                        if trade.position_id:
                                            position = (await db.execute(
                                                select(HLCopyPosition).where(HLCopyPosition.id == trade.position_id)
                                            )).scalar_one_or_none()
                                            if position and position.status == 'open':
                                                position.status = 'closed'
                                                position.closed_at = datetime.now()
                                                position.avg_exit_price = trade.entry_price

                                                if position.avg_entry_price:
                                                    if position.side == 'LONG':
                                                        pnl = (trade.entry_price - position.avg_entry_price) * trade.executed_quantity
                                                    else:
                                                        pnl = (position.avg_entry_price - trade.entry_price) * trade.executed_quantity
                                                    position.realized_pnl = pnl

                                                if position.opened_at:
                                                    duration = datetime.now() - position.opened_at.replace(tzinfo=None)
                                                    days = duration.days
                                                    hours = duration.seconds // 3600
                                                    minutes = (duration.seconds % 3600) // 60
                                                    position.holding_time = f"{days}d {hours}h {minutes}m"

                                                logger.info(f"止盈止损触发平仓: position_id={position.id}, type={trade.order_type}")

                                        updated_count += 1
                                        logger.info(f"止盈止损订单已成交: trade_id={trade.id}, type={trade.order_type}")

                                    elif order_status in ['CANCELED', 'EXPIRED', 'REJECTED']:
                                        trade.status = 'cancelled'
                                        updated_count += 1
                                        logger.info(f"止盈止损订单已取消: trade_id={trade.id}, status={order_status}")

                                    elif order_status == 'PARTIALLY_FILLED':
                                        trade.executed_quantity = float(order.get('executedQty', 0) or trade.executed_quantity or 0)
                                        trade.executed_at = datetime.now()
                                        updated_count += 1
                                        logger.info(f"止盈止损订单部分成交: trade_id={trade.id}, executedQty={trade.executed_quantity}")

                                except Exception as e:
                                    logger.warning(f"查询止盈止损订单 {trade.binance_order_id} 失败: {e}")
                                    continue

                        finally:
                            await binance_service.close(caller="copy_trade_tpsl_sync")

                    except Exception as e:
                        logger.exception(f"处理用户 {user_id} 的止盈止损订单失败: {e}")
                        continue

                await db.commit()

            except Exception as e:
                logger.exception(f"同步止盈止损订单状态失败: {e}")
                await db.rollback()

        return updated_count


async def check_risk_trigger(
    user_id: int,
    db: AsyncSession,
    current_balance: float
) -> Optional[dict]:
    """
    检查是否触发总止盈/总止损
    返回: {
        "trigger_type": "total_tp" | "total_sl",
        "pnl_percent": float,
        "balance_before": float,
        "balance_after": float
    }
    如果未触发返回 None
    """
    # 获取风控配置
    config = (await db.execute(
        select(AccountRiskConfig).where(AccountRiskConfig.user_id == user_id)
    )).scalar_one_or_none()

    if not config:
        return None

    # 检查是否已暂停（手动恢复前不再触发）
    if config.is_risk_paused:
        return None

    # 需要有初始权益和止盈止损设置
    if not config.initial_balance or config.initial_balance <= 0:
        return None

    # 计算当前收益率
    pnl_percent = (current_balance - config.initial_balance) / config.initial_balance * 100

    trigger_type = None

    # 检查总止盈
    if config.total_take_profit and config.total_take_profit > 0:
        if pnl_percent >= config.total_take_profit:
            trigger_type = "total_tp"

    # 检查总止损
    if config.total_stop_loss and config.total_stop_loss > 0:
        if pnl_percent <= -config.total_stop_loss:
            trigger_type = "total_sl"

    if not trigger_type:
        return None

    # 记录触发前的余额
    balance_before = config.initial_balance

    # 记录触发历史
    history = RiskTriggerHistory(
        user_id=user_id,
        trigger_type=trigger_type,
        pnl_percent=pnl_percent,
        balance_before=balance_before,
        balance_after=current_balance,
        triggered_at=datetime.now(timezone.utc),
        positions_closed=[]
    )
    db.add(history)

    # 更新配置
    config.last_triggered_at = datetime.now(timezone.utc)

    # 总止损：暂停跟单
    if trigger_type == "total_sl":
        config.is_risk_paused = True

    # 触发后重置初始权益
    config.initial_balance = current_balance

    await db.commit()

    return {
        "trigger_type": trigger_type,
        "pnl_percent": pnl_percent,
        "balance_before": balance_before,
        "balance_after": current_balance
    }


# 全局单例
_copy_trade_commission_service: Optional[CopyTradeCommissionService] = None


def get_copy_trade_commission_service() -> CopyTradeCommissionService:
    """获取跟单手续费同步服务单例"""
    global _copy_trade_commission_service
    if _copy_trade_commission_service is None:
        _copy_trade_commission_service = CopyTradeCommissionService()
    return _copy_trade_commission_service
