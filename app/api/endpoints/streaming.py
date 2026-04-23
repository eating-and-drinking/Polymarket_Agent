"""
流式响应API - 解决批量查询超时问题
"""
import json
import asyncio
from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_async_db
from app.models.models import TradingAccount, User, TradingSymbol
from app.api.endpoints.auth import get_current_active_user
from app.services.binance.trading_service import BinanceService
from app.core.rate_limiter_integration import WeightContext
from app.core.dynamic_batch_strategy import get_dynamic_strategy
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()

@router.get("/positions/stream")
async def stream_all_positions(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):

    async def generate():
        try:
            # 预先加载数据（使用 async session）
            if current_user.is_admin:
                result = await db.execute(
                    select(TradingAccount).where(TradingAccount.is_active == True)
                )
            else:
                result = await db.execute(
                    select(TradingAccount).filter(
                        ((TradingAccount.team_leader_id == current_user.id) |
                         (TradingAccount.user_id == current_user.id)),
                        TradingAccount.is_active == True
                    )
                )
            accounts = result.scalars().all()

            if not accounts:
                yield f"data: {json.dumps({'type': 'complete', 'message': '无可用账号'})}\n\n"
                return

            symbols_result = await db.execute(select(TradingSymbol))
            symbols = symbols_result.scalars().all()
            symbol_set = set(s.symbol for s in symbols if s.symbol)

            if not symbol_set:
                yield f"data: {json.dumps({'type': 'complete', 'message': '无可用交易对'})}\n\n"
                return

            binance_service = BinanceService()
            await binance_service.initialize()

            total_accounts = len(accounts)
            success_count = 0
            all_positions = []
            errors = []

            api_weight = 5
            strategy = get_dynamic_strategy(api_weight)
            config = strategy.get_recommended_config(total_accounts)

            batch_size = config['batch_size']
            sleep_time = config['sleep_time']
            strategy_name = config['strategy']
            estimated_time = config['estimated_time']

            yield f"data: {json.dumps({'type': 'progress', 'current': 0, 'total': total_accounts, 'message': f'开始查询持仓 | 策略:{strategy_name} | 预计:{estimated_time}秒', 'strategy': strategy_name, 'estimated_time': estimated_time})}\n\n"

            async def query_account_positions(account, index):
                try:
                    async with WeightContext('get_all_positions', is_background=False, allow_wait=True):
                        positions = await binance_service.get_all_positions(
                            api_key=account.api_key,
                            secret_key=account.secret_key
                        )

                        filtered_positions = []
                        for position in positions:
                            if position['symbol'] in symbol_set:
                                position['account_id'] = account.id
                                position['account_name'] = account.account_name
                                filtered_positions.append(position)

                        return {
                            'success': True,
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'positions': filtered_positions,
                            'index': index
                        }

                except HTTPException as e:
                    if e.status_code == 429 or '频繁' in str(e.detail):
                        return {
                            'success': False,
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'pending': True,
                            'message': '配额不足，等待中',
                            'index': index,
                            'account': account
                        }
                    else:
                        return {
                            'success': False,
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'error': str(e.detail),
                            'index': index
                        }
                except Exception as e:
                    return {
                        'success': False,
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'error': str(e),
                        'index': index
                    }

            pending_accounts = []
            wait_count = 0
            adjusted = False
            speedup_checked = False

            batch_index = 0
            current_batch_size = batch_size
            current_sleep = sleep_time

            while batch_index < len(accounts):
                batch = accounts[batch_index:batch_index + current_batch_size]
                batch_start_index = batch_index
                actual_batch_size = len(batch)

                tasks = [
                    query_account_positions(account, batch_start_index + i + 1)
                    for i, account in enumerate(batch)
                ]

                batch_results = await asyncio.gather(*tasks, return_exceptions=True)

                for result in batch_results:
                    if isinstance(result, Exception):
                        logger.error(f"批量查询异常: {result}", exception=result)
                        continue

                    if result['success']:
                        if result['positions']:
                            all_positions.extend(result['positions'])
                            yield f"data: {json.dumps({'type': 'data', 'account_id': result['account_id'], 'account_name': result['account_name'], 'positions': result['positions']})}\n\n"

                        success_count += 1
                    elif result.get('pending'):
                        pending_accounts.append(result)
                        wait_count += 1
                        yield f"data: {json.dumps({'type': 'waiting', 'account_id': result['account_id'], 'account_name': result['account_name'], 'message': result['message']})}\n\n"

                        if not adjusted and wait_count >= 2:
                            old_batch_size = current_batch_size
                            old_sleep = current_sleep
                            current_batch_size, current_sleep = strategy.adjust_on_limit(current_batch_size, current_sleep)
                            adjusted = True
                            logger.warning(f"检测到限流，调整策略 | batch_size: {old_batch_size}→{current_batch_size}, sleep: {old_sleep}s→{current_sleep}s")
                            yield f"data: {json.dumps({'type': 'adjust', 'message': f'检测到限流，降级策略 | batch_size={current_batch_size}, sleep={current_sleep}s'})}\n\n"
                    else:
                        error_info = {
                            'account_id': result['account_id'],
                            'account_name': result['account_name'],
                            'error': result.get('error', '未知错误')
                        }
                        errors.append(error_info)
                        yield f"data: {json.dumps({'type': 'error', **error_info})}\n\n"

                if not speedup_checked and success_count >= 100 and wait_count == 0:
                    old_batch_size = current_batch_size
                    old_sleep = current_sleep
                    current_batch_size, current_sleep = strategy.adjust_on_success(current_batch_size, current_sleep, strategy_name, success_count)
                    if current_batch_size != old_batch_size or current_sleep != old_sleep:
                        speedup_checked = True
                        logger.info(f"运行流畅，微量提速 | batch_size: {old_batch_size}→{current_batch_size}, sleep: {old_sleep}s→{current_sleep}s")
                        yield f"data: {json.dumps({'type': 'adjust', 'message': f'运行流畅，微量提速 | batch_size={current_batch_size}, sleep={current_sleep}s'})}\n\n"

                batch_index += actual_batch_size
                batch_end_index = min(batch_index, len(accounts))
                yield f"data: {json.dumps({'type': 'progress', 'current': batch_end_index, 'total': total_accounts, 'success': success_count, 'pending': len(pending_accounts), 'message': f'批次完成：已处理 {batch_end_index}/{total_accounts} 个账号'})}\n\n"

                if batch_index < len(accounts):
                    await asyncio.sleep(current_sleep)

            retry_count = 0
            max_retries = 6
            while pending_accounts and retry_count < max_retries:
                retry_count += 1

                # 等待10秒，避免Nginx超时
                yield f"data: {json.dumps({'type': 'retry_wait', 'message': f'配额不足，等待10秒后重试（剩余{len(pending_accounts)}个账号）', 'pending_count': len(pending_accounts), 'retry': retry_count})}\n\n"
                await asyncio.sleep(10)

                still_pending = []
                for pending in pending_accounts:
                    account = pending['account']
                    index = pending['index']

                    result = await query_account_positions(account, index)

                    if result['success']:
                        if result['positions']:
                            all_positions.extend(result['positions'])
                            yield f"data: {json.dumps({'type': 'data', 'account_id': result['account_id'], 'account_name': result['account_name'], 'positions': result['positions']})}\n\n"

                        success_count += 1
                    elif result.get('pending'):
                        still_pending.append(result)
                    else:
                        error_info = {
                            'account_id': result['account_id'],
                            'account_name': result['account_name'],
                            'error': result.get('error', '未知错误')
                        }
                        errors.append(error_info)
                        yield f"data: {json.dumps({'type': 'error', **error_info})}\n\n"

                pending_accounts = still_pending

            yield f"data: {json.dumps({'type': 'complete', 'total_positions': len(all_positions), 'success_count': success_count, 'total_accounts': total_accounts, 'errors': errors})}\n\n"

            if 'binance_service' in locals():
                await binance_service.close(caller="stream_positions")

        except Exception as e:
            logger.exception(f"流式持仓查询失败: {e}")
            yield f"data: {json.dumps({'type': 'fatal_error', 'message': str(e)})}\n\n"
            if 'binance_service' in locals():
                await binance_service.close(caller="stream_positions_error")

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

