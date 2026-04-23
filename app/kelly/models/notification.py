"""Kelly notification persistence models."""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.sql import func

from app.core.database import Base


class KellyNotification(Base):
    __tablename__ = "kelly_notifications"
    __table_args__ = (
        CheckConstraint(
            "severity in ('info', 'success', 'warning', 'error')",
            name="ck_kelly_notifications_severity",
        ),
        CheckConstraint(
            "read_at is null or is_read = true",
            name="ck_kelly_notifications_read_at",
        ),
        Index("idx_kelly_notifications_user_occurred", "user_id", "occurred_at", "id"),
        Index("idx_kelly_notifications_user_unread", "user_id", "is_read", "occurred_at"),
        Index("idx_kelly_notifications_type", "notification_type"),
        Index("idx_kelly_notifications_source", "source_type", "source_id"),
        Index("idx_kelly_notifications_task_id", "task_id"),
        Index(
            "uq_kelly_notifications_user_dedupe",
            "user_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key is not null"),
        ),
    )

    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("hl_users.id", ondelete="CASCADE"), nullable=False)
    notification_type = Column(String(64), nullable=False)
    severity = Column(String(16), nullable=False, default="info")
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    source_type = Column(String(64), nullable=False)
    source_id = Column(String(255))
    task_id = Column(Integer, ForeignKey("kelly_copy_tasks.id", ondelete="SET NULL"))
    entity_address = Column(String(128))
    market_slug = Column(String(255))
    amount_usdc = Column(Numeric(28, 10))
    metadata_json = Column(JSON, nullable=False, default=dict)
    dedupe_key = Column(String(255))
    is_read = Column(Boolean, nullable=False, default=False)
    read_at = Column(DateTime(timezone=True))
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class KellyNotificationDelivery(Base):
    __tablename__ = "kelly_notification_deliveries"
    __table_args__ = (
        CheckConstraint(
            "channel in ('in_app', 'telegram')",
            name="ck_kelly_notification_deliveries_channel",
        ),
        CheckConstraint(
            "delivery_status in ('pending', 'delivered', 'failed', 'skipped')",
            name="ck_kelly_notification_deliveries_status",
        ),
        Index(
            "uq_kelly_notification_deliveries_notification_channel",
            "notification_id",
            "channel",
            unique=True,
        ),
        Index("idx_kelly_notification_deliveries_notification_id", "notification_id"),
        Index(
            "idx_kelly_notification_deliveries_channel_status",
            "channel",
            "delivery_status",
            "created_at",
        ),
        Index(
            "idx_kelly_notification_deliveries_retry",
            "delivery_status",
            "next_retry_at",
            postgresql_where=text("delivery_status = 'failed'"),
        ),
    )

    id = Column(BigInteger, primary_key=True, index=True)
    notification_id = Column(
        BigInteger,
        ForeignKey("kelly_notifications.id", ondelete="CASCADE"),
        nullable=False,
    )
    channel = Column(String(32), nullable=False)
    delivery_status = Column(String(32), nullable=False, default="pending")
    status_reason = Column(String(64))
    target_snapshot = Column(String(255))
    provider_message_id = Column(String(255))
    attempt_count = Column(Integer, nullable=False, default=0)
    payload_snapshot = Column(JSON, nullable=False, default=dict)
    last_error_code = Column(String(64))
    last_error_message = Column(Text)
    last_attempt_at = Column(DateTime(timezone=True))
    sent_at = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))
    next_retry_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
