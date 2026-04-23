from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime

from ..core.database import Base


class HLPremiumPlan(Base):
    __tablename__ = "hl_premium_plans"

    id = Column(Integer, primary_key=True, index=True)
    plan_type = Column(String(20), nullable=False, unique=True)
    level_key = Column(String(20), unique=True, nullable=True)  # 'free', 'standard', 'advanced', 'custom'
    name = Column(String(50), nullable=False)
    description = Column(Text)
    price_usdt = Column(Float, nullable=False)
    duration_days = Column(Integer, nullable=False)
    max_position_size = Column(Float, nullable=True)  # 开仓上限
    is_default = Column(Boolean, default=False)  # 是否默认套餐
    payment_duration_minutes = Column(Integer, nullable=False, default=30)
    is_active = Column(Boolean, nullable=False, default=True)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    orders = relationship("HLPremiumOrder", back_populates="plan")


class HLMembershipFeature(Base):
    """会员功能权限表"""
    __tablename__ = "hl_membership_features"

    id = Column(Integer, primary_key=True, index=True)
    level_key = Column(String(20), nullable=False)  # 关联 plan.level_key
    feature_key = Column(String(50), nullable=False)  # 功能标识
    has_access = Column(Boolean, default=True)  # 是否有权限
    time_limit_days = Column(Integer, nullable=True)  # 天数限制（NULL=无限制）
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class HLPremiumConfig(Base):
    __tablename__ = "hl_premium_config"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    payment_address = Column(String(100), nullable=False)
    payment_platform = Column(String(50), nullable=False)
    weight = Column(Integer, nullable=False, default=1)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class HLPremiumOrder(Base):
    __tablename__ = "hl_premium_orders"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False)
    plan_id = Column(Integer, ForeignKey("hl_premium_plans.id"), nullable=False)
    order_id = Column(String(50), unique=True, nullable=False, index=True)
    payment_address = Column(String(100), nullable=False)
    payment_amount = Column(String(20), nullable=False)
    original_price = Column(Float, nullable=False)
    plan_type = Column(String(20), nullable=False)
    duration_days = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    tx_hash = Column(String(100))
    address_locked = Column(Boolean, default=True)  # 地址锁定：创建订单时锁定，支付成功/过期时释放
    created_at = Column(DateTime, default=datetime.utcnow)
    paid_at = Column(DateTime)
    expires_at = Column(DateTime, nullable=False)
    
    user = relationship("HLUser", back_populates="premium_orders")
    plan = relationship("HLPremiumPlan", back_populates="orders")
