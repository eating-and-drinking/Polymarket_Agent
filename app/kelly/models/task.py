"""Kelly copy task models."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.core.database import Base


class KellyCopyTask(Base):
    __tablename__ = "kelly_copy_tasks"
    __table_args__ = (
        Index("idx_kelly_copy_tasks_user_id", "user_id"),
        Index("idx_kelly_copy_tasks_execution_task_id", "execution_task_id"),
        Index("idx_kelly_copy_tasks_execution_status", "execution_status"),
        Index("idx_kelly_copy_tasks_execution_account_id", "execution_account_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    target_type = Column(String(50), nullable=False)
    target_id = Column(String(255), nullable=False)
    task_status = Column(String(50), nullable=False, default="draft")
    execution_provider = Column(String(64), nullable=False, default="local")
    execution_region = Column(String(32))
    execution_account_id = Column(String(255))
    execution_task_id = Column(String(255))
    execution_status = Column(String(64))
    execution_status_reason = Column(String(64))
    execution_last_event_id = Column(String(255))
    execution_last_event_type = Column(String(100))
    execution_last_event_at = Column(DateTime(timezone=True))
    execution_last_synced_at = Column(DateTime(timezone=True))
    execution_last_error_code = Column(String(64))
    execution_last_error_message = Column(Text)
    config_snapshot = Column(JSON, nullable=False, default=dict)
    config_source = Column(String(50), nullable=False, default="user_default")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KellyCopyTaskEvent(Base):
    __tablename__ = "kelly_copy_task_events"
    __table_args__ = (
        Index("idx_kelly_copy_task_events_task_id", "task_id"),
        Index("idx_kelly_copy_task_events_user_id", "user_id"),
        Index("idx_kelly_copy_task_events_source_event_id", "source_event_id"),
        Index("idx_kelly_copy_task_events_dedupe_key", "dedupe_key"),
        Index("idx_kelly_copy_task_events_occurred_at", "occurred_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("kelly_copy_tasks.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(100), nullable=False)
    event_status = Column(String(50), nullable=False)
    source_system = Column(String(32))
    source_event_id = Column(String(255))
    dedupe_key = Column(String(255))
    occurred_at = Column(DateTime(timezone=True))
    payload = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
