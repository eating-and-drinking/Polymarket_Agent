"""手续费同步服务 - 使用 CCXT 统一管理手续费、盈亏、止盈止损状态的同步"""

from typing import Optional, Dict, List
from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import HLCopyTrade, HLCopyConfig
from app.services.exchange.base import ExchangeAdapter
from app.utils.logger import setup_logger
from sqlalchemy import select

logger = setup_logger(__name__)


class CommissionSyncer:
    """手续费同步服务 - 使用 CCXT

    负责：
    1. 同步交易手续费和盈亏
    2. 同步止盈止损订单状态
    3. 智能轮询间隔
    """

    def __init__(self, adapter: ExchangeAdapter):
        self._adapter = adapter

    async def sync_commissions(
        self,
        user_id: int,
        symbol: str,
        since_timestamp: Optional[int] = None
    ) -> int:
        """同步手续费和盈亏

        Args:
            user_id: 用户 ID
            symbol: 交易对
            since_timestamp: 起始时间戳（毫秒），用于增量获取

        Returns:
            同步更新的数量
        """
        try:
            # 1. 获取成交记录
            # CCXT: fetch_my_trades(symbol, since, limit)
            trades = await self._adapter.fetch_my_trades(
                symbol=symbol,
                since=since_timestamp,
                limit=1000
            )

            if not trades:
                return 0

            # 2. 过滤新交易 (从 since_timestamp 之后)
            new_trades = []
            for trade in trades:
                trade_time = trade.get('timestamp')
                if since_timestamp and trade_time:
                    if trade_time >= since_timestamp:
                        new_trades.append(trade)
                else:
                    new_trades.append(trade)

            # 3. 匹配并更新本地记录
            updated_count = 0
            for trade in new_trades:
                await self._update_trade_record(user_id, symbol, trade)
                updated_count += 1

            if updated_count > 0:
                logger.info(f"同步手续费: user={user_id}, symbol={symbol}, count={updated_count}")

            return updated_count

        except Exception as e:
            logger.error(f"同步手续费失败: user={user_id}, symbol={symbol}, error={e}")
            return 0

    async def sync_tpsl_status(
        self,
        pending_orders: List[Dict]
    ) -> int:
        """同步止盈止损订单状态

        Args:
            pending_orders: 待同步的止盈止损订单列表
                           每项包含: order_id, symbol, trigger_price 等

        Returns:
            状态更新的数量
        """
        updated_count = 0

        for order in pending_orders:
            try:
                # 获取订单状态
                status = await self._adapter.get_order(
                    order['order_id'],
                    order['symbol'],
                    is_algo=True
                )

                order_status = status.get('status')

                if order_status in ['FILLED', 'TRIGGERED']:
                    # 触发平仓，更新持仓
                    await self._handle_tpsl_triggered(order, status)
                    updated_count += 1
                    logger.info(f"TP/SL 触发: order_id={order['order_id']}, symbol={order['symbol']}")

                elif order_status in ['CANCELLED', 'EXPIRED']:
                    # 取消/过期
                    await self._handle_tpsl_cancelled(order)
                    updated_count += 1
                    logger.info(f"TP/SL 取消: order_id={order['order_id']}, symbol={order['symbol']}")

                elif order_status == 'PARTIALLY_FILLED':
                    # 部分成交
                    await self._handle_tpsl_partial(order, status)
                    updated_count += 1

            except Exception as e:
                logger.warning(f"同步 TP/SL 状态失败: order_id={order['order_id']}, error={e}")

        return updated_count

    async def calculate_poll_interval(self, order: Dict, current_price: float) -> int:
        """根据 TP/SL 距离市价的百分比智能调整轮询间隔

        Args:
            order: TP/SL 订单
            current_price: 当前市场价格

        Returns:
            轮询间隔（秒）
        """
        trigger_price = order.get('trigger_price', 0)

        if not trigger_price or not current_price:
            return 180  # 默认慢速

        distance_percent = abs(trigger_price - current_price) / current_price

        if distance_percent < 0.01:   # 1% 以内 → 5秒
            return 5
        elif distance_percent < 0.05: # 5% 以内 → 15秒
            return 15
        else:                         # 超过 5% → 180秒
            return 180

    async def get_current_price(self, symbol: str) -> float:
        """获取当前市场价格

        使用 ExchangeAdapter 的 get_current_price 方法
        """
        return await self._adapter.get_current_price(symbol)

    async def _update_trade_record(
        self,
        user_id: int,
        symbol: str,
        trade: Dict
    ):
        """更新本地交易记录

        核心逻辑（从 commission_service.py 迁移）：
        1. 查找匹配的 HLCopyTrade (通过 order_id)
        2. 更新 fee 和 pnl
        3. 更新 Position.realized_pnl
        4. 更新 User.balance

        Args:
            user_id: 用户 ID
            symbol: 交易对
            trade: CCXT 成交记录
        """
        try:
            order_id = str(trade.get('order', ''))
            if not order_id:
                return

            # 1. 查找匹配的 HLCopyTrade
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyTrade).where(
                        HLCopyTrade.binance_order_id == order_id,
                        HLCopyTrade.status.in_(['executed', 'pending'])
                    )
                )
                order = result.scalar_one_or_none()

                if not order:
                    logger.debug(f"未找到匹配的订单: order_id={order_id}")
                    return

                # 2. 提取手续费和盈亏
                commission = abs(float(trade.get('commission', 0)))
                realized_pnl = float(trade.get('realizedPnl', 0))
                commission_asset = trade.get('commissionAsset', 'USDT')

                # 3. 更新 Trade 的手续费
                if commission > 0:
                    order.fee = commission

                # 4. 更新 Trade 的盈亏
                if realized_pnl != 0:
                    order.pnl = realized_pnl

                # 5. 如果是止盈止损触发，更新状态
                if order.order_type in ['TakeProfit', 'StopLoss']:
                    if trade.get('status') == 'closed':
                        order.status = 'filled'
                        # 标记为需要更新持仓
                        order.executed_at = None

                await db.commit()

                logger.debug(
                    f"更新交易记录: order_id={order_id}, "
                    f"fee={commission}, pnl={realized_pnl}"
                )

        except Exception as e:
            logger.error(f"更新交易记录失败: user={user_id}, order_id={order_id}, error={e}")

    async def _handle_tpsl_triggered(self, order: Dict, status: Dict):
        """处理止盈止损触发

        1. 更新订单状态
        2. 关闭/更新持仓
        3. 计算盈亏
        """
        try:
            async with AsyncSessionLocal() as db:
                # 查找订单
                result = await db.execute(
                    select(HLCopyTrade).where(
                        HLCopyTrade.binance_order_id == order['order_id']
                    )
                )
                trade = result.scalar_one_or_none()

                if not trade:
                    return

                # 更新状态
                trade.status = 'filled'
                trade.executed_at = None  # 标记需要重新获取持仓

                # 计算盈亏（如果status中有）
                if status.get('pnl'):
                    trade.pnl = float(status['pnl'])

                await db.commit()

        except Exception as e:
            logger.error(f"处理 TP/SL 触发失败: order_id={order['order_id']}, error={e}")

    async def _handle_tpsl_cancelled(self, order: Dict):
        """处理止盈止损取消

        1. 更新订单状态
        """
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyTrade).where(
                        HLCopyTrade.binance_order_id == order['order_id']
                    )
                )
                trade = result.scalar_one_or_none()

                if trade:
                    trade.status = 'cancelled'
                    await db.commit()

        except Exception as e:
            logger.error(f"处理 TP/SL 取消失败: order_id={order['order_id']}, error={e}")

    async def _handle_tpsl_partial(self, order: Dict, status: Dict):
        """处理止盈止损部分成交

        1. 更新订单状态和已成交数量
        """
        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(HLCopyTrade).where(
                        HLCopyTrade.binance_order_id == order['order_id']
                    )
                )
                trade = result.scalar_one_or_none()

                if trade:
                    # 更新为部分成交状态
                    trade.status = 'partially_filled'
                    # 更新已成交数量（如果有）
                    if status.get('filled'):
                        trade.executed_size = float(status['filled'])
                    await db.commit()

        except Exception as e:
            logger.error(f"处理 TP/SL 部分成交失败: order_id={order['order_id']}, error={e}")
