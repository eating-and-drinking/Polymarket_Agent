"""Kelly execution split persistence models."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.core.database import Base


class KellyExecutionAccount(Base):
    __tablename__ = "kelly_execution_accounts"
    __table_args__ = (
        Index(
            "uq_kelly_execution_accounts_provider_account",
            "polymarket_account_id",
            "execution_provider",
            unique=True,
        ),
        Index("idx_kelly_execution_accounts_user_id", "user_id"),
        Index("idx_kelly_execution_accounts_execution_account_id", "execution_account_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    polymarket_account_id = Column(
        Integer,
        ForeignKey("kelly_polymarket_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    wallet_binding_id = Column(
        Integer,
        ForeignKey("kelly_wallet_bindings.id", ondelete="CASCADE"),
        nullable=False,
    )
    execution_provider = Column(String(64), nullable=False)
    execution_region = Column(String(32), nullable=False)
    execution_account_id = Column(String(255))
    account_sync_status = Column(String(64), nullable=False, default="pending")
    account_snapshot = Column(JSON)
    credentials_version = Column(String(64))
    last_synced_at = Column(DateTime(timezone=True))
    last_error_code = Column(String(64))
    last_error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class KellyExecutionCallbackInbox(Base):
    __tablename__ = "kelly_execution_callback_inbox"
    __table_args__ = (
        Index("uq_kelly_execution_callback_inbox_event_id", "event_id", unique=True),
        Index("uq_kelly_execution_callback_inbox_idempotency_key", "idempotency_key", unique=True),
        Index("idx_kelly_execution_callback_inbox_event_type", "event_type"),
        Index("idx_kelly_execution_callback_inbox_execution_task_id", "execution_task_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(255), nullable=False)
    idempotency_key = Column(String(255), nullable=False)
    event_type = Column(String(100), nullable=False)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    kelly_task_id = Column(Integer, ForeignKey("kelly_copy_tasks.id", ondelete="CASCADE"))
    execution_task_id = Column(String(255))
    execution_account_id = Column(String(255))
    auth_valid = Column(Boolean, nullable=False, default=False)
    processed = Column(Boolean, nullable=False, default=False)
    raw_payload = Column(JSON, nullable=False, default=dict)
    error_code = Column(String(64))
    error_message = Column(Text)
    received_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    processed_at = Column(DateTime(timezone=True))
