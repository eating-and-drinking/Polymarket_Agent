"""手续费智能更新服务"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import List, Tuple
from sqlalchemy import and_
from app.core.database import SessionLocal
from app.models.models import Order, TradingAccount
from app.services.binance.trading_service import BinanceService
from app.core.rate_limiter_integration import WeightContext
from app.utils.logger import setup_logger
from fastapi import HTTPException

logger = setup_logger(__name__)


class CommissionUpdateService:
    """手续费智能更新服务 """
    
    def __init__(self):
        self.task = None
        self.is_running = False
        self.binance_service = None           # 持久的BinanceService实例
        self.commission_interval = 60         # 60秒检查一次手续费
        self.order_sync_intervals = {
            'new': 120,
            'medium': 600,
            'old': 1800
        }
        self.sleep_interval = 300             # 无任务时休眠5分钟
        self.max_idle_checks = 3              # 连续3次无任务后完全停止（共15分钟）
        self.loop_counter = 0                 # 循环计数器
        self.last_sync_time = 0               # 上次同步挂单的时间戳
    
    async def ensure_started(self):
        """确保服务已启动"""
        if not self.is_running:
            await self.start()
    
    async def start(self):
        """启动后台更新任务"""
        if self.is_running:
            logger.info("手续费更新服务已在运行，跳过重复启动")
            return
        
        # 初始化持久的BinanceService实例
        if self.binance_service is None:
            self.binance_service = BinanceService()
            await self.binance_service.initialize()
            logger.debug("Commission服务的BinanceService已初始化")
        
        self.is_running = True
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run_loop())
            logger.info("订单智能同步服务已启动")
    
    async def stop(self):
        """停止后台更新任务"""
        self.is_running = False
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        
        # 关闭持久的BinanceService实例
        if self.binance_service:
            await self.binance_service.close(caller="commission_service_shutdown")
            self.binance_service = None
            
        logger.info("手续费更新服务已停止")
    
    async def _rebuild_binance_service(self):
        """重建 BinanceService 实例（异常恢复）"""
        try:
            if self.binance_service:
                await self.binance_service.close(caller="rebuild")
        except Exception as e:
            logger.warning(f"关闭旧BinanceService失败: {e}")
        
        self.binance_service = BinanceService()
        await self.binance_service.initialize()
        logger.info("BinanceService 已重建")
    
    async def _run_loop(self):
        """主循环 - 分级智能检查"""
        idle_count = 0
        self.last_sync_time = time.time()
        last_health_check = time.time()
        health_check_interval = 300
        
        logger.info("订单智能同步服务已启动")
        
        try:
            while self.is_running:
                try:
                    self.loop_counter += 1
                    current_time = time.time()
                    
                    # 定期健康检查
                    if current_time - last_health_check > health_check_interval:
                        if self.binance_service and self.binance_service.session and self.binance_service.session.closed:
                            logger.warning("健康检查发现session已关闭，重建BinanceService")
                            await self._rebuild_binance_service()
                        last_health_check = current_time
                    synced_count = 0
                    updated_count = 0
                    
                    # 1. 手续费检查（每60秒固定执行）
                    updated_count = await self.update_pending_commissions()
                    
                    # 2. 挂单状态同步（根据订单年龄分级检查）
                    # 计算下次同步需要的最小间隔
                    min_sync_interval = await self._get_min_sync_interval()
                    time_since_last_sync = current_time - self.last_sync_time
                    
                    if time_since_last_sync >= min_sync_interval:
                        synced_count = await self.sync_pending_orders()
                        self.last_sync_time = current_time
                    
                    # 只在有实际更新时打印日志
                    if synced_count > 0:
                        logger.info(f"已同步 {synced_count} 个订单状态")
                    if updated_count > 0:
                        logger.info(f"已更新 {updated_count} 个订单手续费")
                    
                    # 检查数据库是否还有待处理任务
                    def _sync_check_pending() -> Tuple[int, int]:
                        db = SessionLocal()
                        try:
                            time_threshold_commission = datetime.now(timezone.utc) - timedelta(days=3)
                            pending_commission = db.query(Order).filter(
                                and_(
                                    Order.status == 'FILLED',
                                    Order.commission == 0.0,
                                    Order.binance_order_id.isnot(None),
                                    (Order.updated_at >= time_threshold_commission) | (Order.updated_at.is_(None))
                                )
                            ).count()

                            time_threshold_sync = datetime.now(timezone.utc) - timedelta(days=7)
                            pending_sync = db.query(Order).filter(
                                and_(
                                    Order.status.in_(['NEW', 'PARTIALLY_FILLED']),
                                    Order.binance_order_id.isnot(None),
                                    Order.created_at >= time_threshold_sync
                                )
                            ).count()

                            return pending_commission, pending_sync
                        finally:
                            db.close()

                    pending_commission, pending_sync = await asyncio.to_thread(_sync_check_pending)
                    total_pending = pending_commission + pending_sync
                    
                    if synced_count > 0 or updated_count > 0:
                        idle_count = 0  # 有实际更新，重置空闲计数
                    
                    # 决定等待时间
                    if total_pending > 0:
                        # 有待处理任务，继续正常循环
                        idle_count = 0
                        # 心跳日志：每10次循环打印一次
                        if self.loop_counter % 10 == 0:
                            logger.debug(f"服务运行中（待处理：手续费{pending_commission}个，挂单{pending_sync}个）")
                        await asyncio.sleep(self.commission_interval)  # 60秒
                    else:
                        # 没有待处理任务，进入休眠
                        idle_count += 1
                        if idle_count == 1:
                            logger.info(f"无待处理同步任务（CFC），进入休眠模式（{self.sleep_interval//60}分钟）")
                        
                        if idle_count >= self.max_idle_checks:
                            logger.info(f"连续{self.max_idle_checks}次无任务，服务自动休眠")
                            self.is_running = False
                            break
                        
                        await asyncio.sleep(self.sleep_interval)  # 5分钟
                
                except Exception as e:
                    logger.exception(f"服务循环异常: {e}")
                    await asyncio.sleep(5)
        
        except asyncio.CancelledError:
            logger.debug("服务任务被取消")
        finally:
            self.is_running = False
            logger.info("订单智能同步服务已停止")
    
    async def _get_min_sync_interval(self) -> int:
        """根据数据库中待同步订单的年龄，计算最小同步间隔 """

        def _sync_get_interval() -> int:
            db = SessionLocal()
            try:
                now = datetime.now(timezone.utc)

                new_threshold = now - timedelta(hours=2)
                has_new = db.query(Order).filter(
                    and_(
                        Order.status.in_(['NEW', 'PARTIALLY_FILLED']),
                        Order.binance_order_id.isnot(None),
                        Order.created_at >= new_threshold
                    )
                ).first() is not None

                if has_new:
                    return self.order_sync_intervals['new']

                medium_threshold = now - timedelta(hours=24)
                has_medium = db.query(Order).filter(
                    and_(
                        Order.status.in_(['NEW', 'PARTIALLY_FILLED']),
                        Order.binance_order_id.isnot(None),
                        Order.created_at >= medium_threshold,
                        Order.created_at < new_threshold
                    )
                ).first() is not None

                if has_medium:
                    return self.order_sync_intervals['medium']

                old_threshold = now - timedelta(days=7)
                has_old = db.query(Order).filter(
                    and_(
                        Order.status.in_(['NEW', 'PARTIALLY_FILLED']),
                        Order.binance_order_id.isnot(None),
                        Order.created_at >= old_threshold,
                        Order.created_at < medium_threshold
                    )
                ).first() is not None

                if has_old:
                    return self.order_sync_intervals['old']

                return self.commission_interval

            finally:
                db.close()

        try:
            return await asyncio.to_thread(_sync_get_interval)
        except Exception as e:
            logger.warning(f"计算同步间隔失败，使用默认值: {e}")
            return self.commission_interval
    
    async def update_pending_commissions(self) -> int:
        """批量更新待处理的手续费 """
        db = SessionLocal()
        updated_count = 0

        try:
            time_threshold = datetime.now(timezone.utc) - timedelta(days=3)
            pending_orders = db.query(Order).filter(
                and_(
                    Order.status == 'FILLED',
                    Order.commission == 0.0,
                    Order.binance_order_id.isnot(None),
                    (Order.updated_at >= time_threshold) | (Order.updated_at.is_(None))
                )
            ).limit(100).all()

            if not pending_orders:
                return 0

            orders_by_account = {}
            for order in pending_orders:
                if order.account_id not in orders_by_account:
                    orders_by_account[order.account_id] = []
                orders_by_account[order.account_id].append(order)

            for account_id, orders in orders_by_account.items():
                account = db.query(TradingAccount).filter(
                    TradingAccount.id == account_id
                ).first()

                if not account:
                    continue

                if self.binance_service is None:
                    logger.error("BinanceService 未初始化")
                    continue

                count = await self._update_account_orders_async(
                    account, orders, db, self.binance_service
                )
                updated_count += count

            db.commit()
            return updated_count

        except Exception as e:
            logger.exception(f"批量更新手续费失败: {e}")
            db.rollback()
            return 0
        finally:
            db.close()
    
    async def sync_pending_orders(self):
        """同步所有类型订单的状态（NEW/PARTIALLY_FILLED -> FILLED/CANCELLED）"""
        return await self._sync_pending_orders_async()

    async def _sync_pending_orders_async(self) -> int:
        """异步版本：同步所有类型订单的状态"""
        db = SessionLocal()
        synced_count = 0

        try:
            time_threshold = datetime.now(timezone.utc) - timedelta(days=7)

            pending_orders = db.query(Order).filter(
                and_(
                    Order.status.in_(['NEW', 'PARTIALLY_FILLED']),
                    Order.binance_order_id.isnot(None),
                    Order.created_at >= time_threshold
                )
            ).limit(100).all()

            if not pending_orders:
                return 0

            orders_by_account = {}
            for order in pending_orders:
                if order.account_id not in orders_by_account:
                    orders_by_account[order.account_id] = []
                orders_by_account[order.account_id].append(order)

            total_orders = sum(len(orders) for orders in orders_by_account.values())
            batch_size = min(total_orders, 5) if total_orders > 0 else 5

            logger.debug(f"订单同步：共{total_orders}个订单，使用{batch_size}并发")

            async def sync_single_order(order, account):
                try:
                    try:
                        async with WeightContext('get_order', is_background=True):
                            order_info = await self.binance_service.get_order(
                                symbol=order.symbol,
                                order_id=order.binance_order_id,
                                api_key=account.api_key,
                                secret_key=account.secret_key
                            )
                    except HTTPException as e:
                        if e.status_code == 429:
                            logger.debug(f"订单同步配额不足，跳过订单{order.binance_order_id}")
                            return None
                        raise

                    old_status = order.status
                    new_status = order_info['status']

                    if old_status != new_status:
                        order.status = new_status
                        order.filled_qty = float(order_info.get('executedQty', 0))

                        if order_info.get('avgPrice'):
                            order.avg_price = float(order_info['avgPrice'])

                        if new_status == 'FILLED' and not order.executed_at:
                            order.executed_at = datetime.now(timezone.utc)

                        logger.debug(f"订单 {order.binance_order_id}: {old_status} -> {new_status}")
                        return True

                    return False

                except Exception as e:
                    logger.debug(f"查询订单 {order.binance_order_id} 状态失败: {e}")
                    return None

            all_tasks = []
            for account_id, orders in orders_by_account.items():
                account = db.query(TradingAccount).filter(
                    TradingAccount.id == account_id
                ).first()

                if not account:
                    continue

                for order in orders:
                    all_tasks.append((order, account))

            for batch_start in range(0, len(all_tasks), batch_size):
                batch = all_tasks[batch_start:batch_start + batch_size]

                tasks = [sync_single_order(order, account) for order, account in batch]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                for result in results:
                    if result is True:
                        synced_count += 1

            db.commit()
            return synced_count

        except Exception as e:
            logger.exception(f"批量同步订单状态失败: {e}")
            db.rollback()
            return 0
        finally:
            db.close()
    
    async def _update_account_orders_async(
        self,
        account: TradingAccount,
        orders: List[Order],
        db,
        binance_service: "BinanceService"
    ) -> int:
        """异步版本：更新单个账号的订单手续费"""
        updated_count = 0

        try:
            orders_by_symbol = {}
            for order in orders:
                if order.symbol not in orders_by_symbol:
                    orders_by_symbol[order.symbol] = []
                orders_by_symbol[order.symbol].append(order)

            batch_size_commission = 5
            symbols_list = list(orders_by_symbol.items())

            async def query_symbol_trades(symbol, symbol_orders):
                try:
                    earliest_time = min(o.created_at for o in symbol_orders)
                    start_time = int((earliest_time - timedelta(hours=1)).timestamp() * 1000)

                    try:
                        async with WeightContext('get_account_trades', is_background=True):
                            trades = await binance_service.get_account_trades(
                                symbol=symbol,
                                api_key=account.api_key,
                                secret_key=account.secret_key,
                                start_time=start_time,
                                limit=1000
                            )
                    except HTTPException as e:
                        if e.status_code == 429:
                            logger.info(f"手续费查询配额不足，跳过交易对{symbol}")
                            return {'success': False, 'symbol': symbol}
                        raise

                    return {
                        'success': True,
                        'symbol': symbol,
                        'trades': trades,
                        'symbol_orders': symbol_orders
                    }

                except Exception as e:
                    logger.exception(f"查询交易对{symbol}手续费失败: {e}")
                    return {'success': False, 'symbol': symbol}

            for batch_start in range(0, len(symbols_list), batch_size_commission):
                batch = symbols_list[batch_start:batch_start + batch_size_commission]

                tasks = [query_symbol_trades(symbol, orders) for symbol, orders in batch]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                for result in results:
                    if isinstance(result, Exception):
                        logger.error(f"手续费查询异常: {result}")
                        continue

                    if not result.get('success') or not result.get('trades'):
                        continue

                    symbol = result['symbol']
                    trades = result['trades']
                    symbol_orders = result['symbol_orders']

                    if not trades:
                        logger.debug(f"账号 {account.account_name} {symbol} 暂无成交记录")
                        continue

                    trades_by_order = {}
                    for trade in trades:
                        order_id = str(trade['orderId'])
                        if order_id not in trades_by_order:
                            trades_by_order[order_id] = []
                        trades_by_order[order_id].append(trade)

                    for order in symbol_orders:
                        if order.binance_order_id in trades_by_order:
                            order_trades = trades_by_order[order.binance_order_id]

                            total_commission = sum(
                                abs(float(t['commission'])) for t in order_trades if t.get('commission')
                            )
                            commission_asset = order_trades[0]['commissionAsset']

                            order.commission = total_commission
                            order.commission_asset = commission_asset

                            if order.is_close_order and order_trades:
                                realized_pnl = order_trades[0].get('realizedPnl')
                                if realized_pnl:
                                    order.realized_pnl = float(realized_pnl)

                            updated_count += 1

                            logger.debug(
                                f"更新订单 {order.binance_order_id} 手续费: "
                                f"{total_commission} {commission_asset}"
                            )

                    await asyncio.sleep(0.2)

            return updated_count

        except Exception as e:
            logger.exception(f"更新账号 {account.account_name} 订单手续费失败: {e}")
            return 0


# 全局实例
commission_service = CommissionUpdateService()
