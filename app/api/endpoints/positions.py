"""
持仓管理API
"""

import asyncio
import random
import string
import time as time_module
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.endpoints.auth import get_current_active_user
from app.api.endpoints.orders import concurrency_semaphore
from app.core.database import get_async_db
from app.core.rate_limiter_integration import WeightContext
from app.models.models import Order, TradingAccount, TradingSymbol, User
from app.utils.logger import setup_logger


def _get_binance_service():
    """延迟导入避免循环依赖"""
    from app import main

    return main.binance_service


logger = setup_logger(__name__)

router = APIRouter()


# 持仓查询专用信号量（wait_if_needed会自动监控weight并等待）
position_query_semaphore = asyncio.Semaphore(15)


class PositionResponse(BaseModel):
    """持仓响应模型"""

    symbol: str
    positionAmt: float
    entryPrice: float
    markPrice: float
    unRealizedProfit: float
    liquidationPrice: float
    leverage: int
    marginType: str
    side: str
    percentage: Optional[float] = None


class PositionCloseData(BaseModel):
    """单个持仓平仓数据"""

    account_id: int
    symbol: str
    side: str  # 'LONG' or 'SHORT'
    quantity: float  # 持仓数量（绝对值）


class ClosePositionRequest(BaseModel):
    """平仓请求模型（旧版：只传账号ID）"""

    account_ids: List[int]


class ClosePositionBatchRequest(BaseModel):
    """批量平仓请求模型（优化版：传递完整持仓数据）"""

    positions: List[PositionCloseData]


@router.get("/all")
async def get_all_positions(
    skip: int = 0,
    limit: int = 0,
    account_ids: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """获取所有账号的持仓（并行优化）- 只返回数据库中已添加的币对"""
    if current_user.is_admin:
        query = select(TradingAccount).filter(TradingAccount.is_active.is_(True))
    else:
        query = select(TradingAccount).filter(
            ((TradingAccount.team_leader_id == current_user.id) | (TradingAccount.user_id == current_user.id)),
            TradingAccount.is_active.is_(True),
        )

    if account_ids:
        try:
            account_id_list = [int(aid.strip()) for aid in account_ids.split(",") if aid.strip()]
            if account_id_list:
                query = query.filter(TradingAccount.id.in_(account_id_list))
        except ValueError:
            raise HTTPException(status_code=400, detail="account_ids 格式错误，应为逗号分隔的数字")

    if limit > 0:
        query = query.offset(skip).limit(limit)

    result = await db.execute(query)
    accounts = result.scalars().all()

    if not accounts:
        return []

    symbol_result = await db.execute(select(TradingSymbol))
    symbols = symbol_result.scalars().all()
    symbol_set = set(s.symbol for s in symbols if s.symbol)

    if not symbol_set:
        return []

    binance_service = _get_binance_service()

    async def fetch_account_positions(account):
        async with position_query_semaphore:
            try:
                async with WeightContext("get_all_positions"):
                    positions = await binance_service.get_all_positions(
                        api_key=account.api_key, secret_key=account.secret_key
                    )

                filtered_positions = []
                for position in positions:
                    if position["symbol"] in symbol_set:
                        position["account_id"] = account.id
                        position["account_name"] = account.account_name
                        filtered_positions.append(position)

                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "success",
                    "positions": filtered_positions,
                }
            except Exception as e:
                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "error",
                    "error": str(e),
                    "positions": [],
                }

    tasks = [fetch_account_positions(account) for account in accounts]
    results = await asyncio.gather(*tasks)

    all_positions = []
    errors = []
    for result in results:
        if result["status"] == "success":
            all_positions.extend(result["positions"])
        else:
            errors.append(
                {"account_id": result["account_id"], "account_name": result["account_name"], "error": result["error"]}
            )

    if errors:
        for error in errors:
            logger.warning(f"获取账号 {error['account_name']}(ID:{error['account_id']}) 持仓失败: {error['error']}")

    return {
        "positions": all_positions,
        "errors": errors,
        "total_accounts": len(accounts),
        "success_count": len(accounts) - len(errors),
    }


