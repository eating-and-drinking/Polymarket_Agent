"""
用户 KOL 收藏模型

存储用户收藏的 KOL（交易员）信息
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


class KolFavorite(Base):
    """用户收藏的 KOL"""

    __tablename__ = "kol_favorites"

    id = Column(Integer, primary_key=True, index=True)
    hl_user_id = Column(Integer, ForeignKey("hl_users.id"), nullable=False, index=True)
    kol_id = Column(String(100), nullable=False)  # KOL ID（可能是 HLWallet.id, Binance portfolio_id, Gate portfolio_id）
    kol_platform = Column(String(20), nullable=False)  # 'hyperliquid', 'binance', 'gate'
    kol_name = Column(String(100))  # KOL 名称（冗余存储，方便显示）
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # 关系 - 关联 HLUser
    user = relationship("HLUser", foreign_keys=[hl_user_id], primaryjoin="KolFavorite.hl_user_id == HLUser.id", lazy="joined")

    # 唯一约束：同一用户不能重复收藏同一 KOL
    __table_args__ = (
        UniqueConstraint('hl_user_id', 'kol_id', 'kol_platform', name='uq_kol_favorite'),
    )

    class Config:
        from_attributes = True
