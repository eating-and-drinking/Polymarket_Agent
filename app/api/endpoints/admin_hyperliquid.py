"""
后台管理员 - Hyperliquid 跟单数据查看
管理员可以查看所有跟单用户的数据和统计
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, join
from typing import List, Optional
from pydantic import BaseModel

from app.core.database import get_async_db
from app.models.models import User
from app.models.hyperliquid_models import HLUser, HLCopyConfig, HLCopyTrade, HLWallet, CopyStatus
from app.api.endpoints.auth import get_current_admin_user
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()

class HLUserInfo(BaseModel):
    id: int
    username: str
    email: str
    is_active: bool
    has_binance_config: bool
    total_configs: int
    active_configs: int
    total_trades: int
    total_pnl: float
    created_at: str

class CopyConfigAdmin(BaseModel):
    id: int
    user_email: str
    wallet_address: str
    status: str
    copy_ratio: float
    total_copied_trades: int
    successful_trades: int
    failed_trades: int
    total_pnl: float
    created_at: str
    started_at: Optional[str]

class CopyTradeAdmin(BaseModel):
    id: int
    user_email: str
    wallet_address: str
    symbol: str
    side: str
    size: float
    status: str
    pnl: float
    binance_order_id: Optional[str]
    created_at: str
    executed_at: Optional[str]

class SystemStats(BaseModel):
    total_users: int
    active_users: int
    users_with_binance: int
    total_configs: int
    active_configs: int
    total_trades: int
    total_pnl: float
    success_rate: float

@router.get("/users", response_model=List[HLUserInfo])
async def get_all_hl_users(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    try:
        result = await db.execute(select(HLUser).offset(skip).limit(limit))
        users = result.scalars().all()

        result_list = []
        for user in users:
            # Get configs for this user
            config_result = await db.execute(
                select(HLCopyConfig).filter(HLCopyConfig.user_id == user.id)
            )
            configs = config_result.scalars().all()
            total_configs = len(configs)
            active_configs = len([c for c in configs if c.status == CopyStatus.ACTIVE])

            total_trades = sum(c.total_copied_trades for c in configs)
            total_pnl = sum(c.total_pnl for c in configs)

            result_list.append(HLUserInfo(
                id=user.id,
                username=user.username,
                email=user.email,
                is_active=user.is_active,
                has_binance_config=user.has_binance_config,
                total_configs=total_configs,
                active_configs=active_configs,
                total_trades=total_trades,
                total_pnl=total_pnl,
                created_at=user.created_at.isoformat()
            ))

        return result_list

    except Exception as e:
        logger.exception(f"获取跟单用户列表失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取失败: {str(e)}"
        )

@router.get("/configs", response_model=List[CopyConfigAdmin])
async def get_all_copy_configs(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    status_filter: Optional[str] = Query(None),
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    try:
        query = select(HLCopyConfig)

        if status_filter:
            query = query.filter(HLCopyConfig.status == status_filter)

        query = query.offset(skip).limit(limit)
        result = await db.execute(query)
        configs = result.scalars().all()

        # Fetch users and wallets
        user_ids = set(c.user_id for c in configs)
        wallet_ids = set(c.wallet_id for c in configs)

        user_result = await db.execute(select(HLUser).filter(HLUser.id.in_(user_ids)))
        users = user_result.scalars().all()
        user_map = {u.id: u for u in users}

        wallet_result = await db.execute(select(HLWallet).filter(HLWallet.id.in_(wallet_ids)))
        wallets = wallet_result.scalars().all()
        wallet_map = {w.id: w for w in wallets}

        result_list = []
        for config in configs:
            user = user_map.get(config.user_id)
            wallet = wallet_map.get(config.wallet_id)
            result_list.append(CopyConfigAdmin(
                id=config.id,
                user_email=user.email if user else "",
                wallet_address=wallet.address if wallet else "",
                status=config.status.value,
                copy_ratio=config.copy_ratio,
                total_copied_trades=config.total_copied_trades,
                successful_trades=config.successful_trades,
                failed_trades=config.failed_trades,
                total_pnl=config.total_pnl,
                created_at=config.created_at.isoformat(),
                started_at=config.started_at.isoformat() if config.started_at else None
            ))

        return result_list

    except Exception as e:
        logger.exception(f"获取跟单配置失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取失败: {str(e)}"
        )

@router.get("/trades", response_model=List[CopyTradeAdmin])
async def get_all_copy_trades(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    try:
        result = await db.execute(
            select(HLCopyTrade)
            .join(HLCopyConfig)
            .order_by(HLCopyTrade.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        trades = result.scalars().all()

        # Fetch configs and users
        config_ids = set(t.config_id for t in trades)
        config_result = await db.execute(select(HLCopyConfig).filter(HLCopyConfig.id.in_(config_ids)))
        configs = config_result.scalars().all()
        config_map = {c.id: c for c in configs}

        user_ids = set(c.user_id for c in configs)
        user_result = await db.execute(select(HLUser).filter(HLUser.id.in_(user_ids)))
        users = user_result.scalars().all()
        user_map = {u.id: u for u in users}

        result_list = []
        for trade in trades:
            config = config_map.get(trade.config_id)
            user = user_map.get(config.user_id) if config else None
            result_list.append(CopyTradeAdmin(
                id=trade.id,
                user_email=user.email if user else "",
                wallet_address=trade.source_wallet,
                symbol=trade.symbol,
                side=trade.side,
                size=trade.size,
                status=trade.status,
                pnl=trade.pnl,
                binance_order_id=trade.binance_order_id,
                created_at=trade.created_at.isoformat(),
                executed_at=trade.executed_at.isoformat() if trade.executed_at else None
            ))

        return result_list

    except Exception as e:
        logger.exception(f"获取跟单交易记录失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取失败: {str(e)}"
        )

@router.get("/stats", response_model=SystemStats)
async def get_system_stats(
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    try:
        total_users = await db.scalar(select(func.count(HLUser.id)))
        active_users = await db.scalar(select(func.count(HLUser.id)).filter(HLUser.is_active == True))
        users_with_binance = await db.scalar(select(func.count(HLUser.id)).filter(HLUser.has_binance_config == True))

        total_configs = await db.scalar(select(func.count(HLCopyConfig.id)))
        active_configs = await db.scalar(select(func.count(HLCopyConfig.id)).filter(HLCopyConfig.status == CopyStatus.ACTIVE))

        total_trades = await db.scalar(select(func.count(HLCopyTrade.id)))
        successful_trades = await db.scalar(select(func.count(HLCopyTrade.id)).filter(HLCopyTrade.status == 'executed'))

        total_pnl_result = await db.execute(select(func.sum(HLCopyConfig.total_pnl)))
        total_pnl = total_pnl_result.scalar() or 0.0

        success_rate = (successful_trades / total_trades * 100) if total_trades > 0 else 0.0

        return SystemStats(
            total_users=total_users or 0,
            active_users=active_users or 0,
            users_with_binance=users_with_binance or 0,
            total_configs=total_configs or 0,
            active_configs=active_configs or 0,
            total_trades=total_trades or 0,
            total_pnl=total_pnl,
            success_rate=success_rate
        )

    except Exception as e:
        logger.exception(f"获取系统统计失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取失败: {str(e)}"
        )

@router.get("/user/{user_id}/configs", response_model=List[CopyConfigAdmin])
async def get_user_configs(
    user_id: int,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    try:
        result = await db.execute(select(HLUser).filter(HLUser.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="用户不存在"
            )

        config_result = await db.execute(select(HLCopyConfig).filter(HLCopyConfig.user_id == user_id))
        configs = config_result.scalars().all()

        # Fetch wallets
        wallet_ids = set(c.wallet_id for c in configs)
        wallet_result = await db.execute(select(HLWallet).filter(HLWallet.id.in_(wallet_ids)))
        wallets = wallet_result.scalars().all()
        wallet_map = {w.id: w for w in wallets}

        result_list = []
        for config in configs:
            wallet = wallet_map.get(config.wallet_id)
            result_list.append(CopyConfigAdmin(
                id=config.id,
                user_email=user.email,
                wallet_address=wallet.address if wallet else "",
                status=config.status.value,
                copy_ratio=config.copy_ratio,
                total_copied_trades=config.total_copied_trades,
                successful_trades=config.successful_trades,
                failed_trades=config.failed_trades,
                total_pnl=config.total_pnl,
                created_at=config.created_at.isoformat(),
                started_at=config.started_at.isoformat() if config.started_at else None
            ))

        return result_list

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取用户配置失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取失败: {str(e)}"
        )
