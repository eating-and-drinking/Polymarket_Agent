"""Executor task models."""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from executor.core.database import Base


class ExecutorTask(Base):
    __tablename__ = "executor_tasks"
    __table_args__ = (
        Index("uq_executor_tasks_execution_task_id", "execution_task_id", unique=True),
        Index("uq_executor_tasks_kelly_task_account", "kelly_task_id", "execution_account_id", unique=True),
        Index("idx_executor_tasks_user_id", "user_id"),
        Index("idx_executor_tasks_execution_status", "execution_status"),
        Index("idx_executor_tasks_execution_account_id", "execution_account_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    kelly_task_id = Column(Integer, nullable=False)
    execution_account_id = Column(String(255), nullable=False)
    execution_task_id = Column(String(255), nullable=False)
    target_type = Column(String(64), nullable=False)
    target_id = Column(String(255), nullable=False)
    task_status = Column(String(64), nullable=False, default="draft")
    execution_status = Column(String(64), nullable=False, default="pending")
    config_snapshot = Column(JSON, nullable=False, default=dict)
    last_event_id = Column(String(255))
    last_event_type = Column(String(100))
    last_event_at = Column(DateTime(timezone=True))
    last_error_code = Column(String(64))
    last_error_message = Column(Text)
    tombstoned_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
