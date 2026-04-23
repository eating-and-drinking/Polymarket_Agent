"""
统一的小号账户管理 API

所有平台的小号账户都通过此 API 管理
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.models import User
from app.api.endpoints.auth import get_current_active_user
from app.models.kol_models import KolAccount
from app.services.kol.monitor_manager import get_kol_monitor_manager
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


# ============ Pydantic Models ============

class KolAccountCreate(BaseModel):
    """创建小号账户请求"""
    name: str = Field(..., min_length=1, max_length=100, description="账户名称")
    platform: str = Field(..., description="平台: binance, gate, okx, bybit...")
    api_key: str = Field(..., min_length=10, description="API Key")
    api_secret: str = Field(..., min_length=10, description="API Secret")
    is_testnet: bool = Field(False, description="是否使用测试网")


class KolAccountUpdate(BaseModel):
    """更新小号账户请求"""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    api_secret: Optional[str] = Field(None, min_length=10)
    is_testnet: Optional[bool] = None
    is_active: Optional[bool] = None


class KolAccountResponse(BaseModel):
    """小号账户响应"""
    id: int
    platform: str
    name: str
    api_key_display: str
    is_testnet: bool
    is_active: bool
    monitor_status: str
    bind_portfolio_id: Optional[str]
    created_at: str


# ============ Helper Functions ============

def format_api_key_display(api_key: str) -> str:
    """格式化 API Key 显示"""
    if not api_key or len(api_key) < 8:
        return "****"
    return f"{api_key[:4]}...{api_key[-4:]}"


def datetime_to_str(dt: Optional[datetime]) -> str:
    """将 datetime 转换为 ISO 格式字符串"""
    return dt.isoformat() if dt else ""


# ============ API Endpoints ============

@router.get("/accounts", response_model=List[KolAccountResponse])
async def get_kol_accounts(
    platform: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> List[KolAccountResponse]:
    """获取当前用户的小号账户列表"""
    query = db.query(KolAccount).filter(KolAccount.user_id == current_user.id)
    
    if platform:
        query = query.filter(KolAccount.platform == platform)
    
    accounts = query.order_by(KolAccount.created_at.desc()).all()

    return [
        KolAccountResponse(
            id=acc.id,
            platform=acc.platform,
            name=acc.name,
            api_key_display=format_api_key_display(acc.api_key),
            is_testnet=acc.is_testnet,
            is_active=acc.is_active,
            monitor_status=acc.monitor_status,
            bind_portfolio_id=acc.bind_portfolio_id,
            created_at=datetime_to_str(acc.created_at)
        )
        for acc in accounts
    ]


@router.post("/accounts", response_model=KolAccountResponse)
async def create_kol_account(
    request: KolAccountCreate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> KolAccountResponse:
    """创建小号账户"""
    # 检查名称是否重复
    existing = db.query(KolAccount).filter(
        KolAccount.user_id == current_user.id,
        KolAccount.platform == request.platform,
        KolAccount.name == request.name
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"该平台下已存在同名账户: {request.name}"
        )

    # 创建账户
    account = KolAccount(
        user_id=current_user.id,
        platform=request.platform,
        name=request.name,
        api_key=encryption_service.encrypt(request.api_key),
        api_secret=encryption_service.encrypt(request.api_secret),
        is_testnet=request.is_testnet,
        is_active=False,
        monitor_status="stopped"
    )
    db.add(account)
    db.commit()
    db.refresh(account)

    logger.info(f"用户 {current_user.id} 创建小号账户: {request.platform}:{account.id}")

    return KolAccountResponse(
        id=account.id,
        platform=account.platform,
        name=account.name,
        api_key_display=format_api_key_display(request.api_key),
        is_testnet=account.is_testnet,
        is_active=account.is_active,
        monitor_status=account.monitor_status,
        bind_portfolio_id=account.bind_portfolio_id,
        created_at=datetime_to_str(account.created_at)
    )


@router.post("/accounts/{account_id}/activate")
async def activate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    """激活小号监控"""
    account = db.query(KolAccount).filter(
        KolAccount.id == account_id,
        KolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(status_code=404, detail="账户不存在")

    if account.is_active:
        raise HTTPException(status_code=400, detail="账户已是激活状态")

    account.is_active = True
    account.monitor_status = "pending"
    db.commit()

    # 异步启动监控
    manager = get_kol_monitor_manager()
    asyncio.create_task(
        manager.add_kol(
            account.id,
            account.platform,
            account.api_key,
            account.api_secret,
            account.is_testnet,
            account.platform_config or {}
        )
    )

    return {"message": "账户已激活，系统正在开始监控", "monitor_status": "pending"}


@router.post("/accounts/{account_id}/deactivate")
async def deactivate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    """停用小号监控"""
    account = db.query(KolAccount).filter(
        KolAccount.id == account_id,
        KolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(status_code=404, detail="账户不存在")

    if not account.is_active:
        raise HTTPException(status_code=400, detail="账户未激活")

    account.is_active = False
    account.monitor_status = "stopped"
    db.commit()

    # 异步停止监控
    manager = get_kol_monitor_manager()
    asyncio.create_task(manager.remove_kol(account.id, account.platform))

    return {"message": "账户已停用", "monitor_status": "stopped"}
