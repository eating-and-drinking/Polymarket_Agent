"""Executor callback delivery models."""

from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from executor.core.database import Base


class ExecutorCallbackDelivery(Base):
    __tablename__ = "executor_callback_deliveries"
    __table_args__ = (
        Index("uq_executor_callback_deliveries_event_target", "event_id", "callback_target", unique=True),
        Index("idx_executor_callback_deliveries_status", "delivery_status"),
        Index("idx_executor_callback_deliveries_next_attempt_at", "next_attempt_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(255), nullable=False)
    callback_target = Column(String(255), nullable=False)
    delivery_status = Column(String(64), nullable=False, default="pending")
    attempt_count = Column(Integer, nullable=False, default=0)
    last_attempt_at = Column(DateTime(timezone=True))
    next_attempt_at = Column(DateTime(timezone=True))
    last_http_status = Column(Integer)
    last_error_code = Column(String(64))
    last_error_message = Column(Text)
    request_payload = Column(JSON, nullable=False, default=dict)
    response_payload = Column(JSON)
    delivered_at = Column(DateTime(timezone=True))
    dead_lettered = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
