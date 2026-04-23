"""
Gate KOL 账户管理 API
包括 KOL 账户的添加、查询、删除等功能
只有通过审核的 Gate KOL 才能使用这些接口
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.hyperliquid_models import GateKolAccount, GatePortfolioData
from app.models.models import User
from app.api.endpoints.auth import get_current_active_user
from app.api.endpoints.kol import is_verified_kol
from app.services.gate.monitor_service import get_gate_monitor
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


# ============ Pydantic Models ============

class GateKolAccountCreate(BaseModel):
    """创建 Gate KOL 账户请求"""
    name: str = Field(..., min_length=1, max_length=100, description="账户名称")
    api_key: str = Field(..., min_length=10, description="Gate API Key")
    api_secret: str = Field(..., min_length=10, description="Gate API Secret（用于签名认证）")
    is_testnet: bool = Field(False, description="是否使用测试网")


class GateKolAccountResponse(BaseModel):
    """Gate KOL 账户响应"""
    id: int
    user_id: int
    name: str
    api_key_display: str  # 只显示部分字符
    api_secret_display: str  # 只显示部分字符
    is_testnet: bool
    is_active: bool
    monitor_status: str
    created_at: str


class GateKolAccountUpdate(BaseModel):
    """更新 Gate KOL 账户请求"""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    api_secret: Optional[str] = Field(None, min_length=10, description="Gate API Secret")
    is_testnet: Optional[bool] = None
    is_active: Optional[bool] = None


# ============ Helper Functions ============

def format_api_key_display(api_key: str) -> str:
    """格式化 API Key 显示（只显示前后各 4 位）"""
    if not api_key or len(api_key) < 8:
        return "****"
    return f"{api_key[:4]}...{api_key[-4:]}"


def verify_kol_permission(db: Session, user_id: int, platform: str = "gate") -> None:
    """验证用户是否有 KOL 权限"""
    if not is_verified_kol(db, user_id, platform):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"您还不是认证的 {platform} KOL，请先申请并等待审核"
        )


def datetime_to_str(dt: Optional[datetime]) -> str:
    """将 datetime 转换为 ISO 格式字符串"""
    return dt.isoformat() if dt else ""


# ============ API Endpoints ============

@router.get("/accounts", response_model=List[GateKolAccountResponse])
async def get_gate_kol_accounts(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> List[GateKolAccountResponse]:
    """获取当前用户的 Gate KOL 账户列表

    只有通过审核的 Gate KOL 才能访问此接口。
    """
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    accounts = db.query(GateKolAccount).filter(
        GateKolAccount.user_id == current_user.id
    ).order_by(GateKolAccount.created_at.desc()).all()

    return [
        GateKolAccountResponse(
            id=int(acc.id),
            user_id=int(acc.user_id),
            name=str(acc.name),
            api_key_display=format_api_key_display(str(acc.api_key)),
            api_secret_display=format_api_key_display(str(acc.api_secret)),
            is_testnet=bool(acc.is_testnet),
            is_active=bool(acc.is_active),
            monitor_status=str(acc.monitor_status),
            created_at=datetime_to_str(acc.created_at)
        )
        for acc in accounts
    ]


@router.get("/accounts/{account_id}", response_model=GateKolAccountResponse)
async def get_gate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> GateKolAccountResponse:
    """获取单个 Gate KOL 账户详情"""
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id,
        GateKolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    return GateKolAccountResponse(
        id=int(account.id),
        user_id=int(account.user_id),
        name=str(account.name),
        api_key_display=format_api_key_display(str(account.api_key)),
        api_secret_display=format_api_key_display(str(account.api_secret)),
        is_testnet=bool(account.is_testnet),
        is_active=bool(account.is_active),
        monitor_status=str(account.monitor_status),
        created_at=datetime_to_str(account.created_at)
    )


@router.post("/accounts", response_model=GateKolAccountResponse)
async def create_gate_kol_account(
    request: GateKolAccountCreate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> GateKolAccountResponse:
    """添加新的 Gate KOL 账户

    只有通过审核的 Gate KOL 才能添加账户。
    API Key 和 Secret 会加密存储。
    """
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    # 检查账户名称是否重复
    existing = db.query(GateKolAccount).filter(
        GateKolAccount.user_id == current_user.id,
        GateKolAccount.name == request.name
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="账户名称已存在，请使用其他名称"
        )

    # 加密 API Key 和 Secret
    encrypted_api_key = encryption_service.encrypt(request.api_key)
    encrypted_api_secret = encryption_service.encrypt(request.api_secret)

    # 创建账户
    account = GateKolAccount(
        user_id=int(current_user.id),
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

    logger.info(f"用户 {int(current_user.id)} 添加 Gate KOL 账户: {int(account.id)}, name={request.name}")

    return GateKolAccountResponse(
        id=int(account.id),
        user_id=int(account.user_id),
        name=str(account.name),
        api_key_display=format_api_key_display(request.api_key),
        api_secret_display=format_api_key_display(request.api_secret),
        is_testnet=bool(account.is_testnet),
        is_active=bool(account.is_active),
        monitor_status=str(account.monitor_status),
        created_at=datetime_to_str(account.created_at)
    )


@router.put("/accounts/{account_id}", response_model=GateKolAccountResponse)
async def update_gate_kol_account(
    account_id: int,
    request: GateKolAccountUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> GateKolAccountResponse:
    """更新 Gate KOL 账户信息"""
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id,
        GateKolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    # 更新字段
    if request.name is not None:
        account.name = request.name
    if request.api_secret is not None:
        account.api_secret = encryption_service.encrypt(request.api_secret)
    if request.is_testnet is not None:
        account.is_testnet = request.is_testnet
    if request.is_active is not None:
        account.is_active = request.is_active

    db.commit()
    db.refresh(account)

    user_id = int(current_user.id)
    logger.info(f"用户 {user_id} 更新 Gate KOL 账户: {account_id}")

    return GateKolAccountResponse(
        id=int(account.id),
        user_id=int(account.user_id),
        name=str(account.name),
        api_key_display=format_api_key_display(str(account.api_key)),
        api_secret_display=format_api_key_display(str(account.api_secret)),
        is_testnet=bool(account.is_testnet),
        is_active=bool(account.is_active),
        monitor_status=str(account.monitor_status),
        created_at=datetime_to_str(account.created_at)
    )


@router.delete("/accounts/{account_id}")
async def delete_gate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> dict:
    """删除 Gate KOL 账户

    删除前会先停止监控（如果正在运行）。
    """
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id,
        GateKolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    # 如果正在运行，先停止监控
    if account.monitor_status == "running":
        try:
            monitor = get_gate_monitor()
            await monitor.remove_kol_account(account_id)
        except Exception as e:
            logger.warning(f"停止监控失败: {e}")

    # 删除账户
    db.delete(account)
    db.commit()

    user_id = int(current_user.id)
    logger.info(f"用户 {user_id} 删除 Gate KOL 账户: {account_id}")

    return {"message": "账户已删除"}


@router.post("/accounts/{account_id}/activate")
async def activate_gate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> dict:
    """激活 Gate KOL 账户监控

    激活后会开始监听该账户的交易数据。
    """
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id,
        GateKolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    if not account.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="账户未启用"
        )

    try:
        # 启动监控
        monitor = get_gate_monitor()
        await monitor.add_kol_account(account_id)

        account.monitor_status = "running"
        account.error_message = None
        db.commit()

        logger.info(f"用户 {int(current_user.id)} 启动 Gate KOL {account_id} 监控")

        return {"message": "监控已启动", "monitor_status": "running"}

    except Exception as e:
        account.monitor_status = "error"
        account.error_message = str(e)
        db.commit()

        logger.exception(f"启动监控失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"启动监控失败: {str(e)}"
        )


@router.post("/accounts/{account_id}/deactivate")
async def deactivate_gate_kol_account(
    account_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
) -> dict:
    """停用 Gate KOL 账户监控"""
    # 验证 KOL 权限
    verify_kol_permission(db, int(current_user.id), "gate")

    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id,
        GateKolAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账户不存在"
        )

    try:
        # 停止监控
        monitor = get_gate_monitor()
        await monitor.remove_kol_account(account_id)

        account.monitor_status = "stopped"
        db.commit()

        logger.info(f"用户 {int(current_user.id)} 停止 Gate KOL {account_id} 监控")

        return {"message": "监控已停止", "monitor_status": "stopped"}

    except Exception as e:
        logger.exception(f"停止监控失败: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"停止监控失败: {str(e)}"
        )


# ============ 绑定/解绑 API (系统内部使用) ============

class BindKolRequest(BaseModel):
    """绑定 KOL 请求"""
    kol_account_id: str = Field(..., description="绑定的 leader_id")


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
    db: Session = Depends(get_db)
) -> BindKolResponse:
    """绑定小号到 KOL (系统内部接口)

    将公司内部小号账户绑定到 GatePortfolioData (KOL展示数据)。
    绑定后，跟单该 KOL 的用户将看到 KOL 的名称而非小号名称。
    """

    # 查询小号账户
    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="小号账户不存在"
        )

    # 检查是否已被其他小号绑定
    existing = db.query(GateKolAccount).filter(
        GateKolAccount.kol_account_id == request.kol_account_id,
        GateKolAccount.id != account_id
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"该 KOL (leader_id: {request.kol_account_id}) 已被其他小号绑定"
        )

    # 验证 KOL 是否存在
    kol_data = db.query(GatePortfolioData).filter(
        GatePortfolioData.portfolio_id == request.kol_account_id
    ).first()
    
    kol_name = None
    if kol_data:
        kol_name = kol_data.nickname
    else:
        # KOL 不存在，警告但仍允许绑定
        logger.warning(f"KOL 不存在: leader_id={request.kol_account_id}")

    # 绑定
    account.kol_account_id = request.kol_account_id  # type: ignore[attr-defined]
    db.commit()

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
    db: Session = Depends(get_db)
) -> dict:
    """解绑小号和 KOL 的绑定关系"""
    # 查询小号账户
    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id
    ).first()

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
    db.commit()

    logger.info(f"小号 {account_id} 解绑 KOL: {old_kol_id}")

    return {
        "message": "解绑成功",
        "account_id": account_id,
        "previous_kol_id": old_kol_id
    }


@router.get("/accounts/{account_id}/kol-info")
async def get_kol_info(
    account_id: int,
    db: Session = Depends(get_db)
) -> dict:
    """获取小号绑定的 KOL 信息"""

    # 查询小号账户
    account = db.query(GateKolAccount).filter(
        GateKolAccount.id == account_id
    ).first()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="小号账户不存在"
        )

    kol_account_id = account.kol_account_id  # type: ignore[attr-defined]
    
    if not kol_account_id:
        return {
            "account_id": account_id,
            "kol_account_id": None,
            "kol_name": None,
            "is_bound": False
        }

    # 查询 KOL 信息
    kol_data = db.query(GatePortfolioData).filter(
        GatePortfolioData.portfolio_id == kol_account_id
    ).first()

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
