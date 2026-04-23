"""Kelly copy configuration models."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, Numeric, String
from sqlalchemy.sql import func

from app.core.database import Base


class KellyCopyConfig(Base):
    __tablename__ = "kelly_copy_configs"
    __table_args__ = (
        Index("uq_kelly_copy_configs_user_id", "user_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    copy_mode = Column(String(50), nullable=False, default="fixed_amount")
    conviction_filter = Column(String(50), nullable=False, default="standard")
    min_per_trade = Column(Numeric(20, 8), nullable=False, default=0.1)
    max_per_trade = Column(Numeric(20, 8), nullable=False, default=2.5)
    buy_cost_cap = Column(Numeric(20, 8), nullable=False, default=15)
    max_price_deviation = Column(Numeric(10, 4), nullable=False, default=5)
    price_range_min = Column(Numeric(10, 4), nullable=False, default=0.01)
    price_range_max = Column(Numeric(10, 4), nullable=False, default=1)
    copy_sell = Column(Boolean, nullable=False, default=True)
    auto_tpsl = Column(Boolean, nullable=False, default=False)
    no_auto_sell = Column(Boolean, nullable=False, default=False)
    authorization_period_days = Column(Integer, nullable=False, default=30)
    auto_renew_authorization = Column(Boolean, nullable=False, default=False)
    remind_before_authorization_expire = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