@router.get("/{symbol}")
async def get_symbol_position(
    symbol: str,
    account_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """获取特定币对的持仓（并行优化）"""
    if account_id:
        result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
        account = result.scalar_one_or_none()
        if not account:
            raise HTTPException(status_code=404, detail="账号不存在")
        if (
            not current_user.is_admin
            and account.team_leader_id != current_user.id
            and account.user_id != current_user.id
        ):
            raise HTTPException(status_code=403, detail="权限不足")
        accounts = [account]
    else:
        if current_user.is_admin:
            result = await db.execute(select(TradingAccount).filter(TradingAccount.is_active == True))
            accounts = result.scalars().all()
        else:
            result = await db.execute(
                select(TradingAccount).filter(
                    ((TradingAccount.team_leader_id == current_user.id) | (TradingAccount.user_id == current_user.id)),
                    TradingAccount.is_active == True,
                )
            )
            accounts = result.scalars().all()

    async def fetch_account_position(account):
        binance_service = _get_binance_service()
        async with position_query_semaphore:
            try:
                async with WeightContext("get_position_info"):
                    position = await binance_service.get_position_info(
                        symbol=symbol, api_key=account.api_key, secret_key=account.secret_key
                    )

                if position:
                    position["account_id"] = account.id
                    position["account_name"] = account.account_name
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "status": "success",
                        "position": position,
                    }
                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "empty",
                    "position": None,
                }
            except Exception as e:
                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "error",
                    "error": str(e),
                    "position": None,
                }

    tasks = [fetch_account_position(account) for account in accounts]
    results = await asyncio.gather(*tasks)

    positions = []
    errors = []
    for result in results:
        if result["status"] == "success" and result["position"]:
            positions.append(result["position"])
        elif result["status"] == "error":
            errors.append(
                {"account_id": result["account_id"], "account_name": result["account_name"], "error": result["error"]}
            )

    if errors:
        for error in errors:
            logger.warning(
                f"获取账号 {error['account_name']}(ID:{error['account_id']}) 币对 {symbol} 持仓失败: {error['error']}"
            )

    return {
        "positions": positions,
        "errors": errors,
        "total_accounts": len(accounts),
        "success_count": len(accounts) - len(errors),
    }


