"""Kelly notification service."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.notification import KellyNotification, KellyNotificationDelivery
from app.kelly.models.wallet import KellyNotificationPreference, KellyTelegramBinding
from app.kelly.services.notification.dispatch import KellyTelegramDispatchService
from app.kelly.services.notification.errors import sanitize_delivery_error_message


class KellyNotificationService:
    """Expose inbox-style notification views backed by Kelly notification tables."""

    def __init__(
        self,
        db: AsyncSession | None = None,
        telegram_dispatch_service: KellyTelegramDispatchService | None = None,
    ):
        self.db = db
        self.telegram_dispatch_service = telegram_dispatch_service

    async def get_notification_summary_view(self, user_id: int, *, limit: int = 5) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_notification_summary_view(self.db, user_id, limit=limit)
        async with AsyncSessionLocal() as session:
            return await self._get_notification_summary_view(session, user_id, limit=limit)

    async def get_notifications_view(
        self,
        user_id: int,
        *,
        page: int = 1,
        page_size: int = 20,
        notification_type: str | None = None,
        severity: str | None = None,
        is_read: bool | None = None,
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_notifications_view(
                self.db,
                user_id,
                page=page,
                page_size=page_size,
                notification_type=notification_type,
                severity=severity,
                is_read=is_read,
            )
        async with AsyncSessionLocal() as session:
            return await self._get_notifications_view(
                session,
                user_id,
                page=page,
                page_size=page_size,
                notification_type=notification_type,
                severity=severity,
                is_read=is_read,
            )

    async def mark_notification_read(
        self,
        user_id: int,
        notification_id: int,
        *,
        is_read: bool = True,
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._mark_notification_read(self.db, user_id, notification_id, is_read=is_read)
        async with AsyncSessionLocal() as session:
            return await self._mark_notification_read(session, user_id, notification_id, is_read=is_read)

    async def mark_all_notifications_read(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._mark_all_notifications_read(self.db, user_id)
        async with AsyncSessionLocal() as session:
            return await self._mark_all_notifications_read(session, user_id)

    async def dispatch_pending_telegram_deliveries(self, *, limit: int = 20) -> dict[str, Any]:
        if self.db is not None:
            return await self._dispatch_telegram_deliveries(self.db, status="pending", limit=limit)
        async with AsyncSessionLocal() as session:
            return await self._dispatch_telegram_deliveries(session, status="pending", limit=limit)

    async def retry_failed_telegram_deliveries(self, *, limit: int = 20) -> dict[str, Any]:
        if self.db is not None:
            return await self._dispatch_telegram_deliveries(self.db, status="failed", limit=limit)
        async with AsyncSessionLocal() as session:
            return await self._dispatch_telegram_deliveries(session, status="failed", limit=limit)

    async def _get_notification_summary_view(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        limit: int,
    ) -> dict[str, Any]:
        if not await self._notifications_table_available(session):
            return {"unread_count": 0, "recent": []}

        unread_count = await session.scalar(
            select(func.count(KellyNotification.id)).where(
                KellyNotification.user_id == user_id,
                KellyNotification.is_read.is_(False),
            )
        )
        recent_result = await session.execute(
            select(KellyNotification)
            .where(KellyNotification.user_id == user_id)
            .order_by(KellyNotification.occurred_at.desc(), KellyNotification.id.desc())
            .limit(limit)
        )
        recent = [self._build_notification_item(item) for item in recent_result.scalars().all()]
        return {
            "unread_count": int(unread_count or 0),
            "recent": recent,
        }

    async def _get_notifications_view(
        self,
        session: AsyncSession,
        user_id: int,
        *,
        page: int,
        page_size: int,
        notification_type: str | None,
        severity: str | None,
        is_read: bool | None,
    ) -> dict[str, Any]:
        if not await self._notifications_table_available(session):
            return {
                "pagination": {"page": page, "page_size": page_size, "total": 0},
                "items": [],
            }

        filters = [KellyNotification.user_id == user_id]
        if notification_type:
            filters.append(KellyNotification.notification_type == notification_type)
        if severity:
            filters.append(KellyNotification.severity == severity)
        if is_read is not None:
            filters.append(KellyNotification.is_read.is_(is_read))

        total = await session.scalar(select(func.count(KellyNotification.id)).where(*filters))
        result = await session.execute(
            select(KellyNotification)
            .where(*filters)
            .order_by(KellyNotification.occurred_at.desc(), KellyNotification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = [self._build_notification_item(item) for item in result.scalars().all()]
        return {
            "pagination": {"page": page, "page_size": page_size, "total": int(total or 0)},
            "items": items,
        }

    async def _mark_notification_read(
        self,
        session: AsyncSession,
        user_id: int,
        notification_id: int,
        *,
        is_read: bool,
    ) -> dict[str, Any]:
        if not await self._notifications_table_available(session):
            raise ValueError("notification not found")

        notification = await session.scalar(
            select(KellyNotification).where(
                KellyNotification.id == notification_id,
                KellyNotification.user_id == user_id,
            )
        )
        if notification is None:
            raise ValueError("notification not found")

        notification.is_read = is_read
        notification.read_at = datetime.now(UTC) if is_read else None
        notification.updated_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(notification)

        return {
            "id": int(notification.id),
            "is_read": bool(notification.is_read),
            "read_at": notification.read_at,
        }

    async def _mark_all_notifications_read(self, session: AsyncSession, user_id: int) -> dict[str, Any]:
        if not await self._notifications_table_available(session):
            return {"updated_count": 0}

        now = datetime.now(UTC)
        result = await session.execute(
            update(KellyNotification)
            .where(
                KellyNotification.user_id == user_id,
                KellyNotification.is_read.is_(False),
            )
            .values(
                is_read=True,
                read_at=now,
                updated_at=now,
            )
        )
        await session.commit()
        return {"updated_count": int(result.rowcount or 0)}

    async def _dispatch_telegram_deliveries(
        self,
        session: AsyncSession,
        *,
        status: str,
        limit: int,
    ) -> dict[str, Any]:
        pairs = await self._list_telegram_delivery_pairs(session, status=status, limit=limit)
        processed = 0
        delivered = 0
        failed = 0
        for notification, delivery in pairs:
            processed += 1
            dispatchable = await self._refresh_telegram_delivery_eligibility(
                session,
                notification,
                delivery,
            )
            if not dispatchable:
                continue
            ok = await self._dispatch_telegram_delivery_pair(notification, delivery)
            if ok:
                delivered += 1
            else:
                failed += 1
        if processed:
            await session.commit()
        return {"processed": processed, "delivered": delivered, "failed": failed}

    async def _list_telegram_delivery_pairs(
        self,
        session: AsyncSession,
        *,
        status: str,
        limit: int,
    ) -> list[tuple[KellyNotification, KellyNotificationDelivery]]:
        if not await self._notifications_table_available(session):
            return []
        filters = [
            KellyNotificationDelivery.channel == "telegram",
            KellyNotificationDelivery.delivery_status == status,
        ]
        if status == "failed":
            filters.append(
                or_(
                    KellyNotificationDelivery.next_retry_at.is_(None),
                    KellyNotificationDelivery.next_retry_at <= datetime.now(UTC),
                )
            )
        result = await session.execute(
            select(KellyNotification, KellyNotificationDelivery)
            .join(
                KellyNotificationDelivery,
                KellyNotificationDelivery.notification_id == KellyNotification.id,
            )
            .where(*filters)
            .order_by(KellyNotificationDelivery.created_at.asc(), KellyNotificationDelivery.id.asc())
            .limit(limit)
        )
        return list(result.all())

    async def _refresh_telegram_delivery_eligibility(
        self,
        session: AsyncSession,
        notification: KellyNotification | Any,
        delivery: KellyNotificationDelivery | Any,
    ) -> bool:
        if str(delivery.channel) != "telegram":
            return False

        prefs = await self._get_notification_preferences_for_delivery(session, int(notification.user_id))
        binding = await self._get_telegram_binding(session, int(notification.user_id))
        current_target = None if binding is None else str(getattr(binding, "telegram_chat_id", "") or "")

        if binding is None or not current_target:
            self._mark_delivery_skipped(delivery, reason="telegram_unbound", target_snapshot=None)
            return False

        pref_key = self._telegram_preference_key(str(notification.notification_type))
        if pref_key is not None and not bool(getattr(prefs, pref_key, True)):
            self._mark_delivery_skipped(
                delivery,
                reason="preference_disabled",
                target_snapshot=current_target,
            )
            return False

        if self._is_quiet_hours_active(prefs):
            self._mark_delivery_skipped(
                delivery,
                reason="quiet_hours",
                target_snapshot=current_target,
            )
            return False

        delivery.target_snapshot = current_target
        return True

    async def _dispatch_telegram_delivery_pair(
        self,
        notification: KellyNotification | Any,
        delivery: KellyNotificationDelivery | Any,
    ) -> bool:
        dispatcher = self.telegram_dispatch_service or KellyTelegramDispatchService()
        try:
            result = await dispatcher.send_notification(notification, delivery)
        except Exception as exc:
            now = datetime.now(UTC)
            delivery.delivery_status = "failed"
            delivery.status_reason = "provider_error"
            delivery.attempt_count = int(getattr(delivery, "attempt_count", 0) or 0) + 1
            delivery.last_attempt_at = now
            delivery.last_error_code = self._delivery_error_code(exc)
            delivery.last_error_message = sanitize_delivery_error_message(exc)
            delivery.next_retry_at = self._next_retry_at(now, int(delivery.attempt_count))
            return False

        now = datetime.now(UTC)
        delivery.delivery_status = "delivered"
        delivery.status_reason = None
        delivery.attempt_count = int(getattr(delivery, "attempt_count", 0) or 0) + 1
        delivery.provider_message_id = str(result.get("provider_message_id"))
        delivery.last_attempt_at = now
        delivery.sent_at = now
        delivery.delivered_at = now
        delivery.next_retry_at = None
        delivery.last_error_code = None
        delivery.last_error_message = None
        return True

    async def _notifications_table_available(self, session: AsyncSession) -> bool:
        result = await session.execute(
            text("select to_regclass('kelly_notifications') is not null")
        )
        return bool(result.scalar())

    async def _get_notification_preferences_for_delivery(
        self,
        session: AsyncSession,
        user_id: int,
    ) -> Any:
        result = await session.execute(
            select(KellyNotificationPreference).where(KellyNotificationPreference.user_id == user_id)
        )
        prefs = result.scalar_one_or_none()
        if prefs is not None:
            return prefs

        return type(
            "KellyNotificationPreferenceDefaults",
            (),
            {
                "user_id": user_id,
                "trade_alerts": True,
                "risk_alerts": True,
                "market_updates": False,
                "session_summaries": False,
                "quiet_hours_from": "22:00",
                "quiet_hours_to": "08:00",
                "rate_limit": "5/min",
            },
        )()

    async def _get_telegram_binding(
        self,
        session: AsyncSession,
        user_id: int,
    ) -> KellyTelegramBinding | None:
        result = await session.execute(
            select(KellyTelegramBinding).where(KellyTelegramBinding.user_id == user_id)
        )
        return result.scalar_one_or_none()

    def _build_notification_item(self, item: KellyNotification) -> dict[str, Any]:
        metadata = item.metadata_json if isinstance(item.metadata_json, dict) else {}
        return {
            "id": int(item.id),
            "type": str(item.notification_type),
            "severity": str(item.severity),
            "title": str(item.title),
            "message": str(item.message),
            "is_read": bool(item.is_read),
            "read_at": item.read_at,
            "occurred_at": item.occurred_at,
            "created_at": item.created_at,
            "source_type": str(item.source_type),
            "source_id": None if item.source_id is None else str(item.source_id),
            "task_id": None if item.task_id is None else int(item.task_id),
            "entity_address": None if item.entity_address is None else str(item.entity_address),
            "market_slug": None if item.market_slug is None else str(item.market_slug),
            "amount_usdc": self._optional_float(item.amount_usdc),
            "metadata": metadata,
        }

    @staticmethod
    def _optional_float(value: Decimal | float | int | None) -> float | None:
        if value is None:
            return None
        return float(value)

    @staticmethod
    def _delivery_error_code(exc: Exception) -> str:
        if isinstance(exc, ValueError):
            return "invalid_request"
        return "provider_error"

    @staticmethod
    def _mark_delivery_skipped(
        delivery: KellyNotificationDelivery | Any,
        *,
        reason: str,
        target_snapshot: str | None,
    ) -> None:
        delivery.delivery_status = "skipped"
        delivery.status_reason = reason
        delivery.target_snapshot = target_snapshot
        delivery.next_retry_at = None
        delivery.last_error_code = None
        delivery.last_error_message = None

    @staticmethod
    def _next_retry_at(base_time: datetime, attempt_count: int) -> datetime:
        return base_time + timedelta(seconds=min(300, 60 * max(1, attempt_count)))

    @staticmethod
    def _telegram_preference_key(notification_type: str) -> str | None:
        if notification_type.startswith("risk."):
            return "risk_alerts"
        if notification_type.startswith("watchlist.") or notification_type.startswith("portfolio."):
            return "trade_alerts"
        if notification_type in {"system.trade_ready", "system.deposit_detected"}:
            return "market_updates"
        if notification_type.startswith("system."):
            return "trade_alerts"
        return None

    @staticmethod
    def _parse_hhmm(value: str | None) -> time | None:
        if not value or ":" not in value:
            return None
        try:
            hour_text, minute_text = value.split(":", 1)
            return time(hour=int(hour_text), minute=int(minute_text))
        except (TypeError, ValueError):
            return None

    def _is_quiet_hours_active(self, prefs: Any) -> bool:
        start = self._parse_hhmm(getattr(prefs, "quiet_hours_from", None))
        end = self._parse_hhmm(getattr(prefs, "quiet_hours_to", None))
        if start is None or end is None:
            return False

        now_value = datetime.now(UTC).time().replace(second=0, microsecond=0)
        if start == end:
            return False
        if start < end:
            return start <= now_value < end
        return now_value >= start or now_value < end
