"""
Hyperliquid会员相关API接口
"""

import asyncio
import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.database import get_async_db
from ...core.redis_client import redis_client
from ...models.hyperliquid_models import HLUser
from ...models.hyperliquid_premium import HLMembershipFeature, HLPremiumConfig, HLPremiumOrder, HLPremiumPlan
from ...models.models import User
from ...services.hyperliquid.premium.membership_service import get_membership_service
from ...services.hyperliquid.premium.premium_amount_manager import amount_manager
from ...utils.logger import setup_logger
from .hyperliquid_auth import get_current_hl_user

logger = setup_logger(__name__)

router = APIRouter()


# ==================== 会员系统新增 Model ====================


class MembershipLevelResponse(BaseModel):
    """会员等级响应"""

    level_key: str
    name: str
    description: str
    price_usdt: float
    duration_days: int
    max_position_size: float | None
    is_default: bool


class MembershipFeatureResponse(BaseModel):
    """会员功能权限响应"""

    feature_key: str
    feature_name: str
    has_access: bool
    time_limit_days: int | None
    remaining_days: int


class UserMembershipResponse(BaseModel):
    """用户会员状态响应"""

    user_id: int
    level: str
    is_premium: bool
    expires_at: str | None
    started_at: str | None
    max_position: float
    features: list[MembershipFeatureResponse]


# ==================== 原有 Model ====================


class PremiumSubscriptionRequest(BaseModel):
    """会员订阅请求"""

    plan_type: str  # monthly/quarterly/yearly


class PremiumSubscriptionResponse(BaseModel):
    """会员订阅响应"""

    order_id: str
    payment_address: str
    payment_amount: str
    expires_at: str  # 改为字符串格式，确保时区一致性
    plan_name: str
    original_price: float
    duration_days: int
    payment_platform: str


class PaymentStatusResponse(BaseModel):
    """支付状态响应"""

    status: str  # pending, completed, expired
    order_id: str
    is_premium: bool


class PremiumPlanResponse(BaseModel):
    """套餐响应"""

    id: int
    plan_type: str
    name: str
    description: str
    price_usdt: float
    duration_days: int
    payment_duration_minutes: int
    is_active: bool
    sort_order: int
    level_key: str | None = None  # 等级标识: standard/advanced/custom
    max_position_size: float | None = None  # 开仓上限
    is_default: bool | None = None  # 是否默认
    benefits: list[str] | None = None  # 权益功能列表


class PremiumConfigResponse(BaseModel):
    """收款配置响应"""

    id: int
    name: str
    payment_address: str
    payment_platform: str
    weight: int
    is_active: bool


class PremiumConfigRequest(BaseModel):
    """收款配置请求"""

    name: str
    payment_address: str
    payment_platform: str
    weight: int = 1
    is_active: bool = True


class PremiumConfigUpdateRequest(BaseModel):
    """收款配置更新请求"""

    name: Optional[str] = None
    payment_address: Optional[str] = None
    payment_platform: Optional[str] = None
    weight: Optional[int] = None
    is_active: Optional[bool] = None


class PremiumPlanRequest(BaseModel):
    """会员套餐请求"""

    plan_type: str  # monthly/quarterly/yearly
    name: str
    description: str
    price_usdt: float
    duration_days: int
    payment_duration_minutes: int = 30
    is_active: bool = True
    sort_order: int = 0


class PremiumPlanUpdateRequest(BaseModel):
    """会员套餐更新请求"""

    plan_type: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    price_usdt: Optional[float] = None
    duration_days: Optional[int] = None
    payment_duration_minutes: Optional[int] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


class AdminOrderResponse(BaseModel):
    """管理员查看订单响应"""

    id: int
    user_id: int
    user_email: str
    plan_name: str
    order_id: str
    payment_address: str
    payment_amount: str
    original_price: float
    plan_type: str
    duration_days: int
    status: str
    tx_hash: Optional[str]
    created_at: datetime
    paid_at: Optional[datetime]
    expires_at: datetime


