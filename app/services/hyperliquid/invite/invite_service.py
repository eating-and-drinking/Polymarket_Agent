from typing import Optional, List, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import and_

from app.models.hyperliquid_invite import HLUserProfile, HLUserInvite, HLInviteCommission, HLInviteConfig
from app.models.hyperliquid_models import HLUser
from app.services.hyperliquid.invite.invite_code_generator import generate_invite_code, validate_invite_code_format


class InviteService:
    """邀请服务"""

    def __init__(self, db: Session):
        self.db = db

    def get_or_create_profile(self, user_id: int) -> HLUserProfile:
        """获取或创建用户资料"""
        profile = self.db.query(HLUserProfile).filter(HLUserProfile.user_id == user_id).first()
        if not profile:
            profile = HLUserProfile(
                user_id=user_id,
                invite_code=self._generate_unique_code()
            )
            self.db.add(profile)
            self.db.commit()
            self.db.refresh(profile)
        return profile

    def _generate_unique_code(self) -> str:
        """生成唯一邀请码"""
        max_attempts = 10
        for _ in range(max_attempts):
            code = generate_invite_code()
            exists = self.db.query(HLUserProfile).filter(HLUserProfile.invite_code == code).first()
            if not exists:
                return code
        raise ValueError("无法生成唯一邀请码")

    def get_invite_code(self, user_id: int, base_url: str = "") -> Tuple[str, str]:
        """获取用户邀请码和邀请链接"""
        profile = self.get_or_create_profile(user_id)
        invite_link = f"{base_url.rstrip('/')}/register?code={profile.invite_code}" if base_url else ""
        return profile.invite_code, invite_link

    def validate_invite_code(self, code: str) -> Optional[HLUserProfile]:
        """验证邀请码是否有效"""
        if not validate_invite_code_format(code):
            return None
        return self.db.query(HLUserProfile).filter(HLUserProfile.invite_code == code.upper()).first()

    def bind_invite_relation(self, inviter_id: int, invited_id: int, invite_code: str) -> HLUserInvite:
        """绑定邀请关系"""
        # 检查是否已经绑定过
        existing = self.db.query(HLUserInvite).filter(HLUserInvite.invited_id == invited_id).first()
        if existing:
            return existing

        relation = HLUserInvite(
            inviter_id=inviter_id,
            invited_id=invited_id,
            invite_code=invite_code.upper()
        )
        self.db.add(relation)
        self.db.commit()
        self.db.refresh(relation)
        return relation

    def get_invite_relation(self, user_id: int) -> Optional[HLUserInvite]:
        """获取用户的邀请关系（作为被邀请人）"""
        return self.db.query(HLUserInvite).filter(HLUserInvite.invited_id == user_id).first()

    def get_invite_stats(self, user_id: int) -> dict:
        """获取邀请统计数据"""
        # 被邀请人数
        total_invited = self.db.query(HLUserInvite).filter(HLUserInvite.inviter_id == user_id).count()

        # 有效被邀请人（有会员订单的用户）
        invited_ids = [r.invited_id for r in self.db.query(HLUserInvite).filter(HLUserInvite.inviter_id == user_id).all()]
        valid_invited = self.db.query(HLUser).filter(
            and_(HLUser.id.in_(invited_ids), HLUser.is_premium == True)
        ).count() if invited_ids else 0

        # 累计提成
        profile = self.db.query(HLUserProfile).filter(HLUserProfile.user_id == user_id).first()
        total_commission = profile.total_commission if profile else 0.0
        balance_usdt = profile.balance_usdt if profile else 0.0

        return {
            "total_invited": total_invited,
            "valid_invited": valid_invited,
            "total_commission": total_commission,
            "pending_commission": balance_usdt
        }

    def get_invited_list(self, user_id: int, skip: int = 0, limit: int = 20) -> Tuple[List[dict], int]:
        """获取被邀请人列表"""
        relations = self.db.query(HLUserInvite).filter(HLUserInvite.inviter_id == user_id).offset(skip).limit(limit).all()

        items = []
        for rel in relations:
            user = self.db.query(HLUser).filter(HLUser.id == rel.invited_id).first()
            if user:
                items.append({
                    "id": rel.id,
                    "invited_id": user.id,
                    "username": user.username,
                    "email": user.email,
                    "is_premium": user.is_premium,
                    "invited_at": rel.created_at
                })

        total = self.db.query(HLUserInvite).filter(HLUserInvite.inviter_id == user_id).count()
        return items, total

    def get_commission_history(self, user_id: int, skip: int = 0, limit: int = 20) -> Tuple[List[dict], int]:
        """获取提成记录"""
        commissions = self.db.query(HLInviteCommission).filter(
            HLInviteCommission.inviter_id == user_id
        ).order_by(HLInviteCommission.created_at.desc()).offset(skip).limit(limit).all()

        items = []
        for comm in commissions:
            user = self.db.query(HLUser).filter(HLUser.id == comm.invited_id).first()
            items.append({
                "id": comm.id,
                "invited_id": comm.invited_id,
                "invited_username": user.username if user else "未知",
                "order_id": comm.order_id,
                "order_amount": comm.order_amount,
                "commission_amount": comm.commission_amount,
                "created_at": comm.created_at
            })

        total = self.db.query(HLInviteCommission).filter(HLInviteCommission.inviter_id == user_id).count()
        return items, total

    def calculate_commission(self, order_amount: float) -> float:
        """计算提成金额"""
        config = self.get_config()
        rate = config.commission_rate if config else 10.0
        return round(order_amount * rate / 100, 2)

    def grant_commission(self, inviter_id: int, amount: float, order_id: int, invited_id: int) -> HLInviteCommission:
        """发放提成"""
        # 创建提成记录
        commission = HLInviteCommission(
            inviter_id=inviter_id,
            invited_id=invited_id,
            order_id=order_id,
            order_amount=amount,
            commission_amount=amount
        )
        self.db.add(commission)

        # 更新邀请人余额和累计提成
        profile = self.get_or_create_profile(inviter_id)
        profile.balance_usdt = (profile.balance_usdt or 0) + amount
        profile.total_commission = (profile.total_commission or 0) + amount

        self.db.commit()
        self.db.refresh(commission)
        return commission

    def withdraw_balance(self, user_id: int, amount: float) -> Tuple[bool, str, Optional[float]]:
        """提现余额"""
        profile = self.db.query(HLUserProfile).filter(HLUserProfile.user_id == user_id).first()
        if not profile:
            return False, "用户资料不存在", None

        config = self.get_config()
        min_amount = config.min_withdraw_amount if config else 10.0

        if amount < min_amount:
            return False, f"最低提现金额为 {min_amount} USDT", None

        if profile.balance_usdt < amount:
            return False, "余额不足", None

        # TODO: 这里应该调用实际的提现逻辑
        # 目前只更新余额
        profile.balance_usdt -= amount
        self.db.commit()

        return True, "提现成功", profile.balance_usdt

    def get_config(self) -> Optional[HLInviteConfig]:
        """获取邀请配置"""
        config = self.db.query(HLInviteConfig).first()
        if not config:
            # 创建默认配置
            config = HLInviteConfig()
            self.db.add(config)
            self.db.commit()
            self.db.refresh(config)
        return config

    def update_config(self, commission_rate: Optional[float] = None,
                     is_enabled: Optional[bool] = None,
                     min_withdraw_amount: Optional[float] = None) -> HLInviteConfig:
        """更新邀请配置"""
        config = self.get_config()

        if commission_rate is not None:
            config.commission_rate = commission_rate
        if is_enabled is not None:
            config.is_enabled = is_enabled
        if min_withdraw_amount is not None:
            config.min_withdraw_amount = min_withdraw_amount

        self.db.commit()
        self.db.refresh(config)
        return config

    def is_invite_enabled(self) -> bool:
        """检查邀请功能是否启用"""
        config = self.get_config()
        return config.is_enabled if config else True


def get_invite_service(db: Session) -> InviteService:
    """获取邀请服务实例"""
    return InviteService(db)
