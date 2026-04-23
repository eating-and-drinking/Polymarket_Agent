"""
交易账号管理API
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import List
import asyncio
from datetime import datetime, timezone
from app.core.database import get_async_db
from app.models.models import TradingAccount, User, SystemConfig
from app.models.schemas import TradingAccount as TradingAccountSchema, TradingAccountCreate, TradingAccountUpdate, TradingAccountActivate
from app.api.endpoints.auth import get_current_active_user, get_current_admin_user
from app.services.binance.trading_service import BinanceService
from app.utils.encryption import encryption_service
from app.utils.data_masking import mask_api_key, mask_secret_key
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

@router.get("/")
async def get_accounts(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    if current_user.is_admin:
        result = await db.execute(select(TradingAccount))
        accounts = result.scalars().all()
    else:
        result = await db.execute(
            select(TradingAccount).filter(
                (TradingAccount.team_leader_id == current_user.id) |
                (TradingAccount.user_id == current_user.id)
            )
        )
        accounts = result.scalars().all()

    result_list = []
    now = datetime.now(timezone.utc)

    # Fetch all owner and team_leader users in one query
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

        try:
            decrypted_api_key = encryption_service.decrypt(account.api_key) if encryption_service.is_encrypted(account.api_key) else account.api_key
            decrypted_secret_key = encryption_service.decrypt(account.secret_key) if encryption_service.is_encrypted(account.secret_key) else account.secret_key

            masked_api_key = mask_api_key(decrypted_api_key)
            masked_secret_key = mask_secret_key(decrypted_secret_key)
        except Exception as e:
            logger.exception(f"Failed to decrypt API keys for account {account.id}: {e}")
            masked_api_key = "****"
            masked_secret_key = "****"

        account_dict = {
            "id": account.id,
            "user_id": account.user_id,
            "team_leader_id": account.team_leader_id,
            "account_name": account.account_name,
            "api_key": masked_api_key,
            "secret_key": masked_secret_key,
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

        if account.team_leader_id:
            team_leader = user_map.get(account.team_leader_id)
            if team_leader:
                account_dict["team_leader_username"] = team_leader.username
            else:
                account_dict["team_leader_username"] = None
        else:
            account_dict["team_leader_username"] = None

        result_list.append(account_dict)

    return result_list

@router.post("/", response_model=TradingAccountSchema)
async def create_account(
    account: TradingAccountCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    api_key = account.api_key
    secret_key = account.secret_key

    try:
        async with BinanceService() as binance_service:
            account_info = await binance_service.get_account_info(api_key, secret_key)
    except Exception as e:
        logger.error(f"API key validation failed for account {account.account_name}")
        raise HTTPException(status_code=400, detail=f"API密钥验证失败: {str(e)}")

    # 检查该 API Key 是否已被其他用户绑定
    encrypted_api_key = encryption_service.encrypt(api_key)
    encrypted_secret_key = encryption_service.encrypt(secret_key)
    result = await db.execute(
        select(TradingAccount).filter(
            TradingAccount.api_key == encrypted_api_key,
            TradingAccount.bound_user_id.isnot(None)
        )
    )
    existing_account = result.scalar_one_or_none()

    if existing_account:
        raise HTTPException(status_code=400, detail="该API密钥已被其他用户绑定")

    # 检查当前用户是否已绑定过账户（每个用户只能绑定一个账户）
    result = await db.execute(
        select(TradingAccount).filter(TradingAccount.bound_user_id == current_user.id)
    )
    user_existing_account = result.scalar_one_or_none()

    if user_existing_account:
        raise HTTPException(status_code=400, detail="您已绑定过账户，每个用户只能绑定一个账户")

    logger.info(f"Creating account {account.account_name} for user {current_user.username} with encrypted keys")

    if not current_user.is_admin:
        team_leader_id = current_user.id
    else:
        team_leader_id = account.team_leader_id

        if team_leader_id is not None:
            result = await db.execute(select(User).filter(User.id == team_leader_id))
            team_leader = result.scalar_one_or_none()
            if not team_leader:
                raise HTTPException(status_code=400, detail="指定的团队长不存在")

    db_account = TradingAccount(
        user_id=current_user.id,
        bound_user_id=current_user.id,
        team_leader_id=team_leader_id,
        account_name=account.account_name,
        api_key=encrypted_api_key,
        secret_key=encrypted_secret_key,
        is_testnet=account.is_testnet,
        is_active=False
    )

    db.add(db_account)
    await db.commit()
    await db.refresh(db_account)

    return db_account

@router.put("/{account_id}", response_model=TradingAccountSchema)
async def update_account(
    account_id: int,
    account_update: TradingAccountUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足")

    update_dict = account_update.dict(exclude_unset=True)

    if 'team_leader_id' in update_dict:
        if not current_user.is_admin:
            raise HTTPException(status_code=403, detail="只有管理员可以更改团队长")
        if update_dict['team_leader_id'] is not None:
            result = await db.execute(select(User).filter(User.id == update_dict['team_leader_id']))
            team_leader = result.scalar_one_or_none()
            if not team_leader:
                raise HTTPException(status_code=400, detail="指定的团队长不存在")

    if 'api_key' in update_dict:
        update_dict['api_key'] = encryption_service.encrypt(update_dict['api_key'])

    if 'secret_key' in update_dict:
        update_dict['secret_key'] = encryption_service.encrypt(update_dict['secret_key'])

    for field, value in update_dict.items():
        setattr(account, field, value)

    await db.commit()
    await db.refresh(account)
    return account

@router.delete("/{account_id}")
async def delete_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足")

    await db.delete(account)
    await db.commit()
    return {"message": "账号删除成功"}

@router.post("/{account_id}/check-balance")
async def check_account_balance(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足")

    try:
        async with BinanceService() as binance_service:
            api_key_preview = account.api_key[:10] + "..." if len(account.api_key) > 10 else account.api_key
            logger.debug(f"检查账号 {account.account_name} (ID: {account.id}) 余额，API密钥前缀: {api_key_preview}")

            async with WeightContext('get_balance'):
                balance = await binance_service.get_balance(account.api_key, account.secret_key)

            threshold = await get_balance_threshold(db)
            account.balance_usdt = balance
            account.balance_insufficient = balance < threshold
            await db.commit()

            return {
                "balance": balance,
                "insufficient": account.balance_insufficient
            }
    except ValueError as e:
        error_msg = str(e).replace('{', '{{').replace('}', '}}')
        logger.error(f"账号 {account.account_name} (ID: {account.id}) API密钥格式错误: {error_msg}")
        raise HTTPException(status_code=400, detail=f"API密钥格式无效，请检查密钥是否正确。错误: {error_msg}")
    except Exception as e:
        error_msg = str(e).replace('{', '{{').replace('}', '}}')
        logger.exception(f"检查账号 {account.account_name} (ID: {account.id}) 余额失败: {error_msg}")
        raise HTTPException(status_code=500, detail=f"检查余额失败: {str(e)}")

@router.post("/batch-check-balance")
async def batch_check_balance(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    if current_user.is_admin:
        result = await db.execute(select(TradingAccount).filter(TradingAccount.is_active == True))
        accounts = result.scalars().all()
    else:
        result = await db.execute(
            select(TradingAccount).filter(
                ((TradingAccount.team_leader_id == current_user.id) |
                 (TradingAccount.user_id == current_user.id)),
                TradingAccount.is_active == True
            )
        )
        accounts = result.scalars().all()

    async with BinanceService() as binance_service:
        async def check_account_balance_item(account):
            async with rate_limiter:
                try:
                    async with WeightContext('get_balance'):
                        balance = await binance_service.get_balance(account.api_key, account.secret_key)
                    threshold = await get_balance_threshold(db)
                    account.balance_usdt = balance
                    account.balance_insufficient = balance < threshold
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "balance": balance,
                        "insufficient": account.balance_insufficient,
                        "status": "success"
                    }
                except Exception as e:
                    logger.error(f"Failed to check balance for account {account.id}")
                    return {
                        "account_id": account.id,
                        "account_name": account.account_name,
                        "balance": 0,
                        "insufficient": True,
                        "status": "error",
                        "error": str(e)
                    }

        tasks = [check_account_balance_item(account) for account in accounts]
        results = await asyncio.gather(*tasks)

        await db.commit()
        return {"results": list(results)}

@router.put("/{account_id}/toggle")
async def toggle_account_status(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    if not current_user.is_admin and account.team_leader_id != current_user.id and account.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足")

    if not account.is_active:
        if not account.card_type:
            raise HTTPException(status_code=400, detail="账号未激活，无法启用。请先激活账号。")

        if account.expire_at:
            now = datetime.now(timezone.utc)
            if account.expire_at < now:
                raise HTTPException(
                    status_code=400,
                    detail=f"账号已过期（过期时间：{account.expire_at.strftime('%Y-%m-%d %H:%M:%S')}），无法启用。请续费后再启用。"
                )

    account.is_active = not account.is_active
    await db.commit()
    await db.refresh(account)

    return {
        "message": f"账号{'启用' if account.is_active else '禁用'}成功",
        "is_active": account.is_active
    }

@router.post("/{account_id}/unbind")
async def unbind_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
):
    """解绑账户，清除绑定记录，允许重新绑定"""
    result = await db.execute(select(TradingAccount).filter(TradingAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")

    # 权限检查：只有绑定的用户或管理员可以解绑
    if not current_user.is_admin and account.bound_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="权限不足，只有绑定用户或管理员可以解绑")

    # 清除绑定记录
    account.bound_user_id = None
    await db.commit()

    logger.info(f"User {current_user.id} unbound account {account_id}")

    return {"message": "解绑成功，可以重新绑定其他账户"}