async def verify_admin_permission(current_user: HLUser, db: AsyncSession):
    """验证管理员权限"""
    result = await db.execute(select(User).filter(User.email == current_user.email))
    admin_user = result.scalars().first()
    if not admin_user or not admin_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="权限不足，需要管理员权限")
    return admin_user


@router.post("/subscribe", response_model=PremiumSubscriptionResponse)
async def subscribe_premium(
    request: PremiumSubscriptionRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """创建会员订阅订单"""

    idempotency_key = f"premium_subscribe:{current_user.id}:{request.plan_type}"
    lock_acquired = await redis_client.set(
        idempotency_key,
        "processing",
        nx=True,  # 仅当key不存在时设置
        ex=10,  # 10秒过期
    )

    if not lock_acquired:
        await asyncio.sleep(0.5)
        result = await db.execute(
            select(HLPremiumOrder)
            .filter(
                HLPremiumOrder.user_id == current_user.id,
                HLPremiumOrder.status == "pending",
                HLPremiumOrder.expires_at > datetime.utcnow(),
            )
            .order_by(HLPremiumOrder.created_at.desc())
        )
        existing_order = result.scalars().first()

        if existing_order:
            result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.id == existing_order.plan_id))
            plan = result.scalars().first()
            result = await db.execute(
                select(HLPremiumConfig)
                .filter(
                    HLPremiumConfig.payment_address == existing_order.payment_address, HLPremiumConfig.is_active == True
                )
            )
            payment_config = result.scalars().first()
            payment_platform = payment_config.payment_platform if payment_config else "BSC"

            if existing_order.payment_amount.startswith("0."):
                final_payment_amount = f"{existing_order.original_price:.0f}{existing_order.payment_amount[1:]}"
            else:
                final_payment_amount = existing_order.payment_amount

            return PremiumSubscriptionResponse(
                order_id=existing_order.order_id,
                payment_address=existing_order.payment_address,
                payment_amount=final_payment_amount,
                expires_at=existing_order.expires_at.isoformat() + "Z" if existing_order.expires_at else None,
                plan_name=plan.name if plan else "未知套餐",
                original_price=existing_order.original_price,
                duration_days=existing_order.duration_days,
                payment_platform=payment_platform,
            )

        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="请求处理中，请稍后重试")

    try:
        current_time = datetime.utcnow()
        if current_user.is_premium and current_user.premium_expires_at:
            # 统一时区后直接比较，无需 strip tzinfo
            user_expires_at = (
                current_user.premium_expires_at
                if current_user.premium_expires_at.tzinfo
                else current_user.premium_expires_at.replace(tzinfo=timezone.utc)
            )
            if user_expires_at > current_time:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="用户已经是会员")

        result = await db.execute(
            select(HLPremiumOrder)
            .filter(
                HLPremiumOrder.user_id == current_user.id,
                HLPremiumOrder.status == "pending",
                HLPremiumOrder.expires_at > current_time,
            )
            .order_by(HLPremiumOrder.created_at.desc())
        )
        existing_order = result.scalars().first()

        if existing_order:
            result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.id == existing_order.plan_id))
            plan = result.scalars().first()
            result = await db.execute(
                select(HLPremiumConfig)
                .filter(
                    HLPremiumConfig.payment_address == existing_order.payment_address, HLPremiumConfig.is_active == True
                )
            )
            payment_config = result.scalars().first()
            payment_platform = payment_config.payment_platform if payment_config else "BSC"

            if existing_order.payment_amount.startswith("0."):
                final_payment_amount = f"{existing_order.original_price:.0f}{existing_order.payment_amount[1:]}"
            else:
                final_payment_amount = existing_order.payment_amount

            return PremiumSubscriptionResponse(
                order_id=existing_order.order_id,
                payment_address=existing_order.payment_address,
                payment_amount=final_payment_amount,
                expires_at=existing_order.expires_at.isoformat() + "Z" if existing_order.expires_at else None,
                plan_name=plan.name if plan else "未知套餐",
                original_price=existing_order.original_price,
                duration_days=existing_order.duration_days,
                payment_platform=payment_platform,
            )

        result = await db.execute(
            select(HLPremiumPlan)
            .filter(HLPremiumPlan.plan_type == request.plan_type, HLPremiumPlan.is_active == True)
        )
        plan = result.scalars().first()

        if not plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"套餐类型 {request.plan_type} 不存在或已下架"
            )

        # 根据套餐等级从配置获取价格
        if plan.level_key == "standard":
            payment_amount = str(settings.PREMIUM_STANDARD_PRICE)
        elif plan.level_key == "advanced":
            payment_amount = str(settings.PREMIUM_ADVANCED_PRICE)
        else:
            # 默认使用套餐原价
            payment_amount = str(int(plan.price_usdt))

        # 随机获取一个未锁定的地址
        import random

        result = await db.execute(select(HLPremiumConfig).filter(HLPremiumConfig.is_active == True))
        active_addresses = result.scalars().all()

        if not active_addresses:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="未配置收款地址")

        # 获取已被锁定的地址列表
        result = await db.execute(
            select(HLPremiumOrder.payment_address)
            .filter(
                HLPremiumOrder.address_locked == True,
                HLPremiumOrder.status == "pending",
                HLPremiumOrder.expires_at > datetime.utcnow(),
            )
            .distinct()
        )
        locked_addresses = result.scalars().all()
        locked_address_set = {addr for addr in locked_addresses}

        # 过滤出未锁定的地址
        available_addresses = [addr for addr in active_addresses if addr.payment_address not in locked_address_set]

        if not available_addresses:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="暂时无可用支付地址，请稍后重试")

        # 随机选择一个可用地址
        payment_config = random.choice(available_addresses)
        payment_address = payment_config.payment_address
        payment_platform = payment_config.payment_platform

        logger.info(f"成功分配支付金额: {payment_amount} USDT，收款地址: {payment_address}")

        order_id = secrets.token_hex(16)

        # 提前提取所有需要的值，避免 commit 后访问触发懒加载
        order_expires_at = amount_manager.generate_payment_expires_at()
        plan_name = plan.name
        plan_price = plan.price_usdt
        plan_duration = plan.duration_days

        premium_order = HLPremiumOrder(
            user_id=current_user.id,
            plan_id=plan.id,
            order_id=order_id,
            payment_address=payment_address,
            payment_amount=payment_amount,
            original_price=plan.price_usdt,
            plan_type=plan.plan_type,
            duration_days=plan.duration_days,
            status="pending",
            address_locked=True,  # 创建订单时锁定地址
            expires_at=order_expires_at,
        )

        db.add(premium_order)
        await db.commit()
        # 不调用 refresh，避免 greenlet_spawn 错误；所有需要的值已提前提取

        try:
            from app.services.hyperliquid.premium.premium_payment_checker import get_payment_checker

            checker = await get_payment_checker()
            await checker.trigger_check_after_delay(20)
            logger.info(f"已触发支付检查器，订单: {order_id}")
        except Exception as e:
            logger.warning(f"触发支付检查器失败: {e}")

        return PremiumSubscriptionResponse(
            order_id=order_id,
            payment_address=payment_address,
            payment_amount=payment_amount,
            expires_at=order_expires_at.isoformat() + "Z" if order_expires_at else None,
            plan_name=plan_name,
            original_price=plan_price,
            duration_days=plan_duration,
            payment_platform=payment_platform,
        )

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"创建订单失败: {str(e)}")
    finally:
        try:
            await redis_client.delete(idempotency_key)
        except:
            pass


