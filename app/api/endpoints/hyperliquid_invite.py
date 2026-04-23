"""
Hyperliquid 邀请 API
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.hyperliquid_models import HLUser
from app.models.schemas import (
    InviteCodeResponse,
    InviteStatsResponse,
    InviteListResponse,
    CommissionHistoryResponse,
    InviteConfigUpdate,
    InviteConfigResponse,
    InviteWithdrawRequest,
    InviteWithdrawResponse,
    InviteListItem,
    CommissionHistoryItem
)
from app.services.hyperliquid.invite import get_invite_service
from app.api.endpoints.hyperliquid_auth import get_current_hl_user

router = APIRouter()


@router.get("/info", response_model=InviteCodeResponse)
def get_invite_info(
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """获取我的邀请码和邀请链接"""
    invite_service = get_invite_service(db)
    code, link = invite_service.get_invite_code(current_user.id, base_url="https://example.com")

    return InviteCodeResponse(
        user_id=current_user.id,
        invite_code=code,
        invite_link=link
    )


@router.get("/stats", response_model=InviteStatsResponse)
def get_invite_stats(
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """获取邀请统计数据"""
    invite_service = get_invite_service(db)
    stats = invite_service.get_invite_stats(current_user.id)

    return InviteStatsResponse(
        total_invited=stats["total_invited"],
        valid_invited=stats["valid_invited"],
        total_commission=stats["total_commission"],
        pending_commission=stats["pending_commission"]
    )


@router.get("/list", response_model=InviteListResponse)
def get_invited_list(
    skip: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """获取被邀请人列表"""
    invite_service = get_invite_service(db)
    items, total = invite_service.get_invited_list(current_user.id, skip, limit)

    return InviteListResponse(
        total=total,
        items=[InviteListItem(**item) for item in items]
    )


@router.get("/commissions", response_model=CommissionHistoryResponse)
def get_commission_history(
    skip: int = 0,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """获取提成记录"""
    invite_service = get_invite_service(db)
    items, total = invite_service.get_commission_history(current_user.id, skip, limit)

    return CommissionHistoryResponse(
        total=total,
        items=[CommissionHistoryItem(**item) for item in items]
    )


@router.post("/withdraw", response_model=InviteWithdrawResponse)
def withdraw_balance(
    request: InviteWithdrawRequest,
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """提现余额"""
    invite_service = get_invite_service(db)
    success, message, new_balance = invite_service.withdraw_balance(current_user.id, request.amount)

    if not success:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

    return InviteWithdrawResponse(
        success=success,
        message=message,
        new_balance=new_balance
    )


# ========== 管理员接口 ==========

@router.get("/config", response_model=InviteConfigResponse)
def get_config(
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """获取邀请配置（管理员）"""
    # TODO: 添加管理员权限检查
    invite_service = get_invite_service(db)
    config = invite_service.get_config()

    return InviteConfigResponse(
        commission_rate=config.commission_rate,
        is_enabled=config.is_enabled,
        min_withdraw_amount=config.min_withdraw_amount
    )


@router.put("/config", response_model=InviteConfigResponse)
def update_config(
    config_data: InviteConfigUpdate,
    db: Session = Depends(get_db),
    current_user: HLUser = Depends(get_current_hl_user)
):
    """更新邀请配置（管理员）"""
    # TODO: 添加管理员权限检查
    invite_service = get_invite_service(db)
    config = invite_service.update_config(
        commission_rate=config_data.commission_rate,
        is_enabled=config_data.is_enabled,
        min_withdraw_amount=config_data.min_withdraw_amount
    )

    return InviteConfigResponse(
        commission_rate=config.commission_rate,
        is_enabled=config.is_enabled,
        min_withdraw_amount=config.min_withdraw_amount
    )