@router.post("/close/{symbol}", response_model=List)
async def close_symbol_position(
    symbol: str,
    request: ClosePositionRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """平仓（多个账号）"""
    account_ids = request.account_ids

    result = await db.execute(
        select(TradingAccount).filter(TradingAccount.id.in_(account_ids), TradingAccount.is_active == True)
    )
    accounts = result.scalars().all()

    if not accounts:
        raise HTTPException(status_code=404, detail="账号不存在")

    # 检查权限
    if not current_user.is_admin:
        result = await db.execute(select(TradingAccount).filter(TradingAccount.user_id == current_user.id))
        user_accounts = result.scalars().all()
        user_account_ids = [acc.id for acc in user_accounts]
        for account in accounts:
            if account.id not in user_account_ids:
                raise HTTPException(status_code=403, detail="权限不足")

    binance_service = _get_binance_service()
    logger.info(f"平仓 {len(accounts)} 个账号，并发30")

    async def close_account_position(account):
        async with concurrency_semaphore:
            try:
                async with WeightContext("get_position_info"):
                    position_info = await binance_service.get_position_info(
                        symbol=symbol, api_key=account.api_key, secret_key=account.secret_key
                    )

                if not position_info or position_info.get("positionAmt", 0) == 0:
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "status": "skipped",
                        "message": "该账号没有持仓",
                    }

                # 根据持仓方向确定平仓方向：做多(LONG)需要卖出来平仓，做空(SHORT)需要买入来平仓
                position_side = position_info.get("side", "LONG")
                close_side = "SELL" if position_side == "LONG" else "BUY"

                # 平仓前先同步该交易对所有未完成订单的状态，确保FIFO匹配时能找到实际已成交的开仓订单
                result = await db.execute(
                    select(Order).filter(
                        Order.account_id == account.id,
                        Order.symbol == symbol,
                        Order.status.in_(["NEW", "PARTIALLY_FILLED"]),
                        Order.binance_order_id.isnot(None),
                    )
                )
                pending_orders = result.scalars().all()

                if pending_orders:
                    for pending_order in pending_orders:
                        try:
                            async with WeightContext("get_order"):
                                order_detail = await binance_service.get_order(
                                    symbol=symbol,
                                    order_id=pending_order.binance_order_id,
                                    api_key=account.api_key,
                                    secret_key=account.secret_key,
                                )
                            pending_order.status = order_detail.get("status", pending_order.status)
                            pending_order.filled_qty = float(order_detail.get("executedQty", 0))
                            pending_order.avg_price = (
                                float(order_detail.get("avgPrice", 0)) if order_detail.get("avgPrice") else None
                            )
                        except Exception as e:
                            logger.warning(f"同步订单 {pending_order.id} 状态失败: {e}")

                    await db.flush()

                # 使用FIFO原则找到第一笔匹配的开仓订单（用于确定批次号）
                if position_side == "LONG":
                    result = await db.execute(
                        select(Order)
                        .filter(
                            Order.account_id == account.id,
                            Order.symbol == symbol,
                            Order.side == "BUY",
                            Order.status == "FILLED",
                            Order.is_close_order == False,
                        )
                        .order_by(Order.created_at.asc())
                    )
                    all_open_orders = result.scalars().all()
                else:
                    result = await db.execute(
                        select(Order)
                        .filter(
                            Order.account_id == account.id,
                            Order.symbol == symbol,
                            Order.side == "SELL",
                            Order.status == "FILLED",
                            Order.is_close_order == False,
                        )
                        .order_by(Order.created_at.asc())
                    )
                    all_open_orders = result.scalars().all()

                result = await db.execute(
                    select(Order).filter(
                        Order.account_id == account.id,
                        Order.symbol == symbol,
                        Order.is_close_order == True,
                        Order.status == "FILLED",
                    )
                )
                previous_close_orders = result.scalars().all()

                total_closed_qty = sum(o.filled_qty for o in previous_close_orders if o.filled_qty) or 0

                # 使用FIFO找到第一笔被本次平仓消费的开仓订单
                open_order = None
                cumulative_qty = 0
                for order in all_open_orders:
                    order_qty = order.filled_qty or 0
                    cumulative_qty += order_qty

                    # 如果累计数量大于已平仓数量，说明本次平仓会消费这笔开仓
                    if cumulative_qty > total_closed_qty:
                        open_order = order
                        break

                async with WeightContext("close_position"):
                    result = await binance_service.close_position(
                        symbol=symbol, api_key=account.api_key, secret_key=account.secret_key, side=close_side
                    )

                binance_order_id = str(result.get("orderId", ""))
                realized_pnl = result.get("realizedPnl") or result.get("realizedProfit")
                avg_price = result.get("avgPrice")
                executed_qty = result.get("executedQty", 0.0)
                commission = float(result.get("commission", 0.0))
                commission_asset = result.get("commissionAsset")
                order_status = result.get("status", "NEW")

                if order_status != "FILLED" and binance_order_id:
                    try:
                        await asyncio.sleep(0.5)
                        async with WeightContext("get_order"):
                            order_detail = await binance_service.get_order(
                                symbol=symbol,
                                order_id=binance_order_id,
                                api_key=account.api_key,
                                secret_key=account.secret_key,
                            )
                        order_status = order_detail.get("status", order_status)
                        if order_detail.get("avgPrice"):
                            avg_price = order_detail.get("avgPrice")
                        if order_detail.get("executedQty"):
                            executed_qty = order_detail.get("executedQty")
                    except Exception as e:
                        logger.warning(f"账号 {account.account_name} 查询订单状态失败: {e}")

                batch_order_id = None
                if open_order:
                    batch_order_id = open_order.batch_order_id if open_order.batch_order_id else open_order.order_id
                else:
                    random_letters = "".join(random.choices(string.ascii_uppercase, k=3))
                    time_stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
                    batch_order_id = random_letters + time_stamp
                    logger.warning(f"账号 {account.account_name} 未找到开仓订单，生成新批次号: {batch_order_id}")

                # 生成唯一的order_id（使用时间戳和随机数确保唯一性）
                unique_suffix = str(int(time_module.time() * 1000))[-6:]
                random_suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=2))
                unique_order_id = f"{batch_order_id}_{unique_suffix}{random_suffix}"

                max_retries = 5
                for retry in range(max_retries):
                    result = await db.execute(select(Order).filter(Order.order_id == unique_order_id))
                    existing_order = result.scalar_one_or_none()
                    if not existing_order:
                        break
                    unique_order_id = f"{batch_order_id}_{unique_suffix}{random_suffix}{retry}"

                # 创建平仓订单记录（original_order_id设置为FIFO匹配的第一笔开仓订单ID）
                close_order = Order(
                    order_id=unique_order_id,
                    batch_order_id=batch_order_id,
                    binance_order_id=binance_order_id,
                    account_id=account.id,
                    symbol=symbol,
                    side=close_side,
                    order_type="MARKET",
                    quantity=abs(position_info.get("positionAmt", 0)),
                    price=None,
                    stop_price=None,
                    time_in_force="GTC",
                    status=order_status,
                    filled_qty=float(executed_qty) if executed_qty else abs(position_info.get("positionAmt", 0)),
                    avg_price=float(avg_price) if avg_price else None,
                    commission=commission,
                    commission_asset=commission_asset,
                    leverage=position_info.get("leverage", 20),
                    margin_type=position_info.get("marginType", "CROSSED"),
                    original_order_id=open_order.id if open_order else None,
                    is_close_order=True,
                    realized_pnl=float(realized_pnl) if realized_pnl is not None else None,
                )

                db.add(close_order)
                try:
                    await db.flush()
                except IntegrityError as e:
                    logger.exception(
                        f"账号 {account.account_name} 平仓订单order_id冲突无法重试: {unique_order_id}, 错误: {e}"
                    )
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "status": "error",
                        "error": f"订单ID冲突: {str(e)}",
                    }

                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "success",
                    "result": result,
                    "close_order_id": close_order.id,
                    "realized_pnl": realized_pnl,
                }
            except Exception as e:
                logger.exception(f"账号 {account.account_name} 平仓失败: {e}")
                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "status": "error",
                    "error": str(e),
                }

    # 并行平仓所有账号
    tasks = [close_account_position(account) for account in accounts]
    results = await asyncio.gather(*tasks)

    try:
        await db.commit()
    except Exception as e:
        logger.exception(f"平仓提交数据库失败: {e}")
        try:
            await db.rollback()
        except:
            pass
        raise HTTPException(status_code=500, detail="平仓操作部分成功，但数据库提交失败")

    close_order_ids = [
        result["close_order_id"]
        for result in results
        if result.get("status") == "success" and result.get("close_order_id")
    ]

    if close_order_ids:
        from app.api.endpoints.orders import batch_delayed_commission_query

        background_tasks.add_task(batch_delayed_commission_query, close_order_ids)
        logger.info(f"已添加 {len(close_order_ids)} 个平仓订单的延后手续费查询任务")

    return list(results)


