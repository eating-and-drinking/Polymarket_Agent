"""
交易统计 API 端点
以每次平仓操作为统计单位，展示已实现盈亏
"""
import math
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import joinedload
from collections import defaultdict
from app.core.database import get_async_db
from app.api.endpoints.auth import get_current_active_user
from app.models.models import User, Order, TradingAccount
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


@router.get("/statistics")
async def get_trade_statistics(
    batch_order_id: Optional[str] = None,
    account_id: Optional[int] = None,
    team_leader_id: Optional[int] = None,
    symbol: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取交易统计数据（以每次平仓操作为一条记录，展示该次平仓实现的盈亏）"""
    if team_leader_id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以按团队长筛选")

    close_orders_query = select(Order).filter(
        ((Order.original_order_id.isnot(None)) | (Order.is_close_order == True)),
        Order.status == 'FILLED'
    )

    if account_id:
        result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
        account = result.scalar_one_or_none()
        if account:
            if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
                raise HTTPException(status_code=403, detail="权限不足：您只能查看自己管理账号的数据")
            close_orders_query = close_orders_query.filter(Order.account_id == account_id)

    if team_leader_id:
        result = await db.execute(
            select(TradingAccount.id).filter(
                (TradingAccount.team_leader_id == team_leader_id) |
                (TradingAccount.user_id == team_leader_id)
            )
        )
        team_leader_account_ids = result.scalars().all()
        team_leader_account_ids = list(team_leader_account_ids)
        if team_leader_account_ids:
            close_orders_query = close_orders_query.filter(Order.account_id.in_(team_leader_account_ids))
        else:
            return {'trades': [], 'total': 0, 'skip': skip, 'limit': limit}

    if symbol:
        close_orders_query = close_orders_query.filter(Order.symbol == symbol)

    if batch_order_id:
        close_orders_query = close_orders_query.filter(
            (Order.batch_order_id == batch_order_id) | (Order.order_id == batch_order_id)
        )

    if not current_user.is_admin:
        result = await db.execute(
            select(TradingAccount.id).filter(
                (TradingAccount.team_leader_id == current_user.id) |
                (TradingAccount.user_id == current_user.id)
            )
        )
        user_account_ids = result.scalars().all()
        user_account_ids = list(user_account_ids)
        if not user_account_ids:
            return {'trades': [], 'total': 0, 'skip': skip, 'limit': limit}
        close_orders_query = close_orders_query.filter(Order.account_id.in_(user_account_ids))

    close_orders_query = close_orders_query.order_by(Order.created_at.desc())

    # Get total count
    count_query = select(func.count()).select_from(close_orders_query.subquery())
    total_count = await db.scalar(count_query) or 0

    close_orders_query = close_orders_query.offset(skip).limit(limit)
    result = await db.execute(
        close_orders_query.options(
            joinedload(Order.account).joinedload(TradingAccount.user)
        )
    )
    close_orders = result.scalars().unique().all()

    if close_orders:
        account_symbols = set()
        for order in close_orders:
            account_symbols.add((order.account_id, order.symbol))

        account_ids = list(set(o.account_id for o in close_orders))
        symbols = list(set(o.symbol for o in close_orders))

        # Get all open orders
        result = await db.execute(
            select(Order).filter(
                Order.account_id.in_(account_ids),
                Order.symbol.in_(symbols),
                Order.original_order_id.is_(None),
                ((Order.is_close_order == False) | (Order.is_close_order.is_(None))),
                Order.status == 'FILLED'
            ).order_by(Order.account_id, Order.symbol, Order.created_at.asc())
        )
        all_open_orders = result.scalars().all()

        # Get all close orders for FIFO
        result = await db.execute(
            select(Order).filter(
                Order.account_id.in_(account_ids),
                Order.symbol.in_(symbols),
                ((Order.original_order_id.isnot(None)) | (Order.is_close_order == True)),
                Order.status == 'FILLED'
            ).order_by(Order.account_id, Order.symbol, Order.created_at.asc())
        )
        all_close_orders_for_fifo = result.scalars().all()

        open_orders_dict = defaultdict(list)
        for order in all_open_orders:
            key = (order.account_id, order.symbol)
            open_orders_dict[key].append(order)

        close_orders_dict = defaultdict(list)
        for order in all_close_orders_for_fifo:
            key = (order.account_id, order.symbol)
            close_orders_dict[key].append(order)

    trade_stats = []

    for close_order in close_orders:
        account = close_order.account
        if not account:
            continue

        team_leader = account.user
        team_leader_name = team_leader.username if team_leader else '-'

        key = (close_order.account_id, close_order.symbol)

        open_orders = [o for o in open_orders_dict[key] if o.created_at <= close_order.created_at]

        previous_close_orders = [o for o in close_orders_dict[key] if o.created_at < close_order.created_at]

        total_closed_qty = sum(o.filled_qty for o in previous_close_orders if o.filled_qty) or 0

        # 使用FIFO原则，计算本次平仓对应的开仓成本
        remaining_qty = close_order.filled_qty or 0
        matched_opens = []
        cumulative_closed = 0

        for open_order in open_orders:
            if remaining_qty <= 0:
                break

            open_qty = open_order.filled_qty or 0

            if cumulative_closed < total_closed_qty:
                consumed_by_previous = min(open_qty, total_closed_qty - cumulative_closed)
                cumulative_closed += open_qty
                available_qty = open_qty - consumed_by_previous
            else:
                available_qty = open_qty
                cumulative_closed += open_qty

            if available_qty > 0:
                used_qty = min(available_qty, remaining_qty)
                matched_opens.append({
                    'order': open_order,
                    'qty': used_qty,
                    'price': open_order.avg_price
                })
                remaining_qty -= used_qty

        # 计算开仓参考信息（匹配到的开仓的加权均价）
        if matched_opens:
            total_open_qty = sum(m['qty'] for m in matched_opens)
            total_open_cost = sum(m['price'] * m['qty'] for m in matched_opens if m['price'])
            open_side = matched_opens[0]['order'].side
            open_price = total_open_cost / total_open_qty if total_open_qty > 0 else None
            open_qty = total_open_qty
            open_leverage = matched_opens[0]['order'].leverage
        else:
            # 未找到匹配的开仓订单（可能是手动在Binance开的仓），根据平仓方向推断开仓方向
            if close_order.side == 'SELL':
                open_side = 'BUY'
            elif close_order.side == 'BUY':
                open_side = 'SELL'
            else:
                open_side = 'UNKNOWN'

            open_price = None
            open_qty = None
            open_leverage = None

            logger.warning(
                f"统计订单 ID:{close_order.id} 未找到匹配的开仓订单，"
                f"推断开仓方向为 {open_side}（平仓方向: {close_order.side}）"
            )

        # 计算已实现盈亏（基于数据库中的开仓记录手动计算）
        realized_pnl = 0.0

        if open_price and close_order.avg_price and close_order.filled_qty:
            if open_side == 'BUY':
                price_pnl = (close_order.avg_price - open_price) * close_order.filled_qty
            else:
                price_pnl = (open_price - close_order.avg_price) * close_order.filled_qty

            open_commission = sum(m['order'].commission or 0.0 for m in matched_opens)
            close_commission = close_order.commission or 0.0
            total_commission = open_commission + close_commission

            realized_pnl = price_pnl - total_commission

            # 盈亏精度处理：负数四舍五入，正数直接截断
            if realized_pnl < 0:
                realized_pnl = round(realized_pnl, 4)
            else:
                realized_pnl = math.floor(realized_pnl * 10000) / 10000
        else:
            realized_pnl = 0.0
            logger.warning(f"订单 {close_order.id} 无法计算盈亏：缺少开仓价格或平仓价格")

        # 将BUY/SELL转换为开多/开空/平多/平空
        if open_side == 'BUY':
            open_side_display = '开多'
        elif open_side == 'SELL':
            open_side_display = '开空'
        else:
            open_side_display = open_side

        if close_order.side == 'SELL':
            close_side_display = '平多'
        elif close_order.side == 'BUY':
            close_side_display = '平空'
        else:
            close_side_display = close_order.side

        open_commission = sum(m['order'].commission or 0.0 for m in matched_opens) if matched_opens else 0.0
        close_commission = close_order.commission or 0.0
        total_commission_value = open_commission + close_commission

        trade_stat = {
            'id': close_order.id,
            'batch_order_id': close_order.batch_order_id or close_order.order_id,
            'symbol': close_order.symbol,
            'account_id': account.id,
            'account_name': account.account_name,
            'team_leader_id': account.user_id,
            'team_leader_name': team_leader_name,
            'open_side': open_side_display,
            'open_price': open_price,
            'open_qty': open_qty,
            'open_leverage': open_leverage,
            'close_side': close_side_display,
            'close_price': close_order.avg_price,
            'close_qty': close_order.filled_qty,
            'close_time': close_order.created_at.isoformat() if close_order.created_at else None,
            'total_commission': total_commission_value,
            'realized_pnl': realized_pnl
        }
        trade_stats.append(trade_stat)

    return {
        'trades': trade_stats,
        'total': total_count,
        'skip': skip,
        'limit': limit
    }
