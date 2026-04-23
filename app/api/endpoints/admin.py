"""
管理员API
"""
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, delete
from typing import List, Dict, Any
import asyncio
from datetime import datetime, timezone, timedelta
from app.core.database import get_async_db
from app.models.models import User, TradingAccount, Order, SystemConfig
from app.models.schemas import User as UserSchema, TradingAccount as TradingAccountSchema, UserCreate, UserUpdate, TradingAccountActivate
from app.api.endpoints.auth import get_current_admin_user, get_password_hash
from app.services.binance.trading_service import BinanceService
from app.utils.logger import setup_logger
from app.core.rate_limiter_integration import WeightContext

logger = setup_logger(__name__)

router = APIRouter()

# 币安API速率限制：使用信号量控制并发请求数量
rate_limiter = asyncio.Semaphore(25)  # 优化：提升并发数

async def get_balance_threshold(db: AsyncSession) -> float:
    result = await db.execute(
        select(SystemConfig).filter(SystemConfig.config_key == 'balance_threshold')
    )
    config = result.scalar_one_or_none()
    if config and config.config_value:
        try:
            return float(config.config_value)
        except (ValueError, TypeError):
            pass
    return 10.0

@router.get("/stats")
async def get_system_stats(
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    total_users = await db.scalar(select(func.count(User.id)))
    active_users = await db.scalar(select(func.count(User.id)).filter(User.is_active == True))
    total_accounts = await db.scalar(select(func.count(TradingAccount.id)))
    active_accounts = await db.scalar(select(func.count(TradingAccount.id)).filter(TradingAccount.is_active == True))
    insufficient_accounts = await db.scalar(select(func.count(TradingAccount.id)).filter(TradingAccount.balance_insufficient == True))
    total_orders = await db.scalar(select(func.count(Order.id)))
    pending_orders = await db.scalar(select(func.count(Order.id)).filter(Order.status == 'NEW'))
    filled_orders = await db.scalar(select(func.count(Order.id)).filter(Order.status == 'FILLED'))

    return {
        "users": {
            "total": total_users or 0,
            "active": active_users or 0,
            "inactive": (total_users or 0) - (active_users or 0)
        },
        "accounts": {
            "total": total_accounts or 0,
            "active": active_accounts or 0,
            "insufficient": insufficient_accounts or 0
        },
        "orders": {
            "total": total_orders or 0,
            "pending": pending_orders or 0,
            "filled": filled_orders or 0,
            "cancelled": (total_orders or 0) - (pending_orders or 0) - (filled_orders or 0)
        }
    }

@router.get("/users", response_model=List[UserSchema])
async def get_all_users(
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(
        select(User).order_by(User.created_at.desc()).offset(skip).limit(limit)
    )
    users = result.scalars().all()
    return users

@router.post("/users", response_model=UserSchema)
async def create_user(
    user_data: UserCreate,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(User).filter(User.email == user_data.email))
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise HTTPException(
            status_code=400,
            detail="邮箱已存在"
        )

    hashed_password = get_password_hash(user_data.password)
    user = User(
        username=user_data.username,
        email=user_data.email,
        hashed_password=hashed_password,
        is_admin=False,
        is_active=True
    )

    db.add(user)
    await db.commit()
    await db.refresh(user)

    logger.info(f"管理员 {current_user.username} 创建新用户: {user_data.username}，邮箱: {user_data.email}")

    return user

@router.put("/users/{user_id}/toggle")
async def toggle_user_status(
    user_id: int,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(User).filter(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user.is_admin and user.id == current_user.id:
        raise HTTPException(status_code=400, detail="不能禁用自己")

    user.is_active = not user.is_active
    await db.commit()
    await db.refresh(user)

    logger.info(f"管理员 {current_user.username} {'禁用' if not user.is_active else '启用'}用户: {user.username}")

    return {
        "message": f"用户{'禁用' if not user.is_active else '启用'}成功",
        "is_active": user.is_active
    }

@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(User).filter(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user.is_admin:
        raise HTTPException(status_code=400, detail="不能删除管理员账号")

    if user.id == current_user.id:
        raise HTTPException(status_code=400, detail="不能删除自己")

    # Check if user has trading accounts
    result = await db.execute(
        select(func.count(TradingAccount.id)).filter(TradingAccount.user_id == user_id)
    )
    trading_accounts = result.scalar() or 0

    if trading_accounts > 0:
        raise HTTPException(status_code=400, detail="该用户还有关联的交易账号，请先删除相关交易账号")

    username = user.username
    email = user.email
    await db.delete(user)
    await db.commit()

    logger.info(f"管理员 {current_user.username} 删除用户: {username}（邮箱: {email}）")

    return {"message": "用户删除成功"}

@router.put("/users/{user_id}")
async def update_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(User).filter(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user_data.username is not None:
        user.username = user_data.username

    if user_data.password is not None:
        user.hashed_password = get_password_hash(user_data.password)

    if user_data.is_active is not None:
        if user.is_admin and user.id == current_user.id and not user_data.is_active:
            raise HTTPException(status_code=400, detail="不能禁用自己")
        user.is_active = user_data.is_active

    await db.commit()
    await db.refresh(user)

    logger.info(f"管理员 {current_user.username} 修改用户信息: {user.username}（邮箱: {user.email}）")

    return user


@router.get("/accounts")
async def get_all_accounts(
    skip: int = 0,
    limit: int = None,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    query = select(TradingAccount).order_by(TradingAccount.id.desc())

    if limit is not None:
        query = query.offset(skip).limit(limit)

    result = await db.execute(query)
    accounts = result.scalars().all()

    result_list = []
    now = datetime.now(timezone.utc)

    # Fetch all users in one query
    user_ids = set()
    for account in accounts:
        user_ids.add(account.user_id)
        if account.team_leader_id:
            user_ids.add(account.team_leader_id)

    if user_ids:
        user_result = await db.execute(select(User).filter(User.id.in_(user_ids)))
        users = user_result.scalars().all()
        user_map = {u.id: u for u in users}
    else:
        user_map = {}

    for account in accounts:
        is_member_active = account.expire_at is not None and account.expire_at >= now

        if account.is_active and not is_member_active:
            account.is_active = False
            await db.commit()
            await db.refresh(account)

        account_dict = {
            "id": account.id,
            "user_id": account.user_id,
            "team_leader_id": account.team_leader_id,
            "account_name": account.account_name,
            "api_key": account.api_key,
            "secret_key": account.secret_key,
            "is_testnet": account.is_testnet,
            "is_active": account.is_active,
            "card_type": account.card_type,
            "expire_at": account.expire_at.isoformat() if account.expire_at else None,
            "balance_usdt": account.balance_usdt,
            "balance_insufficient": account.balance_insufficient,
            "created_at": account.created_at,
            "updated_at": account.updated_at,
            "last_balance_check": account.last_balance_check
        }

        if account.team_leader_id:
            team_leader = user_map.get(account.team_leader_id)
            if team_leader:
                account_dict["team_leader_username"] = team_leader.username
            else:
                account_dict["team_leader_username"] = None
        else:
            account_dict["team_leader_username"] = None

        is_valid_for_order = (
            account.is_active and
            account.expire_at is not None and
            account.expire_at >= now and
            not account.balance_insufficient
        )
        account_dict["can_order"] = is_valid_for_order
        account_dict["can_toggle"] = is_member_active

        owner = user_map.get(account.user_id)
        if owner:
            account_dict["owner_username"] = owner.username
            account_dict["owner_is_admin"] = owner.is_admin
        else:
            account_dict["owner_username"] = "未知用户"
            account_dict["owner_is_admin"] = False

        result_list.append(account_dict)

    total = await db.scalar(select(func.count(TradingAccount.id)))

    return {
        "items": result_list,
        "total": total or 0,
        "skip": skip,
        "limit": limit
    }

@router.post("/accounts/{account_id}/toggle")
async def toggle_account_status(
    account_id: int,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    now = datetime.now(timezone.utc)
    is_member_active = account.expire_at is not None and account.expire_at >= now

    if not is_member_active:
        raise HTTPException(
            status_code=400,
            detail="只有已激活且未过期的会员账号才能手动禁用/启用"
        )

    account.is_active = not account.is_active
    await db.commit()
    await db.refresh(account)

    return {
        "message": f"账号{'激活' if account.is_active else '禁用'}成功",
        "is_active": account.is_active
    }

@router.post("/accounts/{account_id}/activate")
async def activate_account(
    account_id: int,
    activate_data: TradingAccountActivate,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if activate_data.card_type == 'weekly':
        expire_at = datetime.now(timezone.utc) + timedelta(days=7)
    elif activate_data.card_type == 'monthly':
        expire_at = datetime.now(timezone.utc) + timedelta(days=30)
    else:
        raise HTTPException(
            status_code=400,
            detail="无效的卡类型，必须是 weekly 或 monthly"
        )

    if account.expire_at and account.expire_at > datetime.now(timezone.utc):
        base_time = account.expire_at
    else:
        base_time = datetime.now(timezone.utc)

    if activate_data.card_type == 'weekly':
        account.expire_at = base_time + timedelta(days=7)
    else:
        account.expire_at = base_time + timedelta(days=30)

    account.card_type = activate_data.card_type
    account.is_active = True
    await db.commit()
    await db.refresh(account)

    logger.info(f"管理员 {current_user.username} 为账号 {account.account_name} 激活会员, 卡类型: {activate_data.card_type}, 到期时间: {account.expire_at}")

    return {
        "message": "账号会员激活成功",
        "account_id": account.id,
        "account_name": account.account_name,
        "card_type": account.card_type,
        "expire_at": account.expire_at,
        "is_active": account.is_active
    }

@router.put("/accounts/{account_id}/change-team-leader")
async def change_account_team_leader(
    account_id: int,
    team_leader_id: int = None,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if team_leader_id is not None:
        result = await db.execute(select(User).filter(User.id == team_leader_id))
        team_leader = result.scalar_one_or_none()
        if not team_leader:
            raise HTTPException(status_code=400, detail="指定的团队长不存在")
        team_leader_name = team_leader.username
    else:
        team_leader_name = "管理员"

    old_team_leader_id = account.team_leader_id
    account.team_leader_id = team_leader_id
    await db.commit()
    await db.refresh(account)

    logger.info(f"管理员 {current_user.username} 将账号 {account.account_name} 的团队长从 {old_team_leader_id} 更改为 {team_leader_id}")

    return {
        "message": f"账号团队长已更改为 {team_leader_name}",
        "account_id": account.id,
        "team_leader_id": account.team_leader_id
    }

@router.post("/batch-check-balance")
async def admin_batch_check_balance(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount))
    accounts = result.scalars().all()
    logger.info(f"找到 {len(accounts)} 个账号，将全部检查余额")

    binance_service = BinanceService()
    await binance_service.initialize()

    try:
        threshold = await get_balance_threshold(db)

        async def check_account_balance(account):
            async with rate_limiter:
                try:
                    logger.info(f"检查账号 {account.account_name} 的余额")
                    async with WeightContext('get_balance'):
                        balance = await binance_service.get_balance(account.api_key, account.secret_key)
                    account.balance_usdt = balance
                    account.balance_insufficient = balance < threshold
                    logger.info(f"账号 {account.account_name} 余额检查成功: {balance}")

                    if balance < threshold:
                        balance_status = "不足"
                    elif balance < threshold * 2:
                        balance_status = "紧张"
                    else:
                        balance_status = "充足"

                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "user_id": account.user_id,
                        "balance": balance,
                        "insufficient": account.balance_insufficient,
                        "balance_status": balance_status,
                        "status": "success"
                    }
                except Exception as e:
                    logger.exception(f"账号 {account.account_name} 余额检查失败: {e}")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "user_id": account.user_id,
                        "balance": 0,
                        "insufficient": True,
                        "balance_status": "错误",
                        "status": "error",
                        "error": str(e)
                    }

        tasks = [check_account_balance(account) for account in accounts]
        results = await asyncio.gather(*tasks)

        await db.commit()
        return {"results": list(results)}
    finally:
        await binance_service.close(caller="admin_batch_check_balance")

@router.get("/config")
async def get_system_config(
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(SystemConfig))
    configs = result.scalars().all()
    return {config.config_key: config.config_value for config in configs}

@router.post("/config")
async def update_system_config(
    config_data: Dict[str, Any],
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    for key, value in config_data.items():
        if key == 'balance_threshold':
            try:
                threshold = float(value)
                if threshold < 0:
                    raise HTTPException(status_code=400, detail="余额阈值不能为负数")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="余额阈值必须是有效的数字")

        elif key == 'api_timeout':
            try:
                timeout = int(value)
                if timeout < 10 or timeout > 180:
                    raise HTTPException(status_code=400, detail="API请求超时必须在10-180秒之间")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="API请求超时必须是有效的整数")

        elif key == 'price_update_interval':
            try:
                interval = int(value)
                if interval < 1 or interval > 60:
                    raise HTTPException(status_code=400, detail="价格更新间隔必须在1-60秒之间")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="价格更新间隔必须是有效的整数")

        result = await db.execute(select(SystemConfig).filter(SystemConfig.config_key == key))
        config = result.scalar_one_or_none()
        if config:
            config.config_value = str(value)
        else:
            # 根据配置键确定类型
            if key in ['balance_threshold']:
                config_type = "float"
            elif key in ['api_timeout', 'price_update_interval']:
                config_type = "integer"
            elif key in ['enable_testnet']:
                config_type = "boolean"
            else:
                config_type = "string"

            config = SystemConfig(
                config_key=key,
                config_value=str(value),
                config_type=config_type
            )
            db.add(config)

    await db.commit()

    if 'api_timeout' in config_data:
        binance_service = None
        try:
            from app.services.binance.trading_service import BinanceService
            binance_service = BinanceService()
            await binance_service.initialize()
            await binance_service.get_api_timeout()
            logger.info(f"API超时配置已更新为: {config_data['api_timeout']}秒")
        except Exception as e:
            logger.warning(f"更新API超时配置失败: {e}")
        finally:
            if binance_service:
                await binance_service.close(caller="update_system_config")

    return {"message": "配置更新成功"}

@router.post("/cleanup")
async def cleanup_old_data(
    cleanup_data: Dict[str, Any],
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    days = cleanup_data.get('days', 30)
    delete_all = cleanup_data.get('delete_all', False)

    if delete_all:
        await db.execute(delete(Order))
        await db.execute(delete(TradingAccount))
        await db.execute(delete(User).where(User.is_admin == False))

        await db.commit()

        logger.info(f"管理员 {current_user.username} 执行了删除全部数据操作")

        return {
            "message": "全部数据清理完成"
        }
    else:
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)
        result = await db.execute(delete(Order).where(Order.created_at < cutoff_date))
        deleted_orders = result.rowcount

        await db.commit()

        logger.info(f"管理员 {current_user.username} 清理了 {days} 天前的历史订单数据，删除了 {deleted_orders} 条订单记录")

        return {
            "message": f"清理{days}天前的历史订单数据完成",
            "deleted_orders": deleted_orders
        }
