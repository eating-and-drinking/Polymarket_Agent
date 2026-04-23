"""
会员权限服务

提供会员等级、功能权限、开仓上限等查询功能
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, List, Dict, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from fastapi import HTTPException, status
from app.core.database import SessionLocal
from app.models.hyperliquid_premium import HLPremiumPlan, HLMembershipFeature
from app.models.hyperliquid_models import HLUser
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class MembershipService:
    """会员权限服务"""

    # 功能标识定义
    FEATURE_MARKET_BROWSE = "market_browse"
    FEATURE_HL_COPY = "hl_copy"
    FEATURE_KOL_COPY = "kol_copy"
    FEATURE_AI_COPY = "ai_copy"
    FEATURE_WHALE_QUERY = "whale_query"
    FEATURE_SR_QUERY = "sr_query"

    # 功能名称映射
    FEATURE_NAMES = {
        FEATURE_MARKET_BROWSE: "全网数据浏览",
        FEATURE_HL_COPY: "跟单Hyperliquid策略",
        FEATURE_KOL_COPY: "跟单KOL策略",
        FEATURE_AI_COPY: "跟单AI量化策略",
        FEATURE_WHALE_QUERY: "庄家行为查询",
        FEATURE_SR_QUERY: "支撑阻力查询",
    }

    def __init__(self):
        pass

    async def _execute(self, db: AsyncSession | Session, statement: Any):
        """兼容同步/异步 Session 执行查询。"""
        if isinstance(db, AsyncSession):
            return await db.execute(statement)
        return db.execute(statement)

    async def get_user_level(self, db: AsyncSession | Session, user_id: int) -> str:
        """
        获取用户会员等级

        Args:
            db: 异步数据库会话
            user_id: 用户ID

        Returns:
            会员等级: 'free', 'standard', 'advanced', 'custom'
        """
        result = await self._execute(db, select(HLUser).filter(HLUser.id == user_id))
        user = result.scalars().first()
        if not user:
            return "free"

        # 如果会员已过期，降级到 free
        if user.is_premium and user.premium_expires_at:
            expires_at = user.premium_expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at < datetime.now(timezone.utc):
                return "free"

        return user.membership_level or "free"

    async def get_user_info(self, db: AsyncSession | Session, user_id: int) -> Dict:
        """
        获取用户会员信息

        Args:
            db: 异步数据库会话
            user_id: 用户ID

        Returns:
            会员信息字典
        """
        result = await self._execute(db, select(HLUser).filter(HLUser.id == user_id))
        user = result.scalars().first()
        if not user:
            return {
                "user_id": user_id,
                "level": "free",
                "is_premium": False,
                "expires_at": None,
                "started_at": None,
                "max_position": 3000,
            }

        level = await self.get_user_level(db, user_id)

        # 获取该等级的默认开仓上限
        result = await self._execute(db, select(HLPremiumPlan).filter(HLPremiumPlan.level_key == level))
        plan = result.scalars().first()

        max_position = plan.max_position_size if plan else 3000

        return {
            "user_id": user_id,
            "level": level,
            "is_premium": user.is_premium,
            "expires_at": user.premium_expires_at.isoformat() if user.premium_expires_at else None,
            "started_at": user.membership_started_at.isoformat() if user.membership_started_at else None,
            "max_position": max_position,
        }

    async def check_feature_access(
        self, db: AsyncSession | Session, user_id: int, feature_key: str
    ) -> Tuple[bool, int]:
        """
        检查用户是否有功能权限

        Args:
            db: 异步数据库会话
            user_id: 用户ID
            feature_key: 功能标识

        Returns:
            (是否有权限, 剩余天数)
            - 剩余天数: -1 表示无限制, 0 表示已过期, >0 表示剩余天数
        """
        result = await self._execute(db, select(HLUser).filter(HLUser.id == user_id))
        user = result.scalars().first()
        if not user:
            return False, 0

        level = await self.get_user_level(db, user_id)

        # 获取功能权限配置
        result = await self._execute(
            db,
            select(HLMembershipFeature).filter(
                HLMembershipFeature.level_key == level,
                HLMembershipFeature.feature_key == feature_key
            )
        )
        feature = result.scalars().first()

        if not feature or not feature.has_access:
            return False, -1

        # 如果没有时间限制，返回无限制
        if feature.time_limit_days is None:
            return True, -1

        # 计算剩余天数
        if user.membership_started_at:
            started_at = user.membership_started_at.replace(tzinfo=timezone.utc) if not user.membership_started_at.tzinfo else user.membership_started_at
            expired_at = started_at + timedelta(days=feature.time_limit_days)
            now = datetime.now(timezone.utc)

            if expired_at <= now:
                return False, 0

            remaining_days = (expired_at - now).days
            return True, remaining_days
        else:
            # 如果没有开始时间，检查 premium_expires_at
            if user.premium_expires_at:
                expires_at = user.premium_expires_at.replace(tzinfo=None) if user.premium_expires_at.tzinfo else user.premium_expires_at
                now = datetime.now(timezone.utc)

                if expires_at <= now:
                    return False, 0

                remaining_days = (expires_at - now).days
                return True, remaining_days

            # 默认返回完整天数
            return True, feature.time_limit_days

    async def get_user_features(self, db: AsyncSession | Session, user_id: int) -> List[Dict]:
        """
        获取用户所有功能权限状态

        Args:
            db: 异步数据库会话
            user_id: 用户ID

        Returns:
            功能权限列表
        """
        level = await self.get_user_level(db, user_id)
        result = await self._execute(db, select(HLUser).filter(HLUser.id == user_id))
        user = result.scalars().first()

        features = []
        for feature_key, feature_name in self.FEATURE_NAMES.items():
            result = await self._execute(
                db,
                select(HLMembershipFeature).filter(
                    HLMembershipFeature.level_key == level,
                    HLMembershipFeature.feature_key == feature_key
                )
            )
            feature = result.scalars().first()

            if not feature:
                features.append({
                    "feature_key": feature_key,
                    "feature_name": feature_name,
                    "has_access": False,
                    "time_limit_days": None,
                    "remaining_days": 0,
                })
                continue

            has_access, remaining_days = await self.check_feature_access(db, user_id, feature_key)

            features.append({
                "feature_key": feature_key,
                "feature_name": feature_name,
                "has_access": has_access,
                "time_limit_days": feature.time_limit_days,
                "remaining_days": remaining_days,
            })

        return features

    async def get_max_position_limit(self, db: AsyncSession | Session, user_id: int) -> float:
        """
        获取用户开仓上限

        Args:
            db: 异步数据库会话
            user_id: 用户ID

        Returns:
            开仓上限 (USDT)
        """
        result = await self._execute(db, select(HLUser).filter(HLUser.id == user_id))
        user = result.scalars().first()
        if not user:
            return 3000.0

        level = await self.get_user_level(db, user_id)

        result = await self._execute(db, select(HLPremiumPlan).filter(HLPremiumPlan.level_key == level))
        plan = result.scalars().first()

        return plan.max_position_size if plan and plan.max_position_size else 3000.0

    async def get_all_levels(self, db: AsyncSession | Session) -> List[Dict]:
        """
        获取所有会员等级

        Args:
            db: 异步数据库会话

        Returns:
            会员等级列表
        """
        result = await self._execute(
            db,
            select(HLPremiumPlan).filter(HLPremiumPlan.is_active == True).order_by(HLPremiumPlan.sort_order)
        )
        plans = result.scalars().all()

        return [
            {
                "level_key": plan.level_key or "",
                "name": plan.name or "",
                "description": plan.description or "",
                "price_usdt": plan.price_usdt,
                "duration_days": plan.duration_days,
                "max_position_size": plan.max_position_size,
                "is_default": plan.is_default,
            }
            for plan in plans
        ]


# 全局服务实例
_membership_service: Optional[MembershipService] = None


def get_membership_service() -> MembershipService:
    """获取会员权限服务实例"""
    global _membership_service
    if _membership_service is None:
        _membership_service = MembershipService()
    return _membership_service


def require_feature(feature_key: str):
    """
    创建权限检查依赖函数

    Args:
        feature_key: 功能标识，如 'hl_copy', 'kol_copy', 'whale_query', 'sr_query'

    Returns:
        FastAPI 依赖函数，用于检查用户是否有指定功能的访问权限

    使用方式:
        from app.services.hyperliquid.premium.membership_service import require_feature

        @router.get("/some-endpoint")
        async def some_endpoint(
            current_user: HLUser = Depends(get_current_hl_user),
            db: AsyncSession = Depends(get_async_db)
        ):
            # 手动检查权限
            await check_feature_access(db, current_user.id, feature_key)
            ...
    """
    async def check_permission(current_user, db: AsyncSession):
        """异步权限检查函数"""
        membership_service = get_membership_service()
        has_access, remaining_days = await membership_service.check_feature_access(
            db, current_user.id, feature_key
        )

        if not has_access:
            feature_names = membership_service.FEATURE_NAMES
            feature_name = feature_names.get(feature_key, feature_key)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"您没有访问「{feature_name}」的权限，请升级会员后使用"
            )

        # 将权限信息附加到 current_user 对象，方便后续使用
        current_user._feature_access = {
            feature_key: {
                "has_access": has_access,
                "remaining_days": remaining_days
            }
        }

        return current_user

    return check_permission


async def get_user_feature_status(user_id: int, feature_key: str, db: AsyncSession) -> dict:
    """
    获取用户功能权限状态（异步版本）

    Args:
        user_id: 用户ID
        feature_key: 功能标识
        db: 异步数据库会话

    Returns:
        包含 has_access 和 remaining_days 的字典
    """
    membership_service = get_membership_service()
    has_access, remaining_days = await membership_service.check_feature_access(
        db, user_id, feature_key
    )
    return {
        "has_access": has_access,
        "remaining_days": remaining_days
    }
