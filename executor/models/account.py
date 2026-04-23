"""Executor account models."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from executor.core.database import Base


class ExecutorAccount(Base):
    __tablename__ = "executor_accounts"
    __table_args__ = (
        Index("uq_executor_accounts_provider_account", "polymarket_account_id", "execution_provider", unique=True),
        Index("uq_executor_accounts_execution_account_id", "execution_account_id", unique=True),
        Index("idx_executor_accounts_user_id", "user_id"),
        Index("idx_executor_accounts_sync_status", "account_sync_status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    polymarket_account_id = Column(Integer, nullable=False)
    wallet_binding_id = Column(Integer, nullable=False)
    execution_provider = Column(String(64), nullable=False)
    execution_region = Column(String(32), nullable=False)
    execution_account_id = Column(String(255), nullable=False)
    account_sync_status = Column(String(64), nullable=False, default="pending")
    account_snapshot = Column(JSON)
    credentials_version = Column(String(64))
    last_synced_at = Column(DateTime(timezone=True))
    last_error_code = Column(String(64))
    last_error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
