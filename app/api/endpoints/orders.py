"""
订单管理API
"""
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import select, func
from typing import List, Optional
from datetime import datetime, timezone
import asyncio
import time
import random
import string
import json
from app.core.database import get_async_db, SessionLocal
from app.models.models import Order, TradingAccount, User
from app.models.schemas import Order as OrderSchema, OrderCreate, OrderUpdate
from app.api.endpoints.auth import get_current_active_user
from app.services.binance.trading_service import BinanceService
from app.core.rate_limiter_integration import WeightContext
from app.utils.logger import setup_logger
from app.api.endpoints.orders_utils import (
    extract_order_info_from_response,
    should_query_order_status
)
from app.services.binance.commission_service import commission_service
# 全局并发控制
from collections import deque

logger = setup_logger(__name__)
router = APIRouter()


concurrency_semaphore = asyncio.Semaphore(30)
last_request_time = [0.0] * 10  # 时间槽确保10ms间隔

# API Weight定义（币安官方文档）
API_WEIGHTS = {
    'get_ticker_price': 1,       # GET /fapi/v1/ticker/price
    'get_symbol_info': 1,        # GET /fapi/v1/exchangeInfo  
    'change_leverage': 1,        # POST /fapi/v1/leverage
    'change_margin_type': 1,     # POST /fapi/v1/marginType
    'place_order': 0,            # POST /fapi/v1/order (IP rate limit weight=0)
    'place_algo_order': 0,       # POST /fapi/v1/algoOrder (Algo订单下单 weight=0)
    'cancel_order': 1,           # DELETE /fapi/v1/order
    'cancel_algo_order': 1,      # DELETE /fapi/v1/algoOrder (Algo订单撤销 weight=1)
    'get_order': 1,              # GET /fapi/v1/order
    'get_algo_orders': 1,        # GET /fapi/v1/openAlgoOrders (查询Algo订单 weight=1)
    'get_all_positions': 5,      # GET /fapi/v2/positionRisk
    'get_position_info': 5,      # GET /fapi/v2/positionRisk (单个)
    'get_account_trades': 5,     # GET /fapi/v1/userTrades
    'get_account_info': 5,       # GET /fapi/v2/account (获取账户信息，包含余额)
    'get_balance': 5,            # GET /fapi/v2/account (内部调用get_account_info)
    'get_market_depth': 5,       # GET /fapi/v1/depth (市场深度，weight根据limit 5-50)
    'get_klines': 1,             # GET /fapi/v1/klines (K线数据，weight 1-5)
    'close_position': 0          # POST /fapi/v1/order (平仓，IP rate limit weight=0)
}


# 旧的weight监控用于过渡期对比
request_weights = deque(maxlen=200)  # 记录最近200次请求的(时间, weight)

# 智能缓存
ticker_price_cache = {}  # {symbol: (timestamp, price)}
symbol_info_cache = {}   # {symbol: info}  
batch_cache_active = False   # 批次缓存开关
TICKER_CACHE_SECONDS = 5     # ticker_price缓存5秒

# 兼容层函数
def record_api_request(api_name='unknown'):
    weight = API_WEIGHTS.get(api_name, 1)
    request_weights.append((time.time(), weight))
    
    return total_weight / time_span

# 旧限流函数已废弃，使用WeightContext

async def get_ticker_price_cached(symbol, binance_service, api_key, secret_key):
    current_time = time.time()
    
    if symbol in ticker_price_cache:
        cache_time, cached_data = ticker_price_cache[symbol]
        if current_time - cache_time < TICKER_CACHE_SECONDS:
            logger.info(f"使用ticker_price缓存: {symbol}（节省1 weight）")
            return cached_data
    
    async with WeightContext('get_ticker_price'):
        ticker = await binance_service.get_ticker_price(symbol)
    
    ticker_price_cache[symbol] = (current_time, ticker)
    logger.info(f"更新ticker_price缓存: {symbol}")
    return ticker

async def get_symbol_info_cached(symbol, binance_service):
    if batch_cache_active and symbol in symbol_info_cache:
        logger.info(f"使用symbol_info批次缓存: {symbol}（节省1 weight）")
        return symbol_info_cache[symbol]
    
    async with WeightContext('get_symbol_info'):
        symbol_info = await binance_service.get_symbol_info(symbol)
    
    if batch_cache_active:
        symbol_info_cache[symbol] = symbol_info
        logger.info(f"symbol_info加入批次缓存: {symbol}")
    
    return symbol_info

def start_batch_cache():
    global batch_cache_active, symbol_info_cache
    batch_cache_active = True
    symbol_info_cache.clear()

def end_batch_cache():
    global batch_cache_active, symbol_info_cache
    batch_cache_active = False
    symbol_info_cache.clear()

# 后台任务已迁移到WeightContext
async def delayed_commission_query(order_id: int):
    """延迟查询订单手续费（在后台任务中运行）"""

    def _sync_query():
        db = SessionLocal()
        try:
            order = db.query(Order).filter(Order.id == order_id).first()
            if not order or order.order_type != 'MARKET' or order.status != 'FILLED':
                return

            if order.commission is not None and order.commission > 0:
                return

            account = db.query(TradingAccount).filter(
                TradingAccount.id == order.account_id
            ).first()

            if not account:
                return

            return {
                'order_id': order.id,
                'symbol': order.symbol,
                'binance_order_id': order.binance_order_id,
                'api_key': account.api_key,
                'secret_key': account.secret_key,
                'db_order': order,
                'db': db
            }
        except Exception as e:
            logger.exception(f"延后查询订单{order_id}数据库查询失败: {e}")
            db.close()
            return None

    try:
        result = await asyncio.to_thread(_sync_query)
        if not result:
            return

        db = result['db']
        try:
            async with BinanceService() as binance_service:
                async with WeightContext('get_account_trades', is_background=True):
                    trades = await binance_service.get_account_trades(
                        symbol=result['symbol'],
                        order_id=result['binance_order_id'],
                        api_key=result['api_key'],
                        secret_key=result['secret_key']
                    )

            if trades:
                total_commission = sum(abs(float(t['commission'])) for t in trades)
                commission_asset = trades[0].get('commissionAsset', 'USDT')

                result['db_order'].commission = total_commission
                result['db_order'].commission_asset = commission_asset
                db.commit()

                logger.info(f"延后更新订单{result['order_id']}手续费: {total_commission} {commission_asset}")

        except HTTPException as e:
            if e.status_code == 429:
                logger.info(f"后台任务配额不足，跳过订单{result['order_id']}的手续费查询")
            raise
        except Exception as e:
            logger.exception(f"延后查询订单{result['order_id']}手续费失败: {e}")
        finally:
            await asyncio.to_thread(db.close) if db else None

    except Exception as e:
        logger.exception(f"延后查询订单{order_id}手续费失败: {e}")

async def batch_delayed_commission_query(order_ids: List[int]):
    await asyncio.sleep(10)
    
    logger.info(f"开始批量延后查询 {len(order_ids)} 个订单的手续费")
    
    batch_size = 8
    for i in range(0, len(order_ids), batch_size):
        batch = order_ids[i:i + batch_size]
        tasks = [delayed_commission_query(order_id) for order_id in batch]
        await asyncio.gather(*tasks, return_exceptions=True)
        
        if i + batch_size < len(order_ids):
            await asyncio.sleep(3)
    
    logger.info("完成批量延后查询手续费")

async def _sync_orders_status(orders: List[Order], db: AsyncSession) -> int:
    if not orders:
        return 0
    
    async with BinanceService() as binance_service:
        synced_count = 0
        
        pending_orders = [o for o in orders if o.status in ['NEW', 'PARTIALLY_FILLED'] and o.binance_order_id]
        
        if not pending_orders:
            return 0
        
        orders_by_account = {}
        for order in pending_orders:
            if order.account_id not in orders_by_account:
                orders_by_account[order.account_id] = []
            orders_by_account[order.account_id].append(order)
        
        for account_id, account_orders in orders_by_account.items():
            account = account_orders[0].account
            
            if not account:
                continue
            
            for order in account_orders:
                try:
                    async with WeightContext('get_order', is_background=True):
                        order_info = await binance_service.get_order(
                            symbol=order.symbol,
                            order_id=order.binance_order_id,
                            api_key=account.api_key,
                            secret_key=account.secret_key
                        )
                    
                    old_status = order.status
                    new_status = order_info['status']
                    
                    if old_status != new_status:
                        order.status = new_status
                        order.filled_qty = float(order_info.get('executedQty', 0))
                        
                        if order_info.get('avgPrice'):
                            order.avg_price = float(order_info['avgPrice'])
                        
                        synced_count += 1
                        logger.info(f"实时同步订单 {order.binance_order_id}: {old_status} -> {new_status}")
                    
                    await asyncio.sleep(0.1)
                    
                except Exception as e:
                    logger.debug(f"同步订单 {order.binance_order_id} 状态失败: {e}")
                    continue
        
        if synced_count > 0:
            await db.commit()

        return synced_count