@router.get("/payment-status/{order_id}", response_model=PaymentStatusResponse)
async def get_payment_status(
    order_id: str, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """查询支付状态"""
    try:
        result = await db.execute(
            select(HLPremiumOrder)
            .filter(HLPremiumOrder.order_id == order_id, HLPremiumOrder.user_id == current_user.id)
        )
        order = result.scalars().first()

        if not order:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订单不存在或无权限访问")

        current_time = datetime.now(timezone.utc)
        order_expires_at = (
            order.expires_at if order.expires_at.tzinfo else order.expires_at.replace(tzinfo=timezone.utc)
        )
        if order_expires_at <= current_time and order.status == "pending":
            order.status = "expired"
            await db.commit()

        return PaymentStatusResponse(status=order.status, order_id=order_id, is_premium=current_user.is_premium)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"查询支付状态失败: {str(e)}")


@router.get("/plans", response_model=list[PremiumPlanResponse])
async def get_premium_plans(db: AsyncSession = Depends(get_async_db)):
    """获取所有可用的会员套餐"""
    try:
        result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.is_active == True).order_by(HLPremiumPlan.sort_order))
        plans = result.scalars().all()

        # 获取所有功能列表，用于构建权益
        result = await db.execute(select(HLMembershipFeature))
        all_features = result.scalars().all()
        features_by_level = {}
        for f in all_features:
            if f.level_key not in features_by_level:
                features_by_level[f.level_key] = []
            if f.has_access:
                features_by_level[f.level_key].append(f.feature_key)

        # 功能标识到中文名称的映射
        feature_name_map = {
            "hl_copy": "跟单Hyperliquid策略",
            "kol_copy": "跟单KOL策略",
            "ai_copy": "跟单AI量化策略",
            "whale_query": "庄家行为查询",
            "sr_query": "支撑阻力查询",
            "all_market": "全网数据浏览",
            "market_browse": "全网数据浏览",
            "custom_manager": "专属客户经理",
            "custom_api": "API接口对接",
            "custom_training": "专业培训支持",
        }

        return [
            PremiumPlanResponse(
                id=plan.id,
                plan_type=plan.plan_type,
                name=plan.name,
                description=plan.description or "",
                price_usdt=plan.price_usdt,
                duration_days=plan.duration_days,
                payment_duration_minutes=plan.payment_duration_minutes,
                is_active=plan.is_active,
                sort_order=plan.sort_order,
                level_key=plan.level_key,
                max_position_size=plan.max_position_size,
                is_default=plan.is_default,
                benefits=[feature_name_map.get(f, f) for f in features_by_level.get(plan.level_key, [])],
            )
            for plan in plans
        ]

    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取套餐失败: {str(e)}")


