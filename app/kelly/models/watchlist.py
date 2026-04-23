"""Kelly watchlist persistence models."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class KellyWatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (
        Index("uq_watchlist_items_user_wallet", "user_id", "proxy_wallet", unique=True),
        Index("idx_watchlist_items_user_id", "user_id"),
        Index("idx_watchlist_items_proxy_wallet", "proxy_wallet"),
        Index("idx_watchlist_items_created_at", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    proxy_wallet = Column(String(128), nullable=False)
    source = Column(String(32), nullable=False, default="manual_search", server_default="manual_search")
    note = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    alert_rules = relationship(
        "KellyWatchlistAlertRule",
        back_populates="watchlist_item",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class KellyWatchlistAlertRule(Base):
    __tablename__ = "watchlist_alert_rules"
    __table_args__ = (
        Index("uq_watchlist_alert_rules_item_type", "watchlist_item_id", "alert_type", unique=True),
        Index("idx_watchlist_alert_rules_watchlist_item_id", "watchlist_item_id"),
        Index("idx_watchlist_alert_rules_enabled", "enabled"),
    )

    id = Column(Integer, primary_key=True, index=True)
    watchlist_item_id = Column(
        Integer,
        ForeignKey("watchlist_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    alert_type = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    threshold_json = Column(JSON)
    channel_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    watchlist_item = relationship("KellyWatchlistItem", back_populates="alert_rules")
