"""
币安 KOL 账户管理 API
包括 KOL 账户的添加、查询、删除等功能
只有通过审核的币安 KOL 才能使用这些接口
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.models.hyperliquid_models import BinanceKolAccount, BinancePortfolioData
from app.models.models import User
from app.api.endpoints.auth import get_current_active_user
from app.api.endpoints.kol import is_verified_kol
from app.services.binance.monitor_service import get_binance_monitor
from app.services.shared.kol_notification import notify_kol_change
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


# ============ Pydantic Models ============

class BinanceKolAccountCreate(BaseModel):
    """创建币安 KOL 账户请求"""
    name: str = Field(..., min_length=1, max_length=100, description="账户名称")
    api_key: str = Field(..., min_length=10, description="币安 API Key")
    api_secret: str = Field(..., min_length=10, description="币安 API Secret（用于查询持仓）")
    is_testnet: bool = Field(False, description="是否使用测试网")


class BinanceKolAccountResponse(BaseModel):
    """币安 KOL 账户响应"""
    id: int
    user_id: int
    name: str
    api_key_display: str  # 只显示部分字符
    api_secret_display: str  # 只显示部分字符
    is_testnet: bool
    is_active: bool
    monitor_status: str
    created_at: str


class BinanceKolAccountUpdate(BaseModel):
    """更新币安 KOL 账户请求"""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    api_secret: Optional[str] = Field(None, min_length=10, description="币安 API Secret")
    is_testnet: Optional[bool] = None
    is_active: Optional[bool] = None


# ============ Helper Functions ============

def format_api_key_display(api_key: str) -> str:
    """格式化 API Key 显示（只显示前后各 4 位）"""
    if not api_key or len(api_key) < 8:
        return "****"
    return f"{api_key[:4]}...{api_key[-4:]}"


async def verify_kol_permission(db: AsyncSession, user_id: int, platform: str = "binance") -> None:
    """验证用户是否有 KOL 权限"""
    if not await is_verified_kol(db, user_id, platform):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"您还不是认证的 {platform} KOL，请先申请并等待审核"
        )


def datetime_to_str(dt: Optional[datetime]) -> str:
    """将 datetime 转换为 ISO 格式字符串"""
    return dt.isoformat() if dt else ""


# ============ API Endpoints ============

@router.get("/accounts", response_model=List[BinanceKolAccountResponse])
async def get_binance_kol_accounts(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> List[BinanceKolAccountResponse]:
    """获取当前用户的币安 KOL 账户列表

    只有通过审核的币安 KOL 才能访问此接口。
    """
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        ).order_by(BinanceKolAccount.created_at.desc())
    )
    accounts = result.scalars().all()

    return [
        BinanceKolAccountResponse(
            id=int(acc.id),  # type: ignore[arg-type]
            user_id=int(acc.user_id),  # type: ignore[arg-type]
            name=str(acc.name),  # type: ignore[arg-type]
            api_key_display=format_api_key_display(str(acc.api_key)),  # type: ignore[arg-type]
            api_secret_display=format_api_key_display(str(acc.api_secret)),  # type: ignore[arg-type]
            is_testnet=bool(acc.is_testnet),  # type: ignore[arg-type]
            is_active=bool(acc.is_active),  # type: ignore[arg-type]
            monitor_status=str(acc.monitor_status),  # type: ignore[arg-type]
            created_at=datetime_to_str(acc.created_at)  # type: ignore[arg-type]
        )
        for acc in accounts
    ]


@router.get("/accounts/{account_id}", response_model=BinanceKolAccountResponse)
async def get_binance_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> BinanceKolAccountResponse:
    """获取单个币安 KOL 账户详情"""
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.id == account_id,
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        )
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    return BinanceKolAccountResponse(
        id=int(account.id),  # type: ignore[arg-type]
        user_id=int(account.user_id),  # type: ignore[arg-type]
        name=str(account.name),  # type: ignore[arg-type]
        api_key_display=format_api_key_display(str(account.api_key)),  # type: ignore[arg-type]
        api_secret_display=format_api_key_display(str(account.api_secret)),  # type: ignore[arg-type]
        is_testnet=bool(account.is_testnet),  # type: ignore[arg-type]
        is_active=bool(account.is_active),  # type: ignore[arg-type]
        monitor_status=str(account.monitor_status),  # type: ignore[arg-type]
        created_at=datetime_to_str(account.created_at)  # type: ignore[arg-type]
    )


@router.post("/accounts", response_model=BinanceKolAccountResponse)
async def create_binance_kol_account(
    request: BinanceKolAccountCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> BinanceKolAccountResponse:
    """添加新的币安 KOL 账户

    只有通过审核的币安 KOL 才能添加账户。
    API Key 和 Secret 会加密存储。
    """
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    # 检查账户名称是否重复
    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.user_id == current_user.id,  # type: ignore[arg-type]
            BinanceKolAccount.name == request.name
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="账户名称已存在，请使用其他名称"
        )

    # 加密 API Key 和 Secret
    encrypted_api_key = encryption_service.encrypt(request.api_key)
    encrypted_api_secret = encryption_service.encrypt(request.api_secret)

    # 创建账户
    account = BinanceKolAccount(
        user_id=int(current_user.id),  # type: ignore[arg-type]
        name=request.name,
        api_key=encrypted_api_key,
        api_secret=encrypted_api_secret,
        is_testnet=request.is_testnet,
        is_active=True,
        monitor_status="stopped"
    )

    db.add(account)
    db.commit()
    db.refresh(account)

    logger.info(f"用户 {int(current_user.id)} 添加币安 KOL 账户: {int(account.id)}, name={request.name}")  # type: ignore[arg-type]

    return BinanceKolAccountResponse(
        id=int(account.id),  # type: ignore[arg-type]
        user_id=int(account.user_id),  # type: ignore[arg-type]
        name=str(account.name),  # type: ignore[arg-type]
        api_key_display=format_api_key_display(request.api_key),
        api_secret_display=format_api_key_display(request.api_secret),
        is_testnet=bool(account.is_testnet),  # type: ignore[arg-type]
        is_active=bool(account.is_active),  # type: ignore[arg-type]
        monitor_status=str(account.monitor_status),  # type: ignore[arg-type]
        created_at=datetime_to_str(account.created_at)  # type: ignore[arg-type]
    )


@router.put("/accounts/{account_id}", response_model=BinanceKolAccountResponse)
async def update_binance_kol_account(
    account_id: int,
    request: BinanceKolAccountUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> BinanceKolAccountResponse:
    """更新币安 KOL 账户信息"""
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.id == account_id,
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        )
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    # 更新字段
    if request.name is not None:
        account.name = request.name  # type: ignore[arg-type]
    if request.api_secret is not None:
        account.api_secret = encryption_service.encrypt(request.api_secret)  # type: ignore[arg-type]
    if request.is_testnet is not None:
        account.is_testnet = request.is_testnet  # type: ignore[arg-type]
    if request.is_active is not None:
        account.is_active = request.is_active  # type: ignore[arg-type]

    await db.commit()
    await db.refresh(account)

    user_id = int(current_user.id)  # type: ignore[arg-type]
    logger.info(f"用户 {user_id} 更新币安 KOL 账户: {account_id}")

    return BinanceKolAccountResponse(
        id=int(account.id),  # type: ignore[arg-type]
        user_id=int(account.user_id),  # type: ignore[arg-type]
        name=str(account.name),  # type: ignore[arg-type]
        api_key_display=format_api_key_display(str(account.api_key)),  # type: ignore[arg-type]
        api_secret_display=format_api_key_display(str(account.api_secret)),  # type: ignore[arg-type]
        is_testnet=bool(account.is_testnet),  # type: ignore[arg-type]
        is_active=bool(account.is_active),  # type: ignore[arg-type]
        monitor_status=str(account.monitor_status),  # type: ignore[arg-type]
        created_at=datetime_to_str(account.created_at)  # type: ignore[arg-type]
    )


@router.delete("/accounts/{account_id}")
async def delete_binance_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """删除币安 KOL 账户"""
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.id == account_id,
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        )
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    account_id_for_notify = account.id
    await db.delete(account)
    await db.commit()

    notify_kol_change(account_id_for_notify, "binance", action="delete")

    user_id = int(current_user.id)  # type: ignore[arg-type]
    logger.info(f"用户 {user_id} 删除币安 KOL 账户: {account_id}")

    return {"message": "账户删除成功", "account_id": account_id}


@router.post("/accounts/{account_id}/activate")
async def activate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """激活 KOL 账户监控

    激活后，系统会开始监控该账户的交易信号。
    """
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.id == account_id,
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        )
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    account.is_active = True  # type: ignore[arg-type]
    account.monitor_status = "pending"  # type: ignore[arg-type]
    await db.commit()

    user_id = int(current_user.id)  # type: ignore[arg-type]
    logger.info(f"用户 {user_id} 激活币安 KOL 账户: {account_id}")

    # 异步启动监控（不阻塞响应）
    monitor = get_binance_monitor()
    asyncio.create_task(monitor.add_kol_account(account_id))

    # 通知 follower KOL 账户激活
    notify_kol_change(account.id, "binance", action="activate")

    return {
        "message": "账户已激活，系统正在开始监控",
        "account_id": account_id,
        "monitor_status": "pending"
    }


@router.post("/accounts/{account_id}/deactivate")
async def deactivate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """停用 KOL 账户监控"""
    # 验证 KOL 权限
    await verify_kol_permission(db, int(current_user.id), "binance")  # type: ignore[arg-type]

    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.id == account_id,
            BinanceKolAccount.user_id == current_user.id  # type: ignore[arg-type]
        )
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    account.is_active = False  # type: ignore[arg-type]
    account.monitor_status = "stopped"  # type: ignore[arg-type]
    await db.commit()

    user_id = int(current_user.id)  # type: ignore[arg-type]
    logger.info(f"用户 {user_id} 停用币安 KOL 账户: {account_id}")

    # 通知 follower KOL 账户停用
    notify_kol_change(account.id, "binance", action="deactivate")

    return {
        "message": "账户已停用，监控已停止",
        "account_id": account_id,
        "monitor_status": str(account.monitor_status)  # type: ignore[arg-type]
    }


# ============ 绑定/解绑 API (系统内部使用) ============

class BindKolRequest(BaseModel):
    """绑定 KOL 请求"""
    kol_account_id: str = Field(..., description="绑定的 portfolio_id")


class BindKolResponse(BaseModel):
    """绑定 KOL 响应"""
    account_id: int
    kol_account_id: str
    kol_name: str = None
    message: str


@router.post("/accounts/{account_id}/bind-kol", response_model=BindKolResponse)
async def bind_kol_account(
    account_id: int,
    request: BindKolRequest,
    db: AsyncSession = Depends(get_async_db)
) -> BindKolResponse:
    """绑定小号到 KOL (系统内部接口)

    将公司内部小号账户绑定到 BinancePortfolioData (KOL展示数据)。
    绑定后，跟单该 KOL 的用户将看到 KOL 的名称而非小号名称。
    """
    # 查询小号账户
    result = await db.execute(
        select(BinanceKolAccount).where(BinanceKolAccount.id == account_id)
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="小号账户不存在"
        )

    # 检查是否已被其他小号绑定
    result = await db.execute(
        select(BinanceKolAccount).where(
            BinanceKolAccount.kol_account_id == request.kol_account_id,
            BinanceKolAccount.id != account_id
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"该 KOL (portfolio_id: {request.kol_account_id}) 已被其他小号绑定"
        )

    # 验证 KOL 是否存在
    result = await db.execute(
        select(BinancePortfolioData).where(
            BinancePortfolioData.portfolio_id == request.kol_account_id
        )
    )
    kol_data = result.scalar_one_or_none()

    kol_name = None
    if kol_data:
        kol_name = kol_data.nickname
    else:
        # KOL 不存在，警告但仍允许绑定
        logger.warning(f"KOL 不存在: portfolio_id={request.kol_account_id}")

    # 绑定
    account.kol_account_id = request.kol_account_id  # type: ignore[attr-defined]
    await db.commit()

    logger.info(f"小号 {account_id} 绑定到 KOL: {request.kol_account_id}, 名称: {kol_name}")

    return BindKolResponse(
        account_id=account_id,
        kol_account_id=request.kol_account_id,
        kol_name=kol_name,
        message="绑定成功"
    )


@router.post("/accounts/{account_id}/unbind-kol")
async def unbind_kol_account(
    account_id: int,
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """解绑小号和 KOL 的绑定关系"""
    # 查询小号账户
    result = await db.execute(
        select(BinanceKolAccount).where(BinanceKolAccount.id == account_id)
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="小号账户不存在"
        )

    if not account.kol_account_id:  # type: ignore[attr-defined]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该小号未绑定任何 KOL"
        )

    old_kol_id = account.kol_account_id  # type: ignore[attr-defined]
    account.kol_account_id = None  # type: ignore[attr-defined]
    await db.commit()

    logger.info(f"小号 {account_id} 解绑 KOL: {old_kol_id}")

    return {
        "message": "解绑成功",
        "account_id": account_id,
        "previous_kol_id": old_kol_id
    }


@router.get("/accounts/{account_id}/kol-info")
async def get_kol_info(
    account_id: int,
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """获取小号绑定的 KOL 信息"""
    # 查询小号账户
    result = await db.execute(
        select(BinanceKolAccount).filter(BinanceKolAccount.id == account_id)
    )
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="小号账户不存在"
        )

    kol_account_id = account.kol_account_id

    if not kol_account_id:
        return {
            "account_id": account_id,
            "kol_account_id": None,
            "kol_name": None,
            "is_bound": False
        }

    # 查询 KOL 信息
    kol_result = await db.execute(
        select(BinancePortfolioData).filter(BinancePortfolioData.portfolio_id == kol_account_id)
    )
    kol_data = kol_result.scalar_one_or_none()

    return {
        "account_id": account_id,
        "kol_account_id": kol_account_id,
        "kol_name": kol_data.nickname if kol_data else f"KOL {kol_account_id}",
        "is_bound": True,
        "kol_info": {
            "nickname": kol_data.nickname,
            "followers": kol_data.followers,
            "aum": kol_data.aum
        } if kol_data else None
    }
