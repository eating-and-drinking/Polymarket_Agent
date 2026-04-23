from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import relationship
from datetime import datetime
from app.core.database import Base


class HLUserProfile(Base):
    """用户扩展信息表

    存储用户的邀请码、余额、累计提成等信息。
    """
    __tablename__ = "hl_user_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, unique=True, index=True)

    # 邀请码（6位大写字母数字，唯一）
    invite_code = Column(String(10), unique=True, index=True)

    # 余额相关
    balance_usdt = Column(Float, default=0.0)
    total_commission = Column(Float, default=0.0)

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关联
    user = relationship("HLUser", backref="profile")

    __table_args__ = (
        Index('idx_user_profile_user_id', 'user_id'),
    )


class HLUserInvite(Base):
    """邀请关系表

    记录用户之间的邀请关系。
    """
    __tablename__ = "hl_user_invites"

    id = Column(Integer, primary_key=True, index=True)
    inviter_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)
    invited_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)

    # 使用的邀请码
    invite_code = Column(String(10), nullable=False)

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)

    # 关联
    inviter = relationship("HLUser", foreign_keys=[inviter_id], backref="invited_users")
    invited_user = relationship("HLUser", foreign_keys=[invited_id], backref="invited_by")

    __table_args__ = (
        UniqueConstraint('invited_id', name='uix_invite_one_per_user'),
        Index('idx_invite_inviter_id', 'inviter_id'),
    )


class HLInviteCommission(Base):
    """提成记录表

    记录邀请提成的详细信息。
    """
    __tablename__ = "hl_invite_commissions"

    id = Column(Integer, primary_key=True, index=True)

    # 获得提成的用户（邀请人）
    inviter_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)

    # 被邀请人
    invited_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)

    # 关联的会员订单
    order_id = Column(Integer, ForeignKey("hl_premium_orders.id"), nullable=False)

    # 金额
    order_amount = Column(Float, nullable=False)  # 订单金额（USDT）
    commission_amount = Column(Float, nullable=False)  # 提成金额

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)

    # 关联
    inviter = relationship("HLUser", foreign_keys=[inviter_id], backref="commissions")
    invited_user = relationship("HLUser", foreign_keys=[invited_id])
    order = relationship("HLPremiumOrder")

    __table_args__ = (
        Index('idx_commission_inviter_id', 'inviter_id'),
        Index('idx_commission_invited_id', 'invited_id'),
    )


class HLInviteConfig(Base):
    """邀请配置表

    存储邀请功能的全局配置。
    """
    __tablename__ = "hl_invite_config"

    id = Column(Integer, primary_key=True, index=True)

    # 提成比例（百分比，默认10%）
    commission_rate = Column(Float, nullable=False, default=10.0)

    # 是否启用邀请功能
    is_enabled = Column(Boolean, nullable=False, default=True)

    # 最低提现额度
    min_withdraw_amount = Column(Float, nullable=False, default=10.0)

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