@router.get("/")
async def get_orders(
    skip: int = 0,
    limit: int = 100,
    status: Optional[str] = None,
    symbol: Optional[str] = None,
    account_id: Optional[int] = None,
    sync_status: bool = False,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    # Build filter conditions
    conditions = []

    if not current_user.is_admin:
        user_accounts_result = await db.execute(
            select(TradingAccount).where(
                (TradingAccount.team_leader_id == current_user.id) |
                (TradingAccount.user_id == current_user.id)
            )
        )
        user_accounts = user_accounts_result.scalars().all()
        account_ids = [acc.id for acc in user_accounts]
        conditions.append(Order.account_id.in_(account_ids))

    if status:
        status_list = [s.strip() for s in status.split(',')]
        conditions.append(Order.status.in_(status_list))

    if symbol:
        conditions.append(Order.symbol == symbol)

    if account_id:
        conditions.append(Order.account_id == account_id)

    # Count
    count_stmt = select(func.count()).select_from(Order)
    if conditions:
        count_stmt = count_stmt.where(*conditions)
    total = (await db.execute(count_stmt)).scalar()

    # Fetch with eager loading
    stmt = select(Order)
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = stmt.options(
        selectinload(Order.account).selectinload(TradingAccount.user)
    ).order_by(Order.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    orders = result.scalars().unique().all()

    synced_count = 0
    if sync_status:
        synced_count = await _sync_orders_status(orders, db)
        if synced_count > 0:
            logger.info(f"实时同步了 {synced_count} 个订单状态")

    original_order_ids = [o.original_order_id for o in orders if o.original_order_id]
    original_orders_dict = {}
    if original_order_ids:
        original_orders_result = await db.execute(
            select(Order).where(Order.id.in_(original_order_ids))
        )
        original_orders = original_orders_result.scalars().all()
        original_orders_dict = {o.id: o for o in original_orders}
    
    result = []
    for order in orders:
        position_side = None
        side_display = None
        
        if order.is_close_order:
            if order.original_order_id:
                open_order = original_orders_dict.get(order.original_order_id)
                if open_order:
                    position_side = 'LONG' if open_order.side == 'BUY' else 'SHORT'
            if not position_side:
                position_side = 'LONG' if order.side == 'SELL' else 'SHORT'
            
            side_display = '平多' if order.side == 'SELL' else '平空'
        else:
            position_side = 'LONG' if order.side == 'BUY' else 'SHORT'
            side_display = '开多' if order.side == 'BUY' else '开空'
        
        order_dict = {
            'id': order.id,
            'order_id': order.order_id,
            'batch_order_id': order.batch_order_id,
            'binance_order_id': order.binance_order_id,
            'account_id': order.account_id,
            'symbol': order.symbol,
            'side': order.side,
            'side_display': side_display,
            'order_type': order.order_type,
            'quantity': order.quantity,
            'price': order.price,
            'stop_price': order.stop_price,
            'time_in_force': order.time_in_force,
            'status': order.status,
            'filled_qty': order.filled_qty,
            'avg_price': order.avg_price,
            'commission': order.commission,
            'commission_asset': order.commission_asset,
            'original_order_id': order.original_order_id,
            'is_close_order': order.is_close_order,
            'position_side': position_side,
            'realized_pnl': order.realized_pnl,
            'created_at': order.created_at,
            'executed_at': order.executed_at,
        }
        
        account = order.account
        if account:
            order_dict['account_name'] = account.account_name
            user = account.user
            order_dict['username'] = user.username if user else '未知用户'
        else:
            order_dict['account_name'] = f'账号{order.account_id}'
            order_dict['username'] = '未知用户'
        
        result.append(order_dict)
    
    response = {
        'items': result,
        'total': total,
        'skip': skip,
        'limit': limit
    }
    
    if sync_status:
        response['synced_count'] = synced_count
    
    return response

@router.post("/")
async def create_orders(
    order_data: OrderCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    logger.info(f"🔍 [DEBUG] 接收到订单请求:")
    logger.info(f"  - symbol: {order_data.symbol}")
    logger.info(f"  - side: {order_data.side}")
    logger.info(f"  - order_type: {order_data.order_type}")
    logger.info(f"  - position_side: {order_data.position_side}")
    logger.info(f"  - account_ids: {order_data.account_ids}")

    accounts_result = await db.execute(
        select(TradingAccount).where(
            TradingAccount.id.in_(order_data.account_ids),
            TradingAccount.is_active == True
        )
    )
    accounts = accounts_result.scalars().all()

    if not accounts:
        raise HTTPException(status_code=400, detail="没有找到有效的交易账号")

    if not current_user.is_admin:
        user_accounts_result = await db.execute(
            select(TradingAccount).where(
                (TradingAccount.team_leader_id == current_user.id) |
                (TradingAccount.user_id == current_user.id)
            )
        )
        user_accounts = user_accounts_result.scalars().all()
        user_account_ids = [acc.id for acc in user_accounts]
        for account in accounts:
            if account.id not in user_account_ids:
                raise HTTPException(status_code=403, detail="没有权限操作该账号")
    
    binance_service = BinanceService()
    await binance_service.initialize()
    
    # 批量下单前同步一次时间（整个批次共享，避免重复同步）
    await binance_service._sync_server_time()
    logger.info(f"批量下单时间同步完成，offset={binance_service.time_offset}ms")
    
    # 生成批次订单ID（同一批次的所有账号使用相同的批次ID）
    random_letters = ''.join(random.choices(string.ascii_uppercase, k=3))
    time_stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H%M')
    batch_order_id = random_letters + time_stamp
    
    logger.info(f"批量下单 {len(accounts)} 个账号，并发20")
    
    # 定义单个账号的下单任务（带速率限制）
    async def place_account_order(account):
        async with concurrency_semaphore:
            try:
                # 检查账号是否激活
                if not account.is_active:
                    logger.warning(f"账号 {account.account_name} 未激活，跳过下单")
                    return {
                        'status': 'error',
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'error': '账号未激活'
                    }
                
                # 检查账号会员是否过期
                if account.expire_at and account.expire_at < datetime.now(timezone.utc):
                    logger.warning(f"账号 {account.account_name} 会员已过期，跳过下单")
                    return {
                        'status': 'error',
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'error': '会员已过期'
                    }
                
                # 检查余额
                if account.balance_insufficient:
                    return {
                        'status': 'error',
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'error': '余额不足'
                    }
                
                # 智能设置杠杆倍数（仅在需要时调用API）
                if order_data.leverage:
                    try:
                        # 检查缓存，避免重复设置
                        current_leverage = (account.current_leverage or {}).get(order_data.symbol)
                        if current_leverage != order_data.leverage:
                            async with WeightContext('change_leverage'):
                                await binance_service.change_leverage(
                                    symbol=order_data.symbol,
                                    leverage=order_data.leverage,
                                    api_key=account.api_key,
                                    secret_key=account.secret_key
                                )
                            # 更新缓存
                            if account.current_leverage is None:
                                account.current_leverage = {}
                            account.current_leverage[order_data.symbol] = order_data.leverage
                            logger.info(f"账号 {account.account_name} 设置杠杆: {order_data.leverage}x")
                        else:
                            logger.info(f"账号 {account.account_name} 杠杆已是 {order_data.leverage}x，跳过设置（节省API）")
                    except Exception as e:
                        logger.warning(f"账号 {account.account_name} 设置杠杆失败: {e}")
                        return {
                            'status': 'error',
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'error': f'设置杠杆失败: {str(e)}'
                        }
                
                # 智能设置保证金模式（仅在需要时调用API）
                if order_data.margin_type:
                    try:
                        current_margin = (account.current_margin_type or {}).get(order_data.symbol)
                        if current_margin != order_data.margin_type:
                            async with WeightContext('change_margin_type'):
                                await binance_service.change_margin_type(
                                    symbol=order_data.symbol,
                                    margin_type=order_data.margin_type,
                                    api_key=account.api_key,
                                    secret_key=account.secret_key
                                )
                            # 更新缓存
                            if account.current_margin_type is None:
                                account.current_margin_type = {}
                            account.current_margin_type[order_data.symbol] = order_data.margin_type
                            logger.info(f"账号 {account.account_name} 设置保证金: {order_data.margin_type}")
                        else:
                            logger.info(f"账号 {account.account_name} 保证金已是 {order_data.margin_type}，跳过设置（节省API）")
                    except Exception as e:
                        logger.warning(f"账号 {account.account_name} 设置保证金失败: {e}")
                        return {
                            'status': 'error',
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'error': f'设置保证金类型失败: {str(e)}'
                        }
                
                # 下单
                # 调试日志：查看传递的position_side
                logger.info(f"🔍 [DEBUG] 账号{account.account_name} 下单参数: side={order_data.side}, position_side={order_data.position_side}, order_type={order_data.order_type}")
                
                async with WeightContext('place_order'):
                    result = await binance_service.place_order(
                        symbol=order_data.symbol,
                        side=order_data.side,
                        order_type=order_data.order_type,
                    quantity=order_data.quantity,
                    api_key=account.api_key,
                    secret_key=account.secret_key,
                    price=order_data.price,
                    stop_price=order_data.stop_price,
                    time_in_force=order_data.time_in_force,
                    position_side=order_data.position_side
                )
                
                # 使用工具函数提取订单信息（支持从 fills 数组解析手续费）
                order_info = extract_order_info_from_response(result)
                binance_order_id = order_info['binance_order_id']
                order_status = order_info['status']
                avg_price = order_info['avg_price']
                executed_qty = order_info['executed_qty']
                commission = order_info['commission']
                commission_asset = order_info['commission_asset']
                
                # 记录手续费信息（如果有 fills 数组）
                if result.get('fills'):
                    logger.info(f"账号 {account.account_name} 从 fills 数组提取到手续费: {commission} {commission_asset}")
                
                # 智能判断是否需要查询订单状态（使用工具函数）
                if should_query_order_status(order_data.order_type, result) and binance_order_id:
                    # 数据不完整，需要查询
                    try:
                        await asyncio.sleep(0.3)  # 等待300ms
                        async with WeightContext('get_order'):
                            order_detail = await binance_service.get_order(
                                symbol=order_data.symbol,
                                order_id=binance_order_id,
                                api_key=account.api_key,
                                secret_key=account.secret_key
                            )
                        # 使用工具函数重新提取订单信息
                        updated_info = extract_order_info_from_response(order_detail)
                        order_status = updated_info['status']
                        avg_price = updated_info['avg_price'] or avg_price
                        executed_qty = updated_info['executed_qty']
                        # 如果查询结果有手续费，更新手续费信息
                        if updated_info['commission'] > 0:
                            commission = updated_info['commission']
                            commission_asset = updated_info['commission_asset']
                        logger.info(f"账号 {account.account_name} 查询市价单状态 - status: {order_status}, avgPrice: {avg_price}, commission: {commission}")
                    except Exception as e:
                        logger.warning(f"账号 {account.account_name} 查询市价单状态失败: {e}")
                else:
                    logger.info(f"账号 {account.account_name} 订单数据完整，跳过状态查询（节省API）")
                
                # 市价单手续费：改为延后查询（大幅提速）
                if order_data.order_type == 'MARKET' and order_status == 'FILLED':
                    # 不立即查询，设置初始值
                    commission = 0.0  # 初始为0，延后任务会更新
                    commission_asset = 'USDT'
                    logger.info(f"账号 {account.account_name} 市价单延后查询手续费")
                elif order_data.order_type in ['LIMIT', 'STOP', 'STOP_MARKET', 'TAKE_PROFIT', 'TAKE_PROFIT_MARKET']:
                    # 限价单和止盈止损单：手续费交给commission_service处理
                    commission = None
                    commission_asset = None
                    logger.info(f"账号 {account.account_name} {order_data.order_type}单手续费由commission_service处理")
                else:
                    # 其他未知订单类型
                    commission = 0.0
                    commission_asset = 'USDT'
                    logger.warning(f"账号 {account.account_name} 未知订单类型 {order_data.order_type}，手续费设置为0")
                
                # 保存订单到数据库（使用批次ID作为order_id，保存币安订单ID到binance_order_id）
                # 判断是否为平仓订单：止盈止损单用于平仓
                is_close_order = order_data.order_type in ['STOP', 'STOP_MARKET', 'TAKE_PROFIT', 'TAKE_PROFIT_MARKET']
                # 判断是否为Algo订单（所有条件单统一使用Algo Order API）
                is_algo_order = order_data.order_type in ['STOP', 'TAKE_PROFIT', 'STOP_MARKET', 'TAKE_PROFIT_MARKET']
                
                # 提取algoId（Algo订单）或orderId（普通订单）
                algo_id = result.get('algoId') if is_algo_order else None
                actual_binance_order_id = algo_id if is_algo_order else binance_order_id
                
                # 市价单不记录到数据库（只记录限价单和条件单）
                db_order = None
                if order_data.order_type == 'MARKET':
                    logger.info(f"账号 {account.account_name} 市价单不记录到当前委托")
                else:
                    db_order = Order(
                        order_id=batch_order_id,  # 使用批次ID
                        batch_order_id=batch_order_id,  # 批次ID
                        binance_order_id=actual_binance_order_id,  # 币安真实订单ID或algoId
                        algo_id=algo_id,  # Algo订单ID
                        is_algo_order=is_algo_order,  # 是否为Algo订单
                        account_id=account.id,
                        symbol=order_data.symbol,
                        side=order_data.side,
                        order_type=order_data.order_type,
                        quantity=order_data.quantity,
                        price=order_data.price,
                        stop_price=order_data.stop_price,
                        time_in_force=order_data.time_in_force,
                        status=order_status,  # 使用查询后的最新状态
                        filled_qty=float(executed_qty) if executed_qty else 0.0,
                        avg_price=float(avg_price) if avg_price else None,
                        commission=float(commission) if commission else 0.0,
                        commission_asset=commission_asset,
                        leverage=order_data.leverage,
                        margin_type=order_data.margin_type,
                        is_close_order=is_close_order  # 止盈止损单标记为平仓，普通单标记为开仓
                    )
                    db.add(db_order)
                    
                return {
                    'status': 'success',
                    'order': db_order,
                    'account_name': account.account_name,
                    'binance_order_id': actual_binance_order_id
                }
                
            except Exception as e:
                # 记录失败信息
                error_msg = str(e).replace('{', '{{').replace('}', '}}')
                logger.error(f"账号 {account.account_name} 下单失败: {error_msg}")
                return {
                    'status': 'error',
                    'account_id': account.id,
                    'account_name': account.account_name,
                    'error': str(e)
                }
    
    # 并行下单
    tasks = [place_account_order(account) for account in accounts]
    results = await asyncio.gather(*tasks)
    
    # 分离成功和失败的订单
    created_orders = []
    failed_orders = []
    
    success_count = 0
    for result in results:
        if result and result.get('status') == 'success':
            success_count += 1
            if result['order']:  # 市价单order为None，不添加到列表
                created_orders.append(result['order'])
        elif result and result.get('status') == 'error':
            failed_orders.append({
                'account_id': result.get('account_id'),
                'account_name': result['account_name'],
                'error': result.get('error', '未知错误')
            })
    
    if created_orders:
        # 提交订单和账号缓存更新
        await db.commit()
        for order in created_orders:
            await db.refresh(order)
        # 刷新账号缓存
        for account in accounts:
            await db.refresh(account)
    
    if success_count == 0:
        await binance_service.close(caller="create_orders_fail")
        raise HTTPException(status_code=400, detail="所有账号下单失败")
    
    # 启动手续费更新服务
    try:
        await commission_service.ensure_started()
        logger.debug("手续费更新服务已确保启动")
    except Exception as e:
        logger.warning(f"启动手续费更新服务失败: {e}，不影响下单流程")
    
    # 返回结构化响应
    await binance_service.close(caller="create_orders")
    return {
        'success_orders': created_orders,
        'failed_orders': failed_orders,
        'summary': {
            'total_accounts': len(accounts),
            'success_count': len(created_orders),
            'failed_count': len(failed_orders)
        }
    }

async def place_order_with_rate_limit(
    binance_service: BinanceService,
    account: TradingAccount,
    order_data: OrderCreate
):
    """
    带速率限制的下单函数
    """
    # 时间追踪：开始
    start_time = time.time()
    logger.debug(f"[时间追踪] 进入place_order_with_rate_limit | 账号:{account.account_name}")
    
    # 检查是否需要延迟（币安API限制：1200次/10秒）
    current_time = time.time()
    
    # 找到最早的空闲槽
    min_slot_time = min(last_request_time)
    
    if current_time < min_slot_time + 0.01:  # 最少间隔10ms
        sleep_time = min_slot_time + 0.01 - current_time
        logger.debug(f"[时间追踪] 时间槽等待 {sleep_time*1000:.1f}ms")
        await asyncio.sleep(sleep_time)
    
    # 更新槽的时间
    slot_idx = last_request_time.index(min_slot_time)
    last_request_time[slot_idx] = time.time()
    
    before_weight_context = time.time()
    logger.debug(f"[时间追踪] 准备进入限流器 | 已耗时:{(before_weight_context-start_time)*1000:.1f}ms")
    
    # 下单（条件委托单不需要reduceOnly，币安会自动处理）
    async with WeightContext('place_order'):
        after_weight_context = time.time()
        logger.debug(f"[时间追踪] 限流器通过 | 等待了:{(after_weight_context-before_weight_context)*1000:.1f}ms | 总耗时:{(after_weight_context-start_time)*1000:.1f}ms")
        
        result = await binance_service.place_order(
            symbol=order_data.symbol,
            side=order_data.side,
            order_type=order_data.order_type,
            quantity=order_data.quantity,
            api_key=account.api_key,
            secret_key=account.secret_key,
            price=order_data.price,
            stop_price=order_data.stop_price,
            time_in_force=order_data.time_in_force,
            position_side=order_data.position_side
        )
        
        return result

@router.post("/batch")
async def create_batch_orders(
    orders: List[OrderCreate],
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """批量创建订单（带并发控制和速率限制）"""

    # 开始批次缓存
    start_batch_cache()

    try:
        if not orders:
            raise HTTPException(status_code=400, detail="订单列表为空")

        # 合并所有账号ID
        all_account_ids = []
        for order_data in orders:
            all_account_ids.extend(order_data.account_ids)

        # 去重并获取所有账号
        unique_account_ids = list(set(all_account_ids))
        accounts_result = await db.execute(
            select(TradingAccount).where(
                TradingAccount.id.in_(unique_account_ids),
                TradingAccount.is_active == True
            )
        )
        accounts = accounts_result.scalars().all()

        if not accounts:
            raise HTTPException(status_code=400, detail="没有找到有效的交易账号")

        # 检查权限
        if not current_user.is_admin:
            user_accounts_result = await db.execute(
                select(TradingAccount).where(
                    (TradingAccount.team_leader_id == current_user.id) |
                    (TradingAccount.user_id == current_user.id)
                )
            )
            user_accounts = user_accounts_result.scalars().all()
            user_account_ids = [acc.id for acc in user_accounts]
            for account in accounts:
                if account.id not in user_account_ids:
                    raise HTTPException(status_code=403, detail="没有权限操作该账号")
        
        # 创建账号字典
        account_dict = {acc.id: acc for acc in accounts}
        
        binance_service = BinanceService()
        
        # 批量下单前同步一次时间（整个批次共享，避免重复同步）
        await binance_service.initialize()
        await binance_service._sync_server_time()
        logger.info(f"批量下单时间同步完成，offset={binance_service.time_offset}ms")
        
        all_created_orders = []
        
        # 为每个订单创建批次ID（每个订单数据的所有账号使用同一个批次ID）
        # 使用订单数据的唯一标识（symbol+side+quantity等）或者索引作为key
        order_batch_ids = {}
        for idx, order_data in enumerate(orders):
            # 为每个订单生成批次ID（格式：大写随机字母3位 + 精简时间戳）
            random_letters = ''.join(random.choices(string.ascii_uppercase, k=3))
            time_stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H%M')
            batch_order_id = random_letters + time_stamp
            # 使用索引作为key，更稳定
            order_batch_ids[idx] = batch_order_id
        
        # 为每个订单和每个账号创建任务
        tasks = []
        for idx, order_data in enumerate(orders):
            batch_order_id = order_batch_ids[idx]
            for account_id in order_data.account_ids:
                account = account_dict.get(account_id)
                if not account:
                    continue
                
                # 检查账号是否激活
                if not account.is_active:
                    logger.warning(f"账号 {account.account_name} 未激活，跳过下单")
                    continue
                
                # 检查账号会员是否过期
                if account.expire_at and account.expire_at < datetime.now(timezone.utc):
                    logger.warning(f"账号 {account.account_name} 会员已过期，跳过下单")
                    continue
                
                # 检查余额
                if account.balance_insufficient:
                    continue
                
                task = process_single_order(
                    binance_service=binance_service,
                    account=account,
                    order_data=order_data,
                    db=db,
                    batch_order_id=batch_order_id  # 传入批次ID
                )
                tasks.append(task)
        
        # 并发执行所有任务
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            failed_orders = []
            for result in results:
                if isinstance(result, Exception):
                    logger.error(f"下单异常: {result}", exception=result)
                elif result:
                    if result.get('status') == 'success':
                        all_created_orders.append(result['order'])
                    elif result.get('status') == 'error':
                        failed_orders.append({
                            'account_id': result.get('account_id'),
                            'account_name': result.get('account_name'),
                            'error': result.get('error', '未知错误')
                        })
        
            await db.commit()

            # 记录失败信息
            if failed_orders:
                logger.warning(f"批量下单完成，成功{len(all_created_orders)}个，失败{len(failed_orders)}个")
                for failed in failed_orders:
                    logger.warning(f"  - 账号 {failed['account_name']}: {failed['error']}")
            
            if not all_created_orders:
                await binance_service.close(caller="create_batch_orders_fail")
                raise HTTPException(status_code=400, detail="所有账号下单失败")
            
            # 收集市价单订单ID，用于延后查询手续费
            market_order_ids = [
                order.id for order in all_created_orders 
                if order.order_type == 'MARKET' and order.status == 'FILLED'
            ]
            
            # 延后执行手续费查询任务
            if market_order_ids:
                background_tasks.add_task(batch_delayed_commission_query, market_order_ids)
                logger.info(f"已添加 {len(market_order_ids)} 个市价单的延后手续费查询任务")
            
            # 启动自动同步服务（按需启动）
            # 所有类型订单（包括止盈止损单）都需要同步状态
            await commission_service.ensure_started()
            logger.info("已确保订单自动同步服务运行")
            
            # 返回结构化数据，包含成功和失败信息
            await binance_service.close(caller="create_batch_orders")
            return {
                'success_orders': all_created_orders,  # FastAPI会自动转换为dict
                'failed_orders': failed_orders,
                'summary': {
                    'success_count': len(all_created_orders),
                    'failed_count': len(failed_orders),
                    'total_count': len(all_created_orders) + len(failed_orders)
                }
            }
    
    finally:
        # 结束批次缓存
        end_batch_cache()

async def calculate_order_quantity(
    order_data: OrderCreate,
    current_price: float
) -> float:
    """计算实际下单数量"""
    # 如果单位是币个数，直接返回
    if order_data.quantity_unit == 'coin':
        return order_data.quantity
    
    # 如果是USDT模式
    if order_data.quantity_unit == 'usdt':
        usdt_amount = order_data.quantity
        
        if current_price <= 0:
            raise ValueError(f"无法获取 {order_data.symbol} 的当前价格")
        
        # 检查是否是止盈止损单（平仓单）
        is_close_order = order_data.order_type in ['STOP', 'STOP_MARKET', 'TAKE_PROFIT', 'TAKE_PROFIT_MARKET']
        
        # 根据USDT模式计算实际持仓价值
        logger.info(f"计算下单数量 - USDT金额: {usdt_amount}, 杠杆: {order_data.leverage}, 模式: {order_data.usdt_mode}, 订单类型: {order_data.order_type}")
        
        if order_data.usdt_mode == 'margin':
            # 止盈止损单不应使用 margin 模式，因为它们是平仓单
            if is_close_order:
                logger.warning(f"止盈止损单不应使用 margin 模式，自动切换到 position 模式")
                position_value = usdt_amount
            else:
                # 保证金模式：用户输入的是保证金金额
                # 实际持仓价值 = 保证金 * 杠杆
                if not order_data.leverage or order_data.leverage <= 0:
                    raise ValueError(f"margin 模式下杠杆倍数必须大于 0，当前值: {order_data.leverage}")
                position_value = usdt_amount * order_data.leverage
                logger.info(f"保证金模式 - 持仓价值: {position_value}")
        else:
            # 持仓模式（position）：用户输入的是持仓价值
            position_value = usdt_amount
        
        # 计算币个数（使用持仓价值）
        logger.info(f"计算数量: position_value={position_value}, current_price={current_price}")
        
        if position_value <= 0:
            raise ValueError(f"持仓价值必须大于 0，当前值: {position_value}")
        
        coin_quantity = position_value / current_price
        logger.info(f"初始数量: {coin_quantity}")
        
        # 调整精度：根据价格大小决定小数位数
        # 价格 < 0.01: 8位小数
        # 价格 < 1: 6位小数  
        # 价格 < 100: 4位小数
        # 价格 >= 100: 2位小数
        if current_price < 0.01:
            precision = 8
        elif current_price < 1:
            precision = 6
        elif current_price < 100:
            precision = 4
        else:
            precision = 2  # 高价格币使用较少小数位
        
        # 截断（不是四舍五入）以符合交易所要求
        multiplier = 10 ** precision
        logger.info(f"精度调整: precision={precision}, multiplier={multiplier}")
        
        # 防御性检查：multiplier 必须 > 0
        if multiplier <= 0 or not multiplier or multiplier == float('inf') or not isinstance(multiplier, (int, float)):
            logger.error(f"multiplier 无效！precision={precision}, multiplier={multiplier}, type={type(multiplier)}，使用默认值")
            multiplier = 1000
        
        logger.info(f"除法前检查 - coin_quantity={coin_quantity}, multiplier={multiplier}, type(multiplier)={type(multiplier)}")
            
        original_coin_quantity = coin_quantity
        try:
            coin_quantity = int(coin_quantity * multiplier) / multiplier
        except ZeroDivisionError as e:
            logger.error(f"除零错误！coin_quantity={original_coin_quantity}, multiplier={multiplier}, precision={precision}")
            raise ValueError(f"计算数量时发生除零错误：precision={precision}, multiplier={multiplier}")
        logger.info(f"最终数量: {coin_quantity}")
        
        # 检查：如果截断后变成 0，说明 USDT 金额太小或价格太高
        if coin_quantity == 0 and original_coin_quantity > 0:
            min_quantity = 1 / multiplier
            logger.warning(f"计算的数量 {original_coin_quantity} 低于最小精度！USDT:{usdt_amount}, 价格:{current_price}, 最小数量:{min_quantity}")
            raise ValueError(f"USDT 金额太小或币价过高，计算出的数量 {original_coin_quantity:.8f} 低于交易所最小精度。{order_data.symbol} 要求最小 {min_quantity} 个币，请增加 USDT 金额")
        
        return coin_quantity
    
    return order_data.quantity

async def process_single_order(
    binance_service: BinanceService,
    account: TradingAccount,
    order_data: OrderCreate,
    db: AsyncSession,
    batch_order_id: Optional[str] = None  # 批次订单ID
):
    """
    处理单个账号的订单创建
    """
    try:
        # 检查账号是否激活
        if not account.is_active:
            logger.warning(f"账号 {account.account_name} 未激活，无法下单")
            return None
        
        # 检查账号会员是否过期
        if account.expire_at and account.expire_at < datetime.now(timezone.utc):
            logger.warning(f"账号 {account.account_name} 会员已过期，无法下单")
            return None
        
        # 计算实际下单数量
        if order_data.quantity_unit == 'usdt':
            # 获取当前价格（使用缓存）
            ticker = await get_ticker_price_cached(
                order_data.symbol, binance_service, 
                account.api_key, account.secret_key
            )
            current_price = float(ticker.get('price', 0))
            
            # 计算实际币个数
            actual_quantity = await calculate_order_quantity(order_data, current_price)
            
            # 获取交易对的真实精度并调整（使用缓存）
            symbol_info = await get_symbol_info_cached(order_data.symbol, binance_service)
            if symbol_info:
                # 获取quantity precision
                precision = symbol_info.get('quantityPrecision', 3)
                logger.info(f"交易对 {order_data.symbol} 精度: {precision}, actual_quantity={actual_quantity}")
                
                # 防御性检查：确保 precision 是有效值
                if precision is None or not isinstance(precision, (int, float)) or precision < 0 or precision > 10:
                    logger.warning(f"交易对 {order_data.symbol} 的 quantityPrecision 无效: {precision}，使用默认值 3")
                    precision = 3
                
                multiplier = 10 ** precision
                logger.info(f"计算multiplier: 10 ** {precision} = {multiplier}")
                
                # 防御性检查：multiplier 必须 > 0
                if multiplier <= 0 or not multiplier or multiplier == float('inf') or not isinstance(multiplier, (int, float)):
                    logger.error(f"multiplier 无效！precision={precision}, multiplier={multiplier}, type={type(multiplier)}，使用默认值")
                    multiplier = 1000  # 默认精度3
                
                logger.info(f"调整精度前 - actual_quantity={actual_quantity}, multiplier={multiplier}")
                    
                original_actual_quantity = actual_quantity
                try:
                    actual_quantity = int(actual_quantity * multiplier) / multiplier
                except ZeroDivisionError as e:
                    logger.error(f"【除零错误】actual_quantity={original_actual_quantity}, multiplier={multiplier}, precision={precision}, symbol={order_data.symbol}")
                    raise ValueError(f"调整数量精度时发生除零错误：precision={precision}, multiplier={multiplier}")
                logger.info(f"调整后数量: {actual_quantity}, multiplier={multiplier}")
                
                # 检查：如果截断后变成 0，说明数量太小，低于交易所最小精度
                if actual_quantity == 0 and original_actual_quantity > 0:
                    min_quantity = 1 / multiplier  # 最小数量
                    logger.warning(f"数量 {original_actual_quantity} 低于交易所最小精度！precision={precision}, 最小数量={min_quantity}")
                    raise ValueError(f"下单数量 {original_actual_quantity} 太小，低于交易所最小精度要求。{order_data.symbol} 要求最小 {min_quantity} 个币，请增加数量")
        else:
            actual_quantity = order_data.quantity
        
        # 修改订单数量为计算后的实际数量
        original_quantity = order_data.quantity
        order_data.quantity = actual_quantity
        
        # 止盈止损单是平仓订单，不需要设置杠杆和保证金类型
        is_close_order = order_data.order_type in ['STOP', 'STOP_MARKET', 'TAKE_PROFIT', 'TAKE_PROFIT_MARKET']
        
        # 智能设置杠杆倍数
        if order_data.leverage and not is_close_order:
            try:
                current_leverage = (account.current_leverage or {}).get(order_data.symbol)
                if current_leverage != order_data.leverage:
                    async with WeightContext('change_leverage'):
                        await binance_service.change_leverage(
                            symbol=order_data.symbol,
                            leverage=order_data.leverage,
                            api_key=account.api_key,
                            secret_key=account.secret_key
                        )
                    if account.current_leverage is None:
                        account.current_leverage = {}
                    account.current_leverage[order_data.symbol] = order_data.leverage
                    logger.info(f"账号 {account.account_name} 设置杠杆: {order_data.leverage}x")
                else:
                    logger.info(f"账号 {account.account_name} 杠杆已是 {order_data.leverage}x，跳过（节省API）")
            except Exception as e:
                logger.warning(f"账号 {account.account_name} 设置杠杆失败: {e}，继续下单")
        
        # 智能设置保证金模式
        if order_data.margin_type and not is_close_order:
            try:
                current_margin = (account.current_margin_type or {}).get(order_data.symbol)
                if current_margin != order_data.margin_type:
                    async with WeightContext('change_margin_type'):
                        await binance_service.change_margin_type(
                            symbol=order_data.symbol,
                            margin_type=order_data.margin_type,
                            api_key=account.api_key,
                            secret_key=account.secret_key
                        )
                    if account.current_margin_type is None:
                        account.current_margin_type = {}
                    account.current_margin_type[order_data.symbol] = order_data.margin_type
                    logger.info(f"账号 {account.account_name} 设置保证金: {order_data.margin_type}")
                else:
                    logger.info(f"账号 {account.account_name} 保证金已是 {order_data.margin_type}，跳过（节省API）")
            except Exception as e:
                logger.warning(f"账号 {account.account_name} 设置保证金失败: {e}，继续下单")
        
        # 带速率限制的下单
        result = await place_order_with_rate_limit(
            binance_service=binance_service,
            account=account,
            order_data=order_data
        )
        
        # 恢复原始数量用于数据库保存
        order_data.quantity = original_quantity
        
        # 如果没有提供批次ID，生成一个新的
        if not batch_order_id:
            random_letters = ''.join(random.choices(string.ascii_uppercase, k=3))
            time_stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H%M')
            batch_order_id = random_letters + time_stamp
        # 使用工具函数提取订单信息（支持从 fills 数组解析手续费）
        order_info = extract_order_info_from_response(result)
        binance_order_id = order_info['binance_order_id']
        
        # 记录手续费信息（如果有 fills 数组）
        if result.get('fills'):
            logger.info(f"账号 {account.account_name} 从 fills 数组提取到手续费: {order_info['commission']} {order_info['commission_asset']}")
        
        # 保存订单到数据库
        db_order = Order(
            order_id=batch_order_id,  # 使用批次ID
            batch_order_id=batch_order_id,  # 批次ID
            binance_order_id=binance_order_id,  # 币安真实订单ID
            account_id=account.id,
            symbol=order_data.symbol,
            side=order_data.side,
            order_type=order_data.order_type,
            quantity=actual_quantity,  # 保存实际下单的数量
            price=order_data.price,
            stop_price=order_data.stop_price,
            time_in_force=order_data.time_in_force,
            status=order_info['status'],
            filled_qty=order_info['executed_qty'],
            avg_price=order_info['avg_price'],
            commission=order_info['commission'],
            commission_asset=order_info['commission_asset'],
            leverage=order_data.leverage,
            margin_type=order_data.margin_type,
            is_close_order=order_data.order_type in ['STOP', 'STOP_MARKET', 'TAKE_PROFIT', 'TAKE_PROFIT_MARKET']  # 止盈止损单标记为平仓
        )
        
        db.add(db_order)
        await db.flush()
        await db.refresh(db_order)
        
        logger.info(f"账号 {account.account_name} 成功创建订单: {result.get('orderId')}, 数量: {actual_quantity}")
        
        return {
            'status': 'success',
            'order': db_order,
            'account_id': account.id,
            'account_name': account.account_name
        }
        
    except Exception as e:
        logger.exception(f"账号 {account.account_name} 下单失败: {e}")
        return {
            'status': 'error',
            'account_id': account.id,
            'account_name': account.account_name,
            'error': str(e)
        }

@router.put("/{order_id}", response_model=OrderSchema)
async def update_order(
    order_id: int,
    order_update: OrderUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """更新订单状态"""
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")

    # 检查权限
    if not current_user.is_admin:
        account = (await db.execute(
            select(TradingAccount).where(TradingAccount.id == order.account_id)
        )).scalar_one_or_none()
        if not account or (account.team_leader_id != current_user.id and account.user_id != current_user.id):
            raise HTTPException(status_code=403, detail="权限不足")

    # 更新字段
    for field, value in order_update.dict(exclude_unset=True).items():
        setattr(order, field, value)

    await db.commit()
    await db.refresh(order)
    return order

@router.delete("/{order_id}")
async def cancel_order(
    order_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """取消订单（仅管理员）"""
    # 普通用户不能取消订单
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="普通用户无权取消订单")

    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")

    # 检查订单状态
    if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
        raise HTTPException(status_code=400, detail="订单无法取消")

    try:
        account = (await db.execute(
            select(TradingAccount).where(TradingAccount.id == order.account_id)
        )).scalar_one_or_none()
        binance_service = BinanceService()
        await binance_service.initialize()

        # 根据订单类型选择取消方式
        cancel_order_id = order.algo_id if order.is_algo_order else str(order.binance_order_id)

        async with WeightContext('cancel_order'):
            await binance_service.cancel_order(
                symbol=order.symbol,
                order_id=cancel_order_id,
                api_key=account.api_key,
                secret_key=account.secret_key,
                is_algo_order=order.is_algo_order  # 传递Algo订单标志
            )

        # 更新订单状态
        order.status = 'CANCELLED'
        await db.commit()

        await binance_service.close(caller="cancel_order")
        return {"message": "订单取消成功"}

    except Exception as e:
        await binance_service.close(caller="cancel_order_error")
        raise HTTPException(status_code=500, detail=f"取消订单失败: {e}")

@router.post("/batch-cancel")
async def batch_cancel_orders(
    order_ids: List[int],
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """批量取消订单（仅管理员）"""
    # 普通用户不能取消订单
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="普通用户无权取消订单")
    orders = (await db.execute(select(Order).where(Order.id.in_(order_ids)))).scalars().all()

    if not orders:
        raise HTTPException(status_code=404, detail="没有找到订单")

    binance_service = BinanceService()
    await binance_service.initialize()

    # 定义单个订单的取消任务
    async def cancel_single_order(order):
        try:
            if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
                return {
                    "order_id": order.id,
                    "status": "skipped",
                    "message": "订单无法取消"
                }

            account = (await db.execute(
                select(TradingAccount).where(TradingAccount.id == order.account_id)
            )).scalar_one_or_none()

            # 根据订单类型选择取消方式
            cancel_order_id = order.algo_id if order.is_algo_order else str(order.binance_order_id)

            async with WeightContext('cancel_order'):
                await binance_service.cancel_order(
                    symbol=order.symbol,
                    order_id=cancel_order_id,
                    api_key=account.api_key,
                    secret_key=account.secret_key,
                    is_algo_order=order.is_algo_order
                )

            order.status = 'CANCELLED'
            return {
                "order_id": order.id,
                "status": "success",
                "message": "取消成功"
            }
        except Exception as e:
            return {
                "order_id": order.id,
                "status": "error",
                "message": str(e)
            }

    # 并行取消所有订单
    tasks = [cancel_single_order(order) for order in orders]
    results = await asyncio.gather(*tasks)

    await db.commit()
    await binance_service.close(caller="batch_cancel_orders")
    return {"results": list(results)}

@router.post("/cancel-all")
async def cancel_all_orders(
    request: dict,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    取消指定账号的所有订单（仅管理员）
    """
    # 普通用户不能取消订单
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="普通用户无权取消订单")
    account_id = request.get('account_id')
    # 获取账号
    account = (await db.execute(
        select(TradingAccount).where(TradingAccount.id == account_id)
    )).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    # 检查权限
    if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足")

    try:
        binance_service = BinanceService()
        await binance_service.initialize()

        # 获取该账号的所有待成交订单（不分页，获取全部）
        orders = (await db.execute(
            select(Order).where(
                Order.account_id == account_id,
                Order.status.in_(['NEW', 'PARTIALLY_FILLED'])
            )
        )).scalars().all()

        if not orders:
            await binance_service.close(caller="cancel_all_orders_empty")
            return {"message": "没有待取消的订单"}

        # 取消所有订单
        success_count = 0
        for order in orders:
            try:
                # 根据订单类型选择取消方式
                cancel_order_id = order.algo_id if order.is_algo_order else str(order.binance_order_id)

                async with WeightContext('cancel_order'):
                    await binance_service.cancel_order(
                        symbol=order.symbol,
                        order_id=cancel_order_id,
                        api_key=account.api_key,
                        secret_key=account.secret_key,
                        is_algo_order=order.is_algo_order
                    )
                order.status = 'CANCELLED'
                success_count += 1
            except Exception as e:
                logger.exception(f"取消订单 {order.order_id} (币安ID: {order.binance_order_id}, algoId: {order.algo_id}) 失败: {e}")

        await db.commit()

        await binance_service.close(caller="cancel_all_orders")
        return {
            "message": f"成功取消 {success_count}/{len(orders)} 个订单",
            "total": len(orders),
            "success": success_count
        }
    except Exception as e:
        await db.rollback()
        await binance_service.close(caller="cancel_all_orders_error")
        logger.exception(f"取消所有订单失败: {e}")
        raise HTTPException(status_code=500, detail=f"取消所有订单失败: {e}")

@router.post("/cancel-all-stream")
async def cancel_all_orders_stream(
    request: dict,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    取消订单（流式响应版，支持实时进度反馈）
    """
    # 权限验证
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="普通用户无权取消订单")

    # 支持两种模式：
    # 1. 传递 order_ids: 精确取消指定订单
    # 2. 传递 account_ids: 取消该账号所有订单（向后兼容）
    order_ids = request.get('order_ids', [])
    account_ids = request.get('account_ids', [])

    if not order_ids and not account_ids:
        raise HTTPException(status_code=400, detail="订单ID列表或账号ID列表不能同时为空")

    # 根据模式查询订单
    if order_ids:
        # 模式1：精确取消指定订单
        orders_to_cancel = (await db.execute(
            select(Order).where(
                Order.id.in_(order_ids),
                Order.status.in_(['NEW', 'PARTIALLY_FILLED'])
            )
        )).scalars().all()

        if not orders_to_cancel:
            raise HTTPException(status_code=404, detail="没有找到待取消的订单")

        # 提取涉及的账号
        account_ids = list(set([order.account_id for order in orders_to_cancel]))
        accounts = (await db.execute(
            select(TradingAccount).where(TradingAccount.id.in_(account_ids))
        )).scalars().all()
    else:
        # 模式2：取消账号的所有订单（向后兼容）
        accounts = (await db.execute(
            select(TradingAccount).where(TradingAccount.id.in_(account_ids))
        )).scalars().all()

        if len(accounts) != len(account_ids):
            raise HTTPException(status_code=404, detail="部分账号不存在")

        orders_to_cancel = None  # 后续按账号查询
    
    # 权限检查
    if not current_user.is_admin:
        for account in accounts:
            if account.team_leader_id != current_user.id and account.user_id != current_user.id:
                raise HTTPException(status_code=403, detail=f"账号 {account.account_name} 权限不足")
    
    async def generate_progress():
        """生成流式响应"""
        try:
            binance_service = BinanceService()
            await binance_service.initialize()
            
            # 统计信息
            total_accounts = len(accounts)
            total_orders = 0
            total_success = 0
            total_failed = 0
            
            # 按账号处理
            for account_index, account in enumerate(accounts, 1):
                try:
                    # 1. 查询该账号的待取消订单
                    if order_ids:
                        # 模式1：只取消指定的订单
                        orders = [o for o in orders_to_cancel if o.account_id == account.id]
                    else:
                        # 模式2：取消该账号所有订单
                        orders = (await db.execute(
                            select(Order).where(
                                Order.account_id == account.id,
                                Order.status.in_(['NEW', 'PARTIALLY_FILLED'])
                            )
                        )).scalars().all()
                    
                    if not orders:
                        # 该账号无订单
                        data = {
                            'type': 'account_progress',
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'account_index': account_index,
                            'total_accounts': total_accounts,
                            'order_count': 0,
                            'message': '无待取消订单'
                        }
                        yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                        continue
                    
                    total_orders += len(orders)
                    account_success = 0
                    account_failed = 0
                    
                    # 2. 并发取消该账号的所有订单
                    semaphore = asyncio.Semaphore(10)  # 限制并发数
                    
                    async def cancel_single_order(order, order_index):
                        """取消单个订单"""
                        nonlocal account_success, account_failed, total_success, total_failed
                        
                        async with semaphore:
                            try:
                                # 根据订单类型选择取消方式
                                cancel_order_id = order.algo_id if order.is_algo_order else str(order.binance_order_id)
                                
                                # 使用WeightContext配额保护
                                async with WeightContext('cancel_order', is_background=False):
                                    await binance_service.cancel_order(
                                        symbol=order.symbol,
                                        order_id=cancel_order_id,
                                        api_key=account.api_key,
                                        secret_key=account.secret_key,
                                        is_algo_order=order.is_algo_order
                                    )
                                
                                # 更新数据库状态
                                order.status = 'CANCELLED'
                                account_success += 1
                                total_success += 1
                                
                                return {
                                    'status': 'success',
                                    'order_id': order.id,
                                    'symbol': order.symbol,
                                    'binance_order_id': order.binance_order_id
                                }
                            except HTTPException as e:
                                # 配额不足或其他HTTP异常
                                account_failed += 1
                                total_failed += 1
                                error_msg = str(e.detail) if hasattr(e, 'detail') else str(e)
                                logger.warning(f"取消订单 {order.binance_order_id} 失败: {error_msg}")
                                
                                return {
                                    'status': 'error',
                                    'order_id': order.id,
                                    'symbol': order.symbol,
                                    'error': error_msg
                                }
                            except Exception as e:
                                account_failed += 1
                                total_failed += 1
                                logger.exception(f"取消订单 {order.binance_order_id} 失败: {e}")
                                
                                return {
                                    'status': 'error',
                                    'order_id': order.id,
                                    'symbol': order.symbol,
                                    'error': str(e)
                                }
                    
                    # 3. 并发执行所有取消任务
                    tasks = [cancel_single_order(order, i) for i, order in enumerate(orders, 1)]
                    
                    # 使用 as_completed 逐个返回完成的结果
                    for coro in asyncio.as_completed(tasks):
                        result = await coro
                        
                        # 实时发送每个订单的结果
                        order_result_data = {
                            'type': 'order_result',
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'account_index': account_index,
                            'total_accounts': total_accounts,
                            'account_progress': f"{account_success + account_failed}/{len(orders)}",
                            'result': result
                        }
                        yield f"data: {json.dumps(order_result_data, ensure_ascii=False)}\n\n"
                    
                    # 4. 提交该账号的数据库更改
                    await db.commit()
                    
                    # 5. 发送账号完成通知
                    account_complete_data = {
                        'type': 'account_complete',
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'account_index': account_index,
                        'total_accounts': total_accounts,
                        'total_orders': len(orders),
                        'success': account_success,
                        'failed': account_failed
                    }
                    yield f"data: {json.dumps(account_complete_data, ensure_ascii=False)}\n\n"
                    
                except Exception as e:
                    logger.exception(f"处理账号 {account.account_name} 失败: {e}")
                    
                    # 发送账号错误
                    account_error_data = {
                        'type': 'account_error',
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'account_index': account_index,
                        'total_accounts': total_accounts,
                        'error': str(e)
                    }
                    yield f"data: {json.dumps(account_error_data, ensure_ascii=False)}\n\n"
                    
                    # 回滚该账号的更改
                    await db.rollback()
            
            # 6. 发送最终完成通知
            complete_data = {
                'type': 'complete',
                'total_accounts': total_accounts,
                'total_orders': total_orders,
                'total_success': total_success,
                'total_failed': total_failed,
                'message': f"完成取消：{total_success}/{total_orders} 个订单"
            }
            yield f"data: {json.dumps(complete_data, ensure_ascii=False)}\n\n"
            
            await binance_service.close(caller="stream_cancel_orders")
            
        except Exception as e:
            logger.exception(f"流式取消订单失败: {e}")
            
            # 确保关闭 binance_service
            if 'binance_service' in locals():
                await binance_service.close(caller="stream_cancel_orders_error")
            
            # 发送错误通知
            error_data = {
                'type': 'error',
                'error': str(e)
            }
            yield f"data: {json.dumps(error_data, ensure_ascii=False)}\n\n"
    
    return StreamingResponse(
        generate_progress(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # 禁用nginx缓冲
        }
    )

@router.get("/{order_id}", response_model=OrderSchema)
async def get_order(
    order_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取订单详情"""
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")

    # 检查权限
    if not current_user.is_admin:
        account = (await db.execute(
            select(TradingAccount).where(TradingAccount.id == order.account_id)
        )).scalar_one_or_none()
        if not account or (account.team_leader_id != current_user.id and account.user_id != current_user.id):
            raise HTTPException(status_code=403, detail="权限不足")

    return order

@router.post("/sync/{order_id}")
async def sync_order_status(
    order_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    同步订单状态（从Binance API查询最新状态）
    """
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="订单不存在")

    # 检查权限
    if not current_user.is_admin:
        account = (await db.execute(
            select(TradingAccount).where(TradingAccount.id == order.account_id)
        )).scalar_one_or_none()
        if not account or (account.team_leader_id != current_user.id and account.user_id != current_user.id):
            raise HTTPException(status_code=403, detail="权限不足")

    try:
        account = (await db.execute(
            select(TradingAccount).where(TradingAccount.id == order.account_id)
        )).scalar_one_or_none()
        binance_service = BinanceService()
        await binance_service.initialize()
        
        # 使用币安订单ID查询订单（优先使用binance_order_id，如果没有则使用order_id）
        query_order_id = order.binance_order_id
        if not query_order_id:
            query_order_id = order.order_id
        
        # 如果是批次订单ID格式（长字符串，不是数字），币安API无法直接查询
        try:
            if query_order_id and not query_order_id.isdigit():
                # 批次订单ID格式，无法直接用币安API查询
                if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
                    logger.info(f"订单 {order.id} 的 order_id 是批次ID格式且已是终态 ({order.status})，跳过同步")
                    await binance_service.close(caller="query_order_already_synced")
                    return {
                        "message": "订单已经是终态，无需同步",
                        "order": order,
                        "status": "already_synced"
                    }
                await binance_service.close(caller="query_order_no_binance_id")
                raise HTTPException(
                    status_code=400,
                    detail=f"订单使用批次ID格式但缺少币安订单ID，无法同步。请等待订单成交后自动更新。"
                )
            else:
                # 使用币安订单ID直接查询
                async with WeightContext('get_order'):
                    order_info = await binance_service.get_order(
                        symbol=order.symbol,
                        order_id=query_order_id,
                        api_key=account.api_key,
                        secret_key=account.secret_key
                    )
        except HTTPException:
            raise
        except Exception as api_error:
            logger.error(f"查询币安订单失败 (订单 {order.id}, query_id: {query_order_id}): {api_error}")
            if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
                logger.info(f"订单 {order.id} 已经是终态 ({order.status})，跳过同步")
                await binance_service.close(caller="query_order_already_synced2")
                return {
                    "message": "订单已经是终态，无需同步",
                    "order": order,
                    "status": "already_synced"
                }
            await binance_service.close(caller="query_order_api_error")
            raise HTTPException(
                status_code=500, 
                detail=f"查询币安订单失败: {str(api_error)}。可能订单已不存在或网络异常。"
            )
        
        # 使用工具函数提取订单信息（支持从 fills 数组解析手续费）
        extracted_info = extract_order_info_from_response(order_info)
        
        # 更新订单信息
        order.status = extracted_info['status']
        order.filled_qty = extracted_info['executed_qty']
        order.avg_price = extracted_info['avg_price']
        order.commission = extracted_info['commission']
        order.commission_asset = extracted_info['commission_asset']
        
        # 如果提取到了已实现盈亏，更新
        if extracted_info['realized_pnl'] is not None:
            order.realized_pnl = extracted_info['realized_pnl']
        
        # 记录是否从 fills 数组提取了手续费
        if order_info.get('fills') and extracted_info['commission'] > 0:
            logger.info(f"订单 {order.id} 从 fills 数组同步到手续费: {extracted_info['commission']} {extracted_info['commission_asset']}")
        
        # 如果币安订单ID还没有保存，现在保存
        if not order.binance_order_id and order_info.get('orderId'):
            order.binance_order_id = str(order_info['orderId'])
        
        if order_info['status'] == 'FILLED':
            order.executed_at = datetime.now(timezone.utc)

        await db.commit()

        await binance_service.close(caller="query_order")
        return {"message": "订单状态同步成功", "order": order}
        
    except HTTPException:
        await binance_service.close(caller="query_order_http_error")
        raise
    except Exception as e:
        await binance_service.close(caller="query_order_error")
        logger.exception(f"同步订单状态异常 (订单 {order.id}): {e}")
        raise HTTPException(status_code=500, detail=f"同步订单状态失败: {str(e)}")

@router.post("/batch-sync")
async def batch_sync_orders(
    status_filter: Optional[str] = None,  # 例如: "NEW,PARTIALLY_FILLED"
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    批量同步订单状态
    """
    try:
        # 构建查询条件
        conditions = []

        # 权限过滤
        if not current_user.is_admin:
            user_accounts_result = await db.execute(
                select(TradingAccount.id).where(
                    (TradingAccount.team_leader_id == current_user.id) |
                    (TradingAccount.user_id == current_user.id)
                )
            )
            user_account_ids = user_accounts_result.scalars().all()
            conditions.append(Order.account_id.in_(user_account_ids))

        # 状态过滤
        if status_filter:
            statuses = [s.strip() for s in status_filter.split(',')]
            conditions.append(Order.status.in_(statuses))
        else:
            # 默认只同步非终态订单
            conditions.append(Order.status.in_(['NEW', 'PARTIALLY_FILLED']))

        stmt = select(Order)
        if conditions:
            stmt = stmt.where(*conditions)
        orders = (await db.execute(stmt)).scalars().all()
        
        if not orders:
            return {
                'total': 0,
                'success': 0,
                'failed': 0,
                'already_synced': 0,
                'results': []
            }
        
        binance_service = BinanceService()
        await binance_service.initialize()
        
        # 定义单个订单同步任务
        async def sync_single_order(order: Order):
            try:
                account = (await db.execute(
                    select(TradingAccount).where(TradingAccount.id == order.account_id)
                )).scalar_one_or_none()
                
                if not account:
                    return {
                        'order_id': order.id,
                        'status': 'error',
                        'message': '账号不存在'
                    }
                
                # 判断订单ID类型
                query_order_id = order.binance_order_id or order.order_id
                
                # 批次ID格式且已终态，跳过
                if query_order_id and not query_order_id.isdigit():
                    if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
                        return {
                            'order_id': order.id,
                            'status': 'already_synced',
                            'message': '已是终态，无需同步'
                        }
                
                # 查询币安订单（添加WeightContext保护）
                async with WeightContext('get_order', is_background=False):
                    order_info = await binance_service.get_order(
                        symbol=order.symbol,
                        order_id=query_order_id,
                        api_key=account.api_key,
                        secret_key=account.secret_key
                    )
                
                # 更新订单信息
                order.status = order_info.get('status', order.status)
                order.filled_qty = float(order_info.get('executedQty', 0))
                
                avg_price = order_info.get('avgPrice')
                if avg_price:
                    order.avg_price = float(avg_price)
                
                if order.status == 'FILLED':
                    order.executed_at = datetime.now(timezone.utc)
                
                return {
                    'order_id': order.id,
                    'status': 'success',
                    'new_status': order.status,
                    'message': '同步成功'
                }
                
            except Exception as e:
                # 已终态的订单查询失败不算错误
                if order.status in ['FILLED', 'CANCELLED', 'REJECTED']:
                    return {
                        'order_id': order.id,
                        'status': 'already_synced',
                        'message': '已是终态'
                    }
                
                logger.exception(f"同步订单 {order.id} 失败: {e}")
                return {
                    'order_id': order.id,
                    'status': 'error',
                    'message': str(e)
                }
        
        # 并发同步（添加并发数限制）
        semaphore = asyncio.Semaphore(15)  # 限制最多10个并发
        
        async def sync_with_limiter(order):
            async with semaphore:
                return await sync_single_order(order)
        
        tasks = [sync_with_limiter(order) for order in orders]
        results = await asyncio.gather(*tasks)
        
        # 统计结果
        success_count = sum(1 for r in results if r['status'] == 'success')
        failed_count = sum(1 for r in results if r['status'] == 'error')
        already_synced_count = sum(1 for r in results if r['status'] == 'already_synced')
        
        # 提交数据库更新
        await db.commit()

        await binance_service.close(caller="batch_sync_orders")
        return {
            'total': len(orders),
            'success': success_count,
            'failed': failed_count,
            'already_synced': already_synced_count,
            'results': results
        }
        
    except Exception as e:
        await binance_service.close(caller="batch_sync_orders_error")
        logger.exception(f"批量同步失败: {e}")
        raise HTTPException(status_code=500, detail=f"批量同步失败: {str(e)}")
