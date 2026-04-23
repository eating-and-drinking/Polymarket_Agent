"""Kelly portfolio truth-layer models."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String
from sqlalchemy.sql import func

from app.core.database import Base


class KellyTaskPosition(Base):
    __tablename__ = "kelly_task_positions"
    __table_args__ = (
        Index("uq_kelly_task_positions_identity", "task_id", "condition_id", "token_id", "position_status", unique=True),
        Index("idx_kelly_task_positions_task_id", "task_id"),
        Index("idx_kelly_task_positions_user_id", "user_id"),
        Index("idx_kelly_task_positions_status", "position_status"),
        Index("idx_kelly_task_positions_condition_id", "condition_id"),
        Index("idx_kelly_task_positions_last_trade_at", "last_trade_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("kelly_copy_tasks.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    target_type = Column(String(50), nullable=False)
    target_id = Column(String(255), nullable=False)
    market_id = Column(String(100))
    condition_id = Column(String(255))
    token_id = Column(String(255))
    market_title = Column(String)
    market_slug = Column(String)
    event_slug = Column(String)
    category = Column(String(100))
    outcome = Column(String(100))
    side = Column(String(10))
    position_size = Column(Numeric(28, 10), nullable=False, default=0)
    avg_entry_price = Column(Numeric(20, 10))
    last_trade_price = Column(Numeric(20, 10))
    mark_price = Column(Numeric(20, 10))
    cost_basis_usdc = Column(Numeric(28, 10))
    position_value_usdc = Column(Numeric(28, 10))
    unrealized_pnl_usdc = Column(Numeric(28, 10))
    realized_pnl_usdc = Column(Numeric(28, 10))
    opened_at = Column(DateTime(timezone=True))
    last_trade_at = Column(DateTime(timezone=True))
    closed_at = Column(DateTime(timezone=True))
    position_status = Column(String(32), nullable=False, default="open")
    valuation_source = Column(String(32))
    snapshot_payload = Column(JSON)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class KellyPortfolioSnapshot(Base):
    __tablename__ = "kelly_portfolio_snapshots"
    __table_args__ = (
        Index("uq_kelly_portfolio_snapshots_user_captured_at", "user_id", "captured_at", unique=True),
        Index("idx_kelly_portfolio_snapshots_user_id", "user_id"),
        Index("idx_kelly_portfolio_snapshots_captured_at", "captured_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    active_tasks_count = Column(Integer, nullable=False, default=0)
    paused_tasks_count = Column(Integer, nullable=False, default=0)
    stopped_tasks_count = Column(Integer)
    positions_count = Column(Integer)
    allocated_capital_usdc = Column(Numeric(28, 10))
    positions_value_usdc = Column(Numeric(28, 10))
    available_usdc_balance = Column(Numeric(28, 10))
    account_value_usdc = Column(Numeric(28, 10))
    unrealized_pnl_usdc = Column(Numeric(28, 10))
    realized_pnl_usdc = Column(Numeric(28, 10))
    total_pnl_usdc = Column(Numeric(28, 10))
    roi_pct = Column(Numeric(20, 10))
    snapshot_source = Column(String(32))
    snapshot_payload = Column(JSON)
    captured_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
