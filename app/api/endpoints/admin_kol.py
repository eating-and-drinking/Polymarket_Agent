"""
管理员 KOL 审核 API
包括待审核列表、审核通过/拒绝等功能
"""
from typing import List, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, ConfigDict, Field

from app.core.database import get_async_db
from app.models.models import User
from app.models.hyperliquid_models import KolApplication
from app.api.endpoints.auth import get_current_admin_user
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


# ============ Pydantic Models ============

class KolApplicationResponse(BaseModel):
    """KOL 申请响应"""
    id: int
    user_id: int
    username: str  # 申请人用户名
    email: str  # 申请人邮箱
    platform: str
    remark: Optional[str]
    status: str
    created_at: str


class KolApplicationDetail(KolApplicationResponse):
    """KOL 申请详情（包含审核信息）"""
    reviewed_by: Optional[int]
    reviewed_at: Optional[str]
    review_remark: Optional[str]


class KolReviewRequest(BaseModel):
    """审核请求"""
    approved: bool = Field(..., description="是否通过审核")
    remark: Optional[str] = Field(None, description="审核备注")


class KolReviewResponse(BaseModel):
    """审核响应"""
    id: int
    user_id: int
    platform: str
    status: str
    reviewed_by: int
    reviewed_at: str
    review_remark: Optional[str]


# ============ Helper Functions ============

async def get_applicant_info(db: AsyncSession, user_id: int) -> dict:
    """获取申请人信息"""
    result = await db.execute(select(User.username, User.email).where(User.id == user_id))
    row = result.first()
    if row:
        return {
            "username": row[0],
            "email": row[1]
        }
    return {"username": "Unknown", "email": "Unknown"}


# ============ API Endpoints ============

@router.get("/applications", response_model=List[KolApplicationResponse])
async def get_pending_applications(
    status_filter: Optional[str] = None,
    platform_filter: Optional[str] = None,
    page: int = 1,
    limit: int = 20,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取 KOL 申请列表

    支持按状态和平台筛选
    """
    query = select(KolApplication)

    # 状态筛选：空值表示全部
    if status_filter:
        query = query.where(KolApplication.status == status_filter)

    # 平台筛选
    if platform_filter:
        query = query.where(KolApplication.platform == platform_filter)

    # 分页
    offset = (page - 1) * limit
    query = query.order_by(KolApplication.created_at.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    applications = result.scalars().all()

    result_list = []
    for app in applications:
        applicant_info = await get_applicant_info(db, app.user_id)
        created_at_val = app.created_at
        result_list.append(KolApplicationResponse(
            id=app.id,
            user_id=app.user_id,
            username=applicant_info["username"],
            email=applicant_info["email"],
            platform=app.platform,
            remark=app.remark,
            status=app.status,
            created_at=created_at_val.isoformat() if created_at_val else ""
        ))

    return result_list


@router.get("/applications/{application_id}", response_model=KolApplicationDetail)
async def get_application_detail(
    application_id: int,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取 KOL 申请详情"""
    result = await db.execute(
        select(KolApplication).where(KolApplication.id == application_id)
    )
    app = result.scalar_one_or_none()

    if not app:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="申请不存在"
        )

    applicant_info = await get_applicant_info(db, app.user_id)

    reviewed_at_val = app.reviewed_at

    return KolApplicationDetail(
        id=app.id,
        user_id=app.user_id,
        username=applicant_info["username"],
        email=applicant_info["email"],
        platform=app.platform,
        remark=app.remark,
        status=app.status,
        reviewed_by=app.reviewed_by,
        reviewed_at=reviewed_at_val.isoformat() if reviewed_at_val else None,
        review_remark=app.review_remark,
        created_at=app.created_at.isoformat() if app.created_at else ""
    )


@router.post("/applications/{application_id}/review", response_model=KolReviewResponse)
async def review_application(
    application_id: int,
    request: KolReviewRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    """审核 KOL 申请

    通过或拒绝用户的 KOL 申请。
    """
    result = await db.execute(
        select(KolApplication).where(KolApplication.id == application_id)
    )
    app = result.scalar_one_or_none()

    if not app:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="申请不存在"
        )

    if app.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"申请状态已经是 {app.status}，无法重复审核"
        )

    # 更新申请状态
    app.status = "approved" if request.approved else "rejected"
    app.reviewed_by = current_admin.id
    app.reviewed_at = datetime.now(timezone.utc)
    app.review_remark = request.remark

    await db.commit()
    await db.refresh(app)

    logger.info(
        f"管理员 {current_admin.id} 审核 KOL 申请: "
        f"application_id={application_id}, approved={request.approved}"
    )

    return KolReviewResponse(
        id=app.id,
        user_id=app.user_id,
        platform=app.platform,
        status=app.status,
        reviewed_by=app.reviewed_by,
        reviewed_at=app.reviewed_at.isoformat() if app.reviewed_at else "",
        review_remark=app.review_remark
    )


@router.get("/kol-users")
async def get_verified_kol_users(
    platform: Optional[str] = None,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取已通过审核的 KOL 用户列表"""
    query = select(KolApplication).where(KolApplication.status == "approved")

    if platform:
        query = query.where(KolApplication.platform == platform)

    query = query.order_by(KolApplication.reviewed_at.desc())
    result = await db.execute(query)
    applications = result.scalars().all()

    result_list = []
    for app in applications:
        applicant_info = await get_applicant_info(db, app.user_id)
        reviewed_at_val = app.reviewed_at
        result_list.append({
            "application_id": app.id,
            "user_id": app.user_id,
            "username": applicant_info["username"],
            "email": applicant_info["email"],
            "platform": app.platform,
            "reviewed_at": reviewed_at_val.isoformat() if reviewed_at_val else None,
            "reviewed_by": app.reviewed_by
        })

    return {
        "count": len(result_list),
        "kol_users": result_list
    }


@router.get("/statistics")
async def get_kol_statistics(
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_async_db)
):
    """获取 KOL 申请统计"""
    # 各状态统计
    pending_result = await db.execute(
        select(func.count()).select_from(KolApplication).where(KolApplication.status == "pending")
    )
    pending_count = pending_result.scalar() or 0

    approved_result = await db.execute(
        select(func.count()).select_from(KolApplication).where(KolApplication.status == "approved")
    )
    approved_count = approved_result.scalar() or 0

    rejected_result = await db.execute(
        select(func.count()).select_from(KolApplication).where(KolApplication.status == "rejected")
    )
    rejected_count = rejected_result.scalar() or 0

    # 各平台统计（已通过）
    platform_stats = {}
    approved_result_all = await db.execute(
        select(KolApplication.platform, func.count(KolApplication.id))
        .where(KolApplication.status == "approved")
        .group_by(KolApplication.platform)
    )
    for row in approved_result_all.all():
        platform_stats[row[0]] = row[1]

    return {
        "total": pending_count + approved_count + rejected_count,
        "pending": pending_count,
        "approved": approved_count,
        "rejected": rejected_count,
        "by_platform": platform_stats
    }
