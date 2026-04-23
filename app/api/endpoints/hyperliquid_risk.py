from typing import Optional, List
from fastapi import APIRouter, Depends, Query, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.hyperliquid_models import HLUser
from app.models.risk_config import AccountRiskConfig, RiskTriggerHistory
from app.api.endpoints.hyperliquid_auth import get_current_hl_user

router = APIRouter(prefix="/copy/risk", tags=["风控配置"])

# ============ Request/Response Models ============


class RiskConfigRequest(BaseModel):
    """风控配置请求"""
    initial_balance: Optional[float] = Field(None, description="初始权益")
    total_take_profit: Optional[float] = Field(None, ge=0, le=1000, description="总止盈百分比")
    total_stop_loss: Optional[float] = Field(None, ge=0, le=100, description="总止损百分比")
    stop_follow_on_sl: bool = Field(True, description="触发总止损时取消所有跟单")
    allowed_tokens: Optional[List[str]] = Field(None, description="全局代币白名单")
    blocked_tokens: Optional[List[str]] = Field(None, description="全局代币黑名单")


class RiskConfigResponse(BaseModel):
    """风控配置响应"""
    user_id: int
    initial_balance: Optional[float]
    total_take_profit: Optional[float]
    total_stop_loss: Optional[float]
    stop_follow_on_sl: bool
    is_risk_paused: bool
    last_triggered_at: Optional[str]
    created_at: str
    updated_at: str
    allowed_tokens: List[str] = []
    blocked_tokens: List[str] = []


class RiskHistoryItem(BaseModel):
    """风控触发历史项"""
    id: int
    trigger_type: str
    pnl_percent: float
    balance_before: float
    balance_after: float
    triggered_at: str
    positions_closed: List[dict]


# ============ API Endpoints ============

@router.get("/config", response_model=RiskConfigResponse)
async def get_risk_config(
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db)
):
    """获取当前用户的风控配置"""
    config = db.query(AccountRiskConfig).filter(
        AccountRiskConfig.user_id == current_user.id
    ).first()

    if not config:
        return RiskConfigResponse(
            user_id=current_user.id,
            initial_balance=None,
            total_take_profit=None,
            total_stop_loss=None,
            stop_follow_on_sl=True,
            is_risk_paused=False,
            last_triggered_at=None,
            created_at="",
            updated_at="",
            allowed_tokens=[],
            blocked_tokens=[]
        )

    return RiskConfigResponse(
        user_id=config.user_id,
        initial_balance=config.initial_balance,
        total_take_profit=config.total_take_profit,
        total_stop_loss=config.total_stop_loss,
        stop_follow_on_sl=config.stop_follow_on_sl,
        is_risk_paused=config.is_risk_paused,
        last_triggered_at=config.last_triggered_at.isoformat() if config.last_triggered_at else None,
        created_at=config.created_at.isoformat() if config.created_at else "",
        updated_at=config.updated_at.isoformat() if config.updated_at else "",
        allowed_tokens=config.allowed_tokens or [],
        blocked_tokens=config.blocked_tokens or []
    )


@router.put("/config")
async def update_risk_config(
    request: RiskConfigRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db)
):
    """更新风控配置"""
    # 校验白名单和黑名单互斥 - 如果同时传入且非空，则报错
    if request.allowed_tokens and request.blocked_tokens:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="白名单和黑名单不能同时设置，只能选择其一"
        )

    config = db.query(AccountRiskConfig).filter(
        AccountRiskConfig.user_id == current_user.id
    ).first()

    if not config:
        config = AccountRiskConfig(
            user_id=current_user.id,
            initial_balance=request.initial_balance,
            total_take_profit=request.total_take_profit,
            total_stop_loss=request.total_stop_loss,
            stop_follow_on_sl=request.stop_follow_on_sl,
            allowed_tokens=request.allowed_tokens or [],
            blocked_tokens=request.blocked_tokens or []
        )
        db.add(config)
    else:
        if request.initial_balance is not None:
            config.initial_balance = request.initial_balance
        if request.total_take_profit is not None:
            config.total_take_profit = request.total_take_profit
        if request.total_stop_loss is not None:
            config.total_stop_loss = request.total_stop_loss
        config.stop_follow_on_sl = request.stop_follow_on_sl
        # 设置白名单时清空黑名单，设置黑名单时清空白名单（互斥）
        if request.allowed_tokens is not None:
            config.allowed_tokens = request.allowed_tokens
            if request.allowed_tokens:  # 如果设置了白名单，清空黑名单
                config.blocked_tokens = []
        if request.blocked_tokens is not None:
            config.blocked_tokens = request.blocked_tokens
            if request.blocked_tokens:  # 如果设置了黑名单，清空白名单
                config.allowed_tokens = []

    db.commit()
    db.refresh(config)

    return {"success": True, "message": "风控配置更新成功"}


@router.get("/history")
async def get_risk_history(
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    current_user: HLUser = Depends(get_current_hl_user),
    db: Session = Depends(get_db)
):
    """获取风控触发历史"""
    query = db.query(RiskTriggerHistory).filter(
        RiskTriggerHistory.user_id == current_user.id
    )

    total = query.count()
    records = query.order_by(
        RiskTriggerHistory.triggered_at.desc()
    ).offset((page - 1) * pageSize).limit(pageSize).all()

    data = [
        RiskHistoryItem(
            id=r.id,
            trigger_type=r.trigger_type,
            pnl_percent=r.pnl_percent,
            balance_before=r.balance_before,
            balance_after=r.balance_after,
            triggered_at=r.triggered_at.isoformat() if r.triggered_at else "",
            positions_closed=r.positions_closed or []
        )
        for r in records
    ]

    return {"success": True, "data": data, "total": total, "page": page, "pageSize": pageSize}