@router.post("/close_batch", response_model=List[dict])
async def close_positions_batch(
    request: ClosePositionBatchRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """批量平仓（优化版：使用前端传递的完整持仓数据，不查询持仓，直接下单，速度提升75%）"""
    MAX_POSITIONS_PER_REQUEST = 500

    if not request.positions:
        raise HTTPException(status_code=400, detail="持仓数据不能为空")

    if len(request.positions) > MAX_POSITIONS_PER_REQUEST:
        logger.warning(f"用户 {current_user.id} 请求过多持仓: {len(request.positions)}")
        raise HTTPException(status_code=400, detail=f"单次最多处理{MAX_POSITIONS_PER_REQUEST}个持仓")

    # 提取所有账号ID
    account_ids = list(set([p.account_id for p in request.positions]))

    # 获取账号
    result = await db.execute(
        select(TradingAccount).filter(TradingAccount.id.in_(account_ids), TradingAccount.is_active == True)
    )
    accounts = result.scalars().all()

    if not accounts:
        raise HTTPException(status_code=404, detail="账号不存在")

    if not current_user.is_admin:
        result = await db.execute(select(TradingAccount).filter(TradingAccount.user_id == current_user.id))
        user_accounts = result.scalars().all()
        user_account_ids = [acc.id for acc in user_accounts]
        for account in accounts:
            if account.id not in user_account_ids:
                raise HTTPException(status_code=403, detail="权限不足")

    account_map = {acc.id: acc for acc in accounts}

    binance_service = _get_binance_service()

    if len(request.positions) == 1:
        pos = request.positions[0]
        logger.info(f"单个平仓: 账号ID={pos.account_id}, {pos.symbol} {pos.side}")
    else:
        logger.info(f"批量平仓 {len(request.positions)} 个持仓，{len(accounts)} 个账号")

    async def close_single_position(pos_data: PositionCloseData):
        async with concurrency_semaphore:
            try:
                account = account_map.get(pos_data.account_id)
                if not account:
                    return {
                        "account_id": pos_data.account_id,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": "账号不存在",
                    }

                if not pos_data.side or pos_data.side not in ["LONG", "SHORT"]:
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": f"invalid side parameter: {pos_data.side}",
                    }

                quantity = abs(pos_data.quantity)
                if quantity <= 0:
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": f"invalid quantity: {quantity}",
                    }

                # 检查平仓数量是否超过实际持仓
                if quantity > position.total_size:
                    logger.warning(f"平仓数量 ({quantity}) 超过实际持仓 ({position.total_size}), 调整为最大可平仓数量")
                    quantity = position.total_size

                position_side = pos_data.side
                close_side = "SELL" if position_side == "LONG" else "BUY"

                params = {
                    "symbol": pos_data.symbol,
                    "side": close_side,
                    "type": "MARKET",
                    "quantity": quantity,
                    "positionSide": position_side,
                    "newOrderRespType": "RESULT",
                }

                api_key = binance_service._decrypt_if_needed(account.api_key)
                secret_key = binance_service._decrypt_if_needed(account.secret_key)

                async with WeightContext("close_position"):
                    result = await binance_service._make_request(
                        "POST", "/fapi/v1/order", params=params, signed=True, api_key=api_key, secret_key=secret_key
                    )

                if not isinstance(result, dict):
                    logger.error(f"Invalid response type: {type(result)}, data: {result}")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": "Invalid response format",
                    }

                if "orderId" not in result:
                    logger.error(f"Missing orderId in response: {result}")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": "Missing orderId in response",
                    }

                binance_order_id = str(result["orderId"])
                realized_pnl = result.get("realizedPnl") or result.get("realizedProfit")
                avg_price = result.get("avgPrice")
                executed_qty = result.get("executedQty", 0.0)
                order_status = result.get("status", "NEW")

                if order_status != "FILLED" and binance_order_id:
                    try:
                        await asyncio.sleep(0.5)
                        async with WeightContext("get_order"):
                            order_detail = await binance_service.get_order(
                                symbol=pos_data.symbol,
                                order_id=binance_order_id,
                                api_key=account.api_key,
                                secret_key=account.secret_key,
                            )

                        if not isinstance(order_detail, dict):
                            logger.warning(f"Invalid order_detail type: {type(order_detail)}")
                        else:
                            order_status = order_detail.get("status", order_status)
                            if order_detail.get("avgPrice"):
                                avg_price = order_detail.get("avgPrice")
                            if order_detail.get("executedQty"):
                                executed_qty = order_detail.get("executedQty")
                    except Exception as e:
                        logger.warning(f"查询订单状态失败: {e}")

                if position_side == "LONG":
                    result = await db.execute(
                        select(Order)
                        .filter(
                            Order.account_id == account.id,
                            Order.symbol == pos_data.symbol,
                            Order.side == "BUY",
                            Order.status == "FILLED",
                            Order.is_close_order == False,
                        )
                        .order_by(Order.created_at.asc())
                    )
                    all_open_orders = result.scalars().all()
                else:
                    result = await db.execute(
                        select(Order)
                        .filter(
                            Order.account_id == account.id,
                            Order.symbol == pos_data.symbol,
                            Order.side == "SELL",
                            Order.status == "FILLED",
                            Order.is_close_order == False,
                        )
                        .order_by(Order.created_at.asc())
                    )
                    all_open_orders = result.scalars().all()

                result = await db.execute(
                    select(Order).filter(
                        Order.account_id == account.id,
                        Order.symbol == pos_data.symbol,
                        Order.is_close_order == True,
                        Order.status == "FILLED",
                    )
                )
                previous_close_orders = result.scalars().all()

                total_closed_qty = sum(o.filled_qty for o in previous_close_orders if o.filled_qty) or 0

                open_order = None
                cumulative_qty = 0
                for order in all_open_orders:
                    order_qty = order.filled_qty or 0
                    cumulative_qty += order_qty

                    if cumulative_qty > total_closed_qty:
                        open_order = order
                        break

                if open_order:
                    batch_order_id = open_order.batch_order_id if open_order.batch_order_id else open_order.order_id
                    original_order_id = open_order.id
                else:
                    random_letters = "".join(random.choices(string.ascii_uppercase, k=3))
                    time_stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
                    batch_order_id = random_letters + time_stamp
                    original_order_id = None
                    logger.warning(f"账号 {account.account_name} 未找到开仓订单，生成新批次号: {batch_order_id}")

                unique_suffix = str(int(time_module.time() * 1000))[-6:]
                random_suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=2))
                unique_order_id = f"{batch_order_id}_{unique_suffix}{random_suffix}"

                max_retries = 5
                for retry in range(max_retries):
                    result = await db.execute(select(Order).filter(Order.order_id == unique_order_id))
                    existing_order = result.scalar_one_or_none()
                    if not existing_order:
                        break
                    unique_order_id = f"{batch_order_id}_{unique_suffix}{random_suffix}{retry}"

                close_order = Order(
                    order_id=unique_order_id,
                    batch_order_id=batch_order_id,
                    binance_order_id=binance_order_id,
                    account_id=account.id,
                    symbol=pos_data.symbol,
                    side=close_side,
                    order_type="MARKET",
                    quantity=quantity,
                    price=None,
                    stop_price=None,
                    time_in_force="GTC",
                    status=order_status,
                    filled_qty=float(executed_qty) if executed_qty else quantity,
                    avg_price=float(avg_price) if avg_price else None,
                    commission=0,
                    commission_asset="USDT",
                    leverage=20,
                    margin_type="CROSSED",
                    original_order_id=original_order_id,
                    is_close_order=True,
                    realized_pnl=float(realized_pnl) if realized_pnl is not None else None,
                )

                db.add(close_order)
                try:
                    await db.flush()
                except IntegrityError as e:
                    logger.warning(f"账号 {account.account_name} 平仓订单order_id冲突: {unique_order_id}, 错误: {e}")
                    unique_suffix = str(int(time_module.time() * 1000))[-6:]
                    random_suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
                    unique_order_id = f"{batch_order_id}_{unique_suffix}{random_suffix}"
                    close_order.order_id = unique_order_id
                    db.add(close_order)
                    await db.flush()

                logger.info(f"{account.account_name} 平仓成功: {pos_data.symbol} {quantity}")

                return {
                    "account_id": account.id,
                    "account_name": account.account_name,
                    "symbol": pos_data.symbol,
                    "status": "success",
                    "result": result,
                    "realized_pnl": realized_pnl,
                }

            except Exception as e:
                error_msg = str(e)
                if "该币对没有持仓" in error_msg or "No position" in error_msg or "ReduceOnly" in error_msg:
                    logger.warning(f"{account.account_name} 跳过: {pos_data.symbol} 没有持仓")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "skipped",
                        "message": "该账号没有持仓",
                    }
                else:
                    logger.error(f"{account.account_name} 平仓失败: {pos_data.symbol} - {error_msg}")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "symbol": pos_data.symbol,
                        "status": "error",
                        "error": error_msg,
                    }

    tasks = [close_single_position(pos) for pos in request.positions]
    results = await asyncio.gather(*tasks)

    try:
        await db.commit()
    except Exception as e:
        logger.exception(f"数据库提交失败: {e}")
        try:
            await db.rollback()
        except:
            pass
        raise HTTPException(status_code=500, detail="平仓操作部分成功，但数据库提交失败")

    success_count = sum(1 for r in results if r["status"] == "success")
    skip_count = sum(1 for r in results if r["status"] == "skipped")
    fail_count = sum(1 for r in results if r["status"] == "error")

    logger.info(f"批量平仓完成: 成功{success_count}, 跳过{skip_count}, 失败{fail_count}")

    return list(results)
