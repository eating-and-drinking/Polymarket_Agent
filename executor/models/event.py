"""Executor event models."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String
from sqlalchemy.sql import func

from executor.core.database import Base


class ExecutorEvent(Base):
    __tablename__ = "executor_events"
    __table_args__ = (
        Index("uq_executor_events_event_id", "event_id", unique=True),
        Index("uq_executor_events_idempotency_key", "idempotency_key", unique=True),
        Index("idx_executor_events_execution_task_id", "execution_task_id"),
        Index("idx_executor_events_event_type", "event_type"),
        Index("idx_executor_events_occurred_at", "occurred_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(255), nullable=False)
    idempotency_key = Column(String(255), nullable=False)
    user_id = Column(Integer, nullable=False)
    kelly_task_id = Column(Integer)
    execution_account_id = Column(String(255))
    execution_task_id = Column(String(255), nullable=False)
    event_type = Column(String(100), nullable=False)
    event_status = Column(String(64), nullable=False)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    error = Column(JSON)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