@router.post("/accounts/balance/stream")
async def stream_accounts_balance(
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):

    try:
        body = await request.json()
        account_ids = body.get('account_ids', None)
    except:
        account_ids = None

    async def generate():
        try:
            # 预先加载数据
            if current_user.is_admin:
                query = select(TradingAccount)
                if account_ids:
                    query = query.where(TradingAccount.id.in_(account_ids))
                result = await db.execute(query)
            else:
                query = select(TradingAccount).filter(
                    (TradingAccount.team_leader_id == current_user.id) |
                    (TradingAccount.user_id == current_user.id)
                )
                if account_ids:
                    query = query.where(TradingAccount.id.in_(account_ids))
                result = await db.execute(query)

            accounts = result.scalars().all()

            if not accounts:
                yield f"data: {json.dumps({'type': 'complete', 'message': '无可用账号'})}\n\n"
                return

            binance_service = BinanceService()
            await binance_service.initialize()

            total_accounts = len(accounts)
            success_count = 0
            all_balances = []
            errors = []

            api_weight = 5
            strategy = get_dynamic_strategy(api_weight)
            config = strategy.get_recommended_config(total_accounts)

            batch_size = config['batch_size']
            sleep_time = config['sleep_time']
            strategy_name = config['strategy']
            estimated_time = config['estimated_time']

            logger.info(f"流式余额查询启动 | 账号:{total_accounts}个 | 策略:{strategy_name} | batch_size:{batch_size} | sleep:{sleep_time}s | 预计:{estimated_time}s")
            yield f"data: {json.dumps({'type': 'progress', 'current': 0, 'total': total_accounts, 'message': f'开始查询余额 | 策略:{strategy_name} | 预计:{estimated_time}秒', 'strategy': strategy_name, 'estimated_time': estimated_time})}\n\n"

            # 收集需要更新的余额信息，延后处理
            balance_updates = []

            async def query_account_balance(account, index):
                try:
                    async with WeightContext('get_balance', is_background=False, allow_wait=True):
                        account_info = await binance_service.get_account_info(
                            api_key=account.api_key,
                            secret_key=account.secret_key
                        )

                        total_balance = float(account_info.get('totalWalletBalance', 0))

                        balance_data = {
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'balance': total_balance,
                            'unrealized_pnl': float(account_info.get('totalUnrealizedProfit', 0)),
                            'available': float(account_info.get('availableBalance', 0)),
                            'index': index
                        }

                        # 收集余额更新信息，延后到流结束后处理
                        balance_updates.append({
                            'account_id': account.id,
                            'balance': total_balance,
                            'balance_insufficient': total_balance < 10
                        })

                        return {
                            'success': True,
                            **balance_data
                        }

                except HTTPException as e:
                    if e.status_code == 429 or '频繁' in str(e.detail):
                        return {
                            'success': False,
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'pending': True,
                            'message': '配额不足，等待中',
                            'index': index,
                            'account': account
                        }
                    else:
                        return {
                            'success': False,
                            'account_id': account.id,
                            'account_name': account.account_name,
                            'error': str(e.detail),
                            'index': index
                        }
                except Exception as e:
                    return {
                        'success': False,
                        'account_id': account.id,
                        'account_name': account.account_name,
                        'error': str(e),
                        'index': index
                    }

            pending_accounts = []
            wait_count = 0
            adjusted = False
            speedup_checked = False
            batch_index = 0
            current_batch_size = batch_size
            current_sleep = sleep_time

            while batch_index < len(accounts):
                batch = accounts[batch_index:batch_index + current_batch_size]
                batch_start_index = batch_index
                actual_batch_size = len(batch)

                tasks = [
                    query_account_balance(account, batch_start_index + i + 1)
                    for i, account in enumerate(batch)
                ]

                batch_results = await asyncio.gather(*tasks, return_exceptions=True)

                for result in batch_results:
                    if isinstance(result, Exception):
                        logger.error(f"批量查询异常: {result}", exception=result)
                        continue

                    if result['success']:
                        balance_data = {k: v for k, v in result.items() if k not in ['success', 'index']}
                        all_balances.append(balance_data)
                        yield f"data: {json.dumps({'type': 'data', **balance_data})}\n\n"
                        success_count += 1
                    elif result.get('pending'):
                        pending_accounts.append(result)
                        wait_count += 1
                        yield f"data: {json.dumps({'type': 'waiting', 'account_id': result['account_id'], 'account_name': result['account_name'], 'message': result['message']})}\n\n"

                        if not adjusted and wait_count >= 2:
                            old_batch_size = current_batch_size
                            old_sleep = current_sleep
                            current_batch_size, current_sleep = strategy.adjust_on_limit(current_batch_size, current_sleep)
                            adjusted = True
                            logger.warning(f"检测到限流，调整策略 | batch_size: {old_batch_size}→{current_batch_size}, sleep: {old_sleep}s→{current_sleep}s")
                            yield f"data: {json.dumps({'type': 'adjust', 'message': f'检测到限流，降级策略 | batch_size={current_batch_size}, sleep={current_sleep}s'})}\n\n"
                    else:
                        error_info = {
                            'account_id': result['account_id'],
                            'account_name': result['account_name'],
                            'error': result.get('error', '未知错误')
                        }
                        errors.append(error_info)
                        yield f"data: {json.dumps({'type': 'error', **error_info})}\n\n"

                if not speedup_checked and success_count >= 100 and wait_count == 0:
                    old_batch_size = current_batch_size
                    old_sleep = current_sleep
                    current_batch_size, current_sleep = strategy.adjust_on_success(current_batch_size, current_sleep, strategy_name, success_count)
                    if current_batch_size != old_batch_size or current_sleep != old_sleep:
                        speedup_checked = True
                        logger.info(f"运行流畅，微量提速 | batch_size: {old_batch_size}→{current_batch_size}, sleep: {old_sleep}s→{current_sleep}s")
                        yield f"data: {json.dumps({'type': 'adjust', 'message': f'运行流畅，微量提速 | batch_size={current_batch_size}, sleep={current_sleep}s'})}\n\n"

                batch_index += actual_batch_size
                batch_end_index = min(batch_index, len(accounts))
                yield f"data: {json.dumps({'type': 'progress', 'current': batch_end_index, 'total': total_accounts, 'success': success_count, 'pending': len(pending_accounts), 'message': f'批次完成：已处理 {batch_end_index}/{total_accounts} 个账号'})}\n\n"

                if batch_index < len(accounts):
                    await asyncio.sleep(current_sleep)

            retry_count = 0
            max_retries = 6
            while pending_accounts and retry_count < max_retries:
                retry_count += 1

                yield f"data: {json.dumps({'type': 'retry_wait', 'message': f'配额不足，等待10秒后重试（剩余{len(pending_accounts)}个账号）', 'pending_count': len(pending_accounts), 'retry': retry_count})}\n\n"
                await asyncio.sleep(10)

                still_pending = []
                for pending in pending_accounts:
                    account = pending['account']
                    index = pending['index']

                    result = await query_account_balance(account, index)

                    if result['success']:
                        balance_data = {k: v for k, v in result.items() if k not in ['success', 'index']}
                        all_balances.append(balance_data)
                        yield f"data: {json.dumps({'type': 'data', **balance_data})}\n\n"
                        success_count += 1
                    elif result.get('pending'):
                        still_pending.append(result)
                    else:
                        error_info = {
                            'account_id': result['account_id'],
                            'account_name': result['account_name'],
                            'error': result.get('error', '未知错误')
                        }
                        errors.append(error_info)
                        yield f"data: {json.dumps({'type': 'error', **error_info})}\n\n"

                pending_accounts = still_pending

            # 流结束后，批量更新余额到数据库
            if balance_updates:
                try:
                    from app.core.database import AsyncSessionLocal
                    async with AsyncSessionLocal() as update_db:
                        for update in balance_updates:
                            result = await update_db.execute(
                                select(TradingAccount).where(TradingAccount.id == update['account_id'])
                            )
                            account = result.scalar_one_or_none()
                            if account:
                                account.balance_usdt = update['balance']
                                account.last_balance_check = datetime.now(timezone.utc)
                                account.balance_insufficient = update['balance_insufficient']
                        await update_db.commit()
                        logger.debug(f"批量更新 {len(balance_updates)} 个账号余额完成")
                except Exception as e:
                    logger.exception(f"批量更新账号余额失败: {e}")

            yield f"data: {json.dumps({'type': 'complete', 'total_balances': len(all_balances), 'success_count': success_count, 'total_accounts': total_accounts, 'errors': errors})}\n\n"

            if 'binance_service' in locals():
                await binance_service.close(caller="stream_balances")

        except Exception as e:
            logger.exception(f"流式余额查询失败: {e}")
            yield f"data: {json.dumps({'type': 'fatal_error', 'message': str(e)})}\n\n"
            if 'binance_service' in locals():
                await binance_service.close(caller="stream_balances_error")

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