# ============= 会员系统 API 接口 =============


@router.get("/membership/status", response_model=UserMembershipResponse)
async def get_user_membership_status(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """获取当前用户的会员状态"""
    try:
        membership_service = get_membership_service()

        # 获取用户会员信息
        user_info = await membership_service.get_user_info(db, current_user.id)

        # 获取用户功能权限
        features = await membership_service.get_user_features(db, current_user.id)

        # 转换为响应模型
        feature_responses = [
            MembershipFeatureResponse(
                feature_key=f["feature_key"],
                feature_name=f["feature_name"],
                has_access=f["has_access"],
                time_limit_days=f["time_limit_days"],
                remaining_days=f["remaining_days"],
            )
            for f in features
        ]

        return UserMembershipResponse(
            user_id=user_info["user_id"],
            level=user_info["level"],
            is_premium=user_info["is_premium"],
            expires_at=user_info["expires_at"],
            started_at=user_info["started_at"],
            max_position=user_info["max_position"],
            features=feature_responses,
        )

    except Exception as e:
        logger.exception(f"获取会员状态失败: {str(e)}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取会员状态失败: {str(e)}")


@router.get("/membership/features", response_model=list[MembershipFeatureResponse])
async def get_user_membership_features(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """获取当前用户的功能权限列表"""
    try:
        membership_service = get_membership_service()
        features = await membership_service.get_user_features(db, current_user.id)

        return [
            MembershipFeatureResponse(
                feature_key=f["feature_key"],
                feature_name=f["feature_name"],
                has_access=f["has_access"],
                time_limit_days=f["time_limit_days"],
                remaining_days=f["remaining_days"],
            )
            for f in features
        ]

    except Exception as e:
        logger.exception(f"获取功能权限失败: {str(e)}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取功能权限失败: {str(e)}")


@router.get("/membership/levels", response_model=list[MembershipLevelResponse])
async def get_membership_levels(db: AsyncSession = Depends(get_async_db)):
    """获取所有会员等级配置"""
    try:
        membership_service = get_membership_service()
        levels = await membership_service.get_all_levels(db)

        return [
            MembershipLevelResponse(
                level_key=level["level_key"],
                name=level["name"],
                description=level["description"],
                price_usdt=level["price_usdt"],
                duration_days=level["duration_days"],
                max_position_size=level["max_position_size"],
                is_default=level["is_default"],
            )
            for level in levels
        ]

    except Exception as e:
        logger.exception(f"获取会员等级失败: {str(e)}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取会员等级失败: {str(e)}")


@router.get("/membership/check/{feature_key}")
async def check_feature_access(
    feature_key: str, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """检查用户是否有指定功能的访问权限

    Args:
        feature_key: 功能标识，如 'hl_copy', 'kol_copy', 'whale_query' 等

    Returns:
        权限检查结果，包含 has_access 和剩余天数
    """
    try:
        membership_service = get_membership_service()
        has_access, remaining_days = await membership_service.check_feature_access(db, current_user.id, feature_key)

        return {
            "feature_key": feature_key,
            "has_access": has_access,
            "remaining_days": remaining_days,
            "user_id": current_user.id,
        }

    except Exception as e:
        logger.exception(f"检查功能权限失败: {str(e)}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"检查功能权限失败: {str(e)}")


@router.get("/config", response_model=list[PremiumConfigResponse])
async def get_premium_configs(db: AsyncSession = Depends(get_async_db)):
    """获取所有收款配置"""
    try:
        result = await db.execute(
            select(HLPremiumConfig)
            .filter(HLPremiumConfig.is_active == True)
            .order_by(HLPremiumConfig.weight.desc())
        )
        configs = result.scalars().all()

        return [
            PremiumConfigResponse(
                id=config.id,
                name=config.name,
                payment_address=config.payment_address,
                payment_platform=config.payment_platform,
                weight=config.weight,
                is_active=config.is_active,
            )
            for config in configs
        ]

    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取配置失败: {str(e)}")


# ============= 管理员API接口 =============


@router.post("/admin/config", response_model=PremiumConfigResponse)
async def admin_create_premium_config(
    config: PremiumConfigRequest, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员创建收款配置"""
    try:
        await verify_admin_permission(current_user, db)

        new_config = HLPremiumConfig(
            name=config.name,
            payment_address=config.payment_address,
            payment_platform=config.payment_platform,
            weight=config.weight,
            is_active=config.is_active,
        )

        db.add(new_config)
        await db.commit()
        await db.refresh(new_config)

        return PremiumConfigResponse(
            id=new_config.id,
            name=new_config.name,
            payment_address=new_config.payment_address,
            payment_platform=new_config.payment_platform,
            weight=new_config.weight,
            is_active=new_config.is_active,
        )

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"创建配置失败: {str(e)}")


@router.get("/admin/config", response_model=list[PremiumConfigResponse])
async def admin_get_all_premium_configs(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员获取所有收款配置（包括禁用的）"""
    try:
        await verify_admin_permission(current_user, db)

        result = await db.execute(
            select(HLPremiumConfig).order_by(HLPremiumConfig.weight.desc(), HLPremiumConfig.created_at.desc())
        )
        configs = result.scalars().all()

        return [
            PremiumConfigResponse(
                id=config.id,
                name=config.name,
                payment_address=config.payment_address,
                payment_platform=config.payment_platform,
                weight=config.weight,
                is_active=config.is_active,
            )
            for config in configs
        ]

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取配置失败: {str(e)}")


@router.put("/admin/config/{config_id}", response_model=PremiumConfigResponse)
async def admin_update_premium_config(
    config_id: int,
    config_update: PremiumConfigUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员更新收款配置"""
    try:
        await verify_admin_permission(current_user, db)

        result = await db.execute(select(HLPremiumConfig).filter(HLPremiumConfig.id == config_id))
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="收款配置不存在")

        update_data = config_update.dict(exclude_unset=True)
        for field, value in update_data.items():
            setattr(config, field, value)

        config.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(config)

        return PremiumConfigResponse(
            id=config.id,
            name=config.name,
            payment_address=config.payment_address,
            payment_platform=config.payment_platform,
            weight=config.weight,
            is_active=config.is_active,
        )

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"更新配置失败: {str(e)}")


@router.delete("/admin/config/{config_id}")
async def admin_delete_premium_config(
    config_id: int, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员删除收款配置"""
    try:
        await verify_admin_permission(current_user, db)

        result = await db.execute(select(HLPremiumConfig).filter(HLPremiumConfig.id == config_id))
        config = result.scalar_one_or_none()
        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="收款配置不存在")

        db.delete(config)
        await db.commit()

        return {"message": "收款配置已删除", "config_id": config_id}

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"删除配置失败: {str(e)}")


@router.get("/admin/plans", response_model=list[PremiumPlanResponse])
async def admin_get_all_premium_plans(
    current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员获取所有会员套餐（包括禁用的）"""
    try:
        await verify_admin_permission(current_user, db)

        plans_result = await db.execute(
            select(HLPremiumPlan).order_by(HLPremiumPlan.sort_order, HLPremiumPlan.created_at.desc())
        )
        plans = plans_result.scalars().all()

        # 获取所有功能列表，用于构建权益
        features_result = await db.execute(select(HLMembershipFeature))
        all_features = features_result.scalars().all()
        features_by_level = {}
        for f in all_features:
            if f.level_key not in features_by_level:
                features_by_level[f.level_key] = []
            if f.has_access:
                features_by_level[f.level_key].append(f.feature_key)

        # 功能标识到中文名称的映射
        feature_name_map = {
            "hl_copy": "跟单Hyperliquid策略",
            "kol_copy": "跟单KOL策略",
            "ai_copy": "跟单AI量化策略",
            "whale_query": "庄家行为查询",
            "sr_query": "支撑阻力查询",
            "all_market": "全网数据浏览",
            "custom_manager": "专属客户经理",
            "custom_api": "API接口对接",
            "custom_training": "专业培训支持",
        }

        return [
            PremiumPlanResponse(
                id=plan.id,
                plan_type=plan.plan_type,
                name=plan.name,
                description=plan.description or "",
                price_usdt=plan.price_usdt,
                duration_days=plan.duration_days,
                payment_duration_minutes=plan.payment_duration_minutes,
                is_active=plan.is_active,
                sort_order=plan.sort_order,
                level_key=plan.level_key,
                max_position_size=plan.max_position_size,
                is_default=plan.is_default,
                benefits=[feature_name_map.get(f, f) for f in features_by_level.get(plan.level_key, [])],
            )
            for plan in plans
        ]

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取套餐失败: {str(e)}")


@router.get("/admin/orders", response_model=list[AdminOrderResponse])
async def admin_get_premium_orders(
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
    status_filter: Optional[str] = None,
    page: int = 1,
    limit: int = 50,
):
    """管理员查看会员订单"""
    try:
        await verify_admin_permission(current_user, db)

        query = (
            select(HLPremiumOrder, HLUser.email, HLPremiumPlan.name.label("plan_name"))
            .join(HLUser, HLPremiumOrder.user_id == HLUser.id)
            .join(HLPremiumPlan, HLPremiumOrder.plan_id == HLPremiumPlan.id)
        )

        if status_filter:
            query = query.filter(HLPremiumOrder.status == status_filter)

        offset = (page - 1) * limit
        query = query.order_by(HLPremiumOrder.created_at.desc()).offset(offset).limit(limit)
        result = await db.execute(query)
        orders = result.all()

        return [
            AdminOrderResponse(
                id=order.HLPremiumOrder.id,
                user_id=order.HLPremiumOrder.user_id,
                user_email=order.email,
                plan_name=order.plan_name,
                order_id=order.HLPremiumOrder.order_id,
                payment_address=order.HLPremiumOrder.payment_address,
                payment_amount=order.HLPremiumOrder.payment_amount,
                original_price=order.HLPremiumOrder.original_price,
                plan_type=order.HLPremiumOrder.plan_type,
                duration_days=order.HLPremiumOrder.duration_days,
                status=order.HLPremiumOrder.status,
                tx_hash=order.HLPremiumOrder.tx_hash,
                created_at=order.HLPremiumOrder.created_at,
                paid_at=order.HLPremiumOrder.paid_at,
                expires_at=order.HLPremiumOrder.expires_at,
            )
            for order in orders
        ]

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"获取订单失败: {str(e)}")


@router.post("/admin/plans", response_model=PremiumPlanResponse)
async def admin_create_premium_plan(
    plan: PremiumPlanRequest, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员创建会员套餐"""
    try:
        await verify_admin_permission(current_user, db)

        result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.plan_type == plan.plan_type))
        existing_plan = result.scalar_one_or_none()

        if existing_plan:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"套餐类型 {plan.plan_type} 已存在")

        new_plan = HLPremiumPlan(
            plan_type=plan.plan_type,
            name=plan.name,
            description=plan.description or "",
            price_usdt=plan.price_usdt,
            duration_days=plan.duration_days,
            payment_duration_minutes=plan.payment_duration_minutes,
            is_active=plan.is_active,
            sort_order=plan.sort_order,
        )

        db.add(new_plan)
        await db.commit()
        await db.refresh(new_plan)

        return PremiumPlanResponse(
            id=new_plan.id,
            plan_type=new_plan.plan_type,
            name=new_plan.name,
            description=new_plan.description,
            price_usdt=new_plan.price_usdt,
            duration_days=new_plan.duration_days,
            payment_duration_minutes=new_plan.payment_duration_minutes,
            is_active=new_plan.is_active,
            sort_order=new_plan.sort_order,
        )

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"创建套餐失败: {str(e)}")


@router.put("/admin/plans/{plan_id}", response_model=PremiumPlanResponse)
async def admin_update_premium_plan(
    plan_id: int,
    plan_update: PremiumPlanUpdateRequest,
    current_user: HLUser = Depends(get_current_hl_user),
    db: AsyncSession = Depends(get_async_db),
):
    """管理员更新会员套餐"""
    try:
        await verify_admin_permission(current_user, db)

        result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.id == plan_id))
        plan = result.scalar_one_or_none()
        if not plan:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会员套餐不存在")

        if plan_update.plan_type and plan_update.plan_type != plan.plan_type:
            existing_result = await db.execute(
                select(HLPremiumPlan).filter(
                    HLPremiumPlan.plan_type == plan_update.plan_type,
                    HLPremiumPlan.id != plan_id
                )
            )
            existing_plan = existing_result.scalar_one_or_none()

            if existing_plan:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=f"套餐类型 {plan_update.plan_type} 已被其他套餐使用"
                )

        update_data = plan_update.dict(exclude_unset=True)
        for field, value in update_data.items():
            setattr(plan, field, value)

        plan.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(plan)

        return PremiumPlanResponse(
            id=plan.id,
            plan_type=plan.plan_type,
            name=plan.name,
            description=plan.description or "",
            price_usdt=plan.price_usdt,
            duration_days=plan.duration_days,
            payment_duration_minutes=plan.payment_duration_minutes,
            is_active=plan.is_active,
            sort_order=plan.sort_order,
        )

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"更新套餐失败: {str(e)}")


@router.delete("/admin/plans/{plan_id}")
async def admin_delete_premium_plan(
    plan_id: int, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """管理员删除会员套餐"""
    try:
        await verify_admin_permission(current_user, db)

        plan_result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.id == plan_id))
        plan = plan_result.scalar_one_or_none()
        if not plan:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会员套餐不存在")

        has_orders_result = await db.execute(select(HLPremiumOrder).filter(HLPremiumOrder.plan_id == plan_id))
        has_orders = has_orders_result.scalar_one_or_none()

        if has_orders:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="该套餐存在关联订单，无法删除。请先禁用该套餐"
            )

        db.delete(plan)
        await db.commit()

        return {"message": "会员套餐已删除", "plan_id": plan_id}

    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"删除套餐失败: {str(e)}")


# ============= 用户API接口 =============


@router.post("/config", response_model=PremiumConfigResponse)
async def create_premium_config(
    config: PremiumConfigRequest, current_user: HLUser = Depends(get_current_hl_user), db: AsyncSession = Depends(get_async_db)
):
    """创建收款配置（兼容性接口）"""
    return await admin_create_premium_config(config, current_user, db)
