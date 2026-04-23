"""
用户自选交易对模型（关联 HLUser）

行情页面的用户自选合约和现货配置，关联 Hyperliquid 用户体系
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


class UserFavorite(Base):
    __tablename__ = "user_favorites"

    id = Column(Integer, primary_key=True, index=True)
    hl_user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)
    symbol_type = Column(String(20), nullable=False)  # 'futures' 或 'spot'
    symbols = Column(Text, nullable=False)  # JSON string: ["BTCUSDT", "ETHUSDT"]
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # 关系 - 关联 HLUser
    user = relationship("HLUser", foreign_keys=[hl_user_id], primaryjoin="UserFavorite.hl_user_id == HLUser.id", lazy="joined")

    class Config:
        from_attributes = True
