"""Kelly callback inbox and replay handlers for UK execution events."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.execution import KellyExecutionAccount, KellyExecutionCallbackInbox
from app.kelly.models.task import KellyCopyTask, KellyCopyTaskEvent
from app.kelly.services.execution.uk_client import KellyUKExecutionClient
from app.utils.logger import setup_logger


logger = setup_logger(__name__)


class KellyExecutionCallbackService:
    """Persist, dedupe, and project UK execution callbacks into Kelly."""

    _APPENDABLE_EVENT_PREFIXES = ("execution_task.", "copy_trade.")

    def __init__(
        self,
        db: AsyncSession | None = None,
        uk_client: KellyUKExecutionClient | None = None,
        portfolio_truth_service: Any | None = None,
        notification_wallet_service: Any | None = None,
    ):
        self.db = db
        self.uk_client = uk_client or KellyUKExecutionClient()
        self.portfolio_truth_service = portfolio_truth_service
        self.notification_wallet_service = notification_wallet_service

    async def handle_callback(
        self,
        *,
        envelope: dict[str, Any],
        api_key_valid: bool,
        replay_mode: bool = False,
    ) -> dict[str, Any]:
        if not api_key_valid:
            raise ValueError("invalid execution callback api key")

        if self.db is not None:
            return await self._handle_callback(self.db, envelope=envelope, replay_mode=replay_mode)
        async with AsyncSessionLocal() as session:
            return await self._handle_callback(session, envelope=envelope, replay_mode=replay_mode)

    async def replay_task_events(
        self,
        *,
        task: KellyCopyTask | Any,
        after_event_id: str | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        response = await self.uk_client.get_task_events(
            str(task.execution_task_id),
            params={"after_event_id": after_event_id, "cursor": cursor},
        )
        replayed = 0
        for item in response.get("items", []):
            if not isinstance(item, dict):
                continue
            item.setdefault("source", "uk_execution_service")
            item.setdefault("user_id", int(task.user_id))
            item.setdefault("kelly_task_id", int(task.id))
            item.setdefault("execution_task_id", str(task.execution_task_id))
            item.setdefault("execution_account_id", getattr(task, "execution_account_id", None))
            result = await self.handle_callback(envelope=item, api_key_valid=True, replay_mode=True)
            replayed += 0 if result.get("duplicate") else 1
        return {
            "replayed_count": replayed,
            "next_cursor": response.get("next_cursor"),
        }

    async def _handle_callback(
        self,
        session: AsyncSession,
        *,
        envelope: dict[str, Any],
        replay_mode: bool,
    ) -> dict[str, Any]:
        duplicate = await self._find_duplicate_inbox(session, envelope)
        if duplicate is not None:
            await self._retry_truth_refresh_if_needed(session, duplicate, envelope)
            return {
                "accepted": True,
                "duplicate": True,
                "request_id": envelope.get("request_id"),
            }

        inbox = KellyExecutionCallbackInbox(
            event_id=str(envelope["event_id"]),
            idempotency_key=str(envelope["idempotency_key"]),
            event_type=str(envelope["event_type"]),
            user_id=int(envelope["user_id"]),
            kelly_task_id=envelope.get("kelly_task_id"),
            execution_task_id=envelope.get("execution_task_id"),
            execution_account_id=envelope.get("execution_account_id"),
            auth_valid=True,
            processed=False,
            raw_payload=envelope,
            received_at=datetime.now(UTC),
        )
        session.add(inbox)

        task = await self._load_task(session, envelope)
        if task is not None:
            appended_event = None
            await self.apply_execution_status_to_task(session, task, envelope)
            if self._should_append_event(envelope):
                appended_event = await self.append_execution_event(session, task, envelope)
                await self._maybe_add_copy_task_notification(
                    session,
                    task=task,
                    event=appended_event,
                    envelope=envelope,
                )

        await self._apply_account_state(session, envelope)

        inbox.processed = True
        inbox.processed_at = datetime.now(UTC)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return {
                "accepted": True,
                "duplicate": True,
                "request_id": envelope.get("request_id"),
            }

        if task is not None and self.portfolio_truth_service is not None and self._should_refresh_truth(envelope):
            try:
                await self.portfolio_truth_service.rebuild_portfolio_truth_for_user(int(task.user_id))
            except Exception as exc:
                logger.exception("Kelly portfolio truth rebuild failed after callback commit")
                inbox.error_code = "portfolio_truth_refresh_failed"
                inbox.error_message = str(exc)
                try:
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception("Failed to persist callback truth refresh failure metadata")
                self._schedule_truth_refresh_retry(user_id=int(task.user_id), event_id=str(inbox.event_id))

        return {
            "accepted": True,
            "duplicate": False,
            "request_id": envelope.get("request_id"),
            "replay_mode": replay_mode,
        }

    async def _retry_truth_refresh_if_needed(
        self,
        session: AsyncSession,
        inbox: KellyExecutionCallbackInbox | Any,
        envelope: dict[str, Any],
    ) -> None:
        if (
            getattr(inbox, "error_code", None) != "portfolio_truth_refresh_failed"
            or self.portfolio_truth_service is None
            or not self._should_refresh_truth(envelope)
        ):
            return

        task = await self._load_task(session, envelope)
        if task is None:
            return

        try:
            await self.portfolio_truth_service.rebuild_portfolio_truth_for_user(int(task.user_id))
        except Exception:
            logger.exception("Kelly portfolio truth rebuild retry failed on duplicate callback")
            self._schedule_truth_refresh_retry(user_id=int(task.user_id), event_id=str(inbox.event_id))
            return

        inbox.error_code = None
        inbox.error_message = None
        await session.commit()

    def _schedule_truth_refresh_retry(self, *, user_id: int, event_id: str) -> None:
        asyncio.create_task(self._retry_portfolio_truth_refresh(user_id=user_id, event_id=event_id))

    async def _retry_portfolio_truth_refresh(self, *, user_id: int, event_id: str) -> None:
        truth_service = self._portfolio_truth_service_for_retry()
        for delay_seconds in (1.0, 5.0, 15.0):
            try:
                await truth_service.rebuild_portfolio_truth_for_user(user_id)
            except Exception:
                logger.exception("Kelly portfolio truth refresh retry failed")
                await asyncio.sleep(delay_seconds)
                continue
            await self._clear_truth_refresh_error(event_id=event_id)
            return

    def _portfolio_truth_service_for_retry(self) -> Any:
        truth_service = self.portfolio_truth_service
        if truth_service is not None and getattr(truth_service, "db", None) is None:
            return truth_service

        from app.kelly.services.portfolio.truth import KellyPortfolioTruthService

        return KellyPortfolioTruthService()

    async def _clear_truth_refresh_error(self, *, event_id: str) -> None:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(KellyExecutionCallbackInbox).where(KellyExecutionCallbackInbox.event_id == event_id)
            )
            inbox = result.scalar_one_or_none()
            if inbox is None:
                return
            inbox.error_code = None
            inbox.error_message = None
            await session.commit()

    async def apply_execution_status_to_task(
        self,
        session: AsyncSession,
        task: KellyCopyTask,
        envelope: dict[str, Any],
    ) -> None:
        del session
        task.execution_status = str(envelope["event_type"]).split(".", 1)[1]
        task.execution_last_event_id = str(envelope["event_id"])
        task.execution_last_event_type = str(envelope["event_type"])
        task.execution_last_event_at = self._parse_occurred_at(envelope["occurred_at"])

        error = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
        task.execution_last_error_code = error.get("error_code")
        task.execution_last_error_message = error.get("error_message")

        event_type = str(envelope["event_type"])
        if event_type == "execution_task.paused":
            task.task_status = "stopped"
        elif event_type == "execution_task.terminated":
            task.task_status = "stopped"
        elif event_type == "execution_task.error":
            task.task_status = "failed"
        elif event_type == "execution_task.active" and str(task.task_status) != "failed":
            task.task_status = "running"

    async def append_execution_event(
        self,
        session: AsyncSession,
        task: KellyCopyTask,
        envelope: dict[str, Any],
    ) -> KellyCopyTaskEvent:
        event = KellyCopyTaskEvent(
            task_id=int(task.id),
            user_id=int(task.user_id),
            event_type=str(envelope["event_type"]),
            event_status=str(envelope["event_status"]),
            source_system="uk",
            source_event_id=str(envelope["event_id"]),
            dedupe_key=str(envelope["idempotency_key"]),
            occurred_at=self._parse_occurred_at(envelope["occurred_at"]),
            payload=envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {},
        )
        session.add(event)
        return event

    async def _maybe_add_copy_task_notification(
        self,
        session: AsyncSession,
        *,
        task: KellyCopyTask,
        event: KellyCopyTaskEvent,
        envelope: dict[str, Any],
    ) -> None:
        wallet_service = self.notification_wallet_service
        if wallet_service is None:
            from app.kelly.services.wallet.wallet import KellyWalletService

            wallet_service = KellyWalletService(db=session)

        maybe_add = getattr(wallet_service, "_maybe_add_copy_task_notification", None)
        if maybe_add is None:
            return

        await maybe_add(
            session,
            task,
            event=event,
            event_type=str(envelope["event_type"]),
            event_status=str(envelope["event_status"]),
            payload=envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {},
        )

    async def _find_duplicate_inbox(
        self,
        session: AsyncSession,
        envelope: dict[str, Any],
    ) -> KellyExecutionCallbackInbox | None:
        result = await session.execute(
            select(KellyExecutionCallbackInbox).where(
                or_(
                    KellyExecutionCallbackInbox.event_id == str(envelope["event_id"]),
                    KellyExecutionCallbackInbox.idempotency_key == str(envelope["idempotency_key"]),
                )
            )
        )
        return result.scalar_one_or_none()

    async def _load_task(
        self,
        session: AsyncSession,
        envelope: dict[str, Any],
    ) -> KellyCopyTask | None:
        missing_task_allowed = False
        if envelope.get("kelly_task_id") is not None:
            result = await session.execute(
                select(KellyCopyTask).where(KellyCopyTask.id == int(envelope["kelly_task_id"]))
            )
            task = result.scalar_one_or_none()
            if task is not None:
                self._validate_task_identity(task, envelope)
                return task
            if not self._allows_missing_task(envelope):
                raise ValueError("execution callback task identity mismatch")
            missing_task_allowed = True

        if envelope.get("execution_task_id") not in (None, ""):
            result = await session.execute(
                select(KellyCopyTask).where(KellyCopyTask.execution_task_id == str(envelope["execution_task_id"]))
            )
            task = result.scalar_one_or_none()
            if task is not None:
                if missing_task_allowed:
                    raise ValueError("execution callback task identity mismatch")
                self._validate_task_identity(task, envelope)
            return task
        return None

    @staticmethod
    def _allows_missing_task(envelope: dict[str, Any]) -> bool:
        return str(envelope.get("event_type", "")) == "execution_task.terminated"

    @staticmethod
    def _validate_task_identity(task: KellyCopyTask, envelope: dict[str, Any]) -> None:
        if int(task.user_id) != int(envelope["user_id"]):
            raise ValueError("execution callback task identity mismatch")
        if envelope.get("execution_task_id") not in (None, "") and str(task.execution_task_id or "") != str(
            envelope["execution_task_id"]
        ):
            raise ValueError("execution callback task identity mismatch")
        if envelope.get("execution_account_id") not in (None, "") and str(task.execution_account_id or "") != str(
            envelope["execution_account_id"]
        ):
            raise ValueError("execution callback task identity mismatch")

    async def _apply_account_state(self, session: AsyncSession, envelope: dict[str, Any]) -> None:
        if envelope.get("execution_account_id") in (None, ""):
            return
        result = await session.execute(
            select(KellyExecutionAccount).where(
                KellyExecutionAccount.execution_account_id == str(envelope["execution_account_id"])
            )
        )
        account = result.scalar_one_or_none()
        if account is None:
            return
        if int(account.user_id) != int(envelope["user_id"]):
            raise ValueError("execution callback account identity mismatch")

        event_type = str(envelope["event_type"])
        error = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
        if event_type == "execution_account.synced":
            account.account_sync_status = "synced"
        elif event_type == "execution_account.desynced":
            account.account_sync_status = "desynced"
        elif event_type == "execution_account.revoked":
            account.account_sync_status = "revoked"
        account.last_error_code = error.get("error_code")
        account.last_error_message = error.get("error_message")
        account.last_synced_at = self._parse_occurred_at(envelope["occurred_at"])

    @classmethod
    def _should_append_event(cls, envelope: dict[str, Any]) -> bool:
        event_type = str(envelope["event_type"])
        return event_type.startswith(cls._APPENDABLE_EVENT_PREFIXES)

    @staticmethod
    def _should_refresh_truth(envelope: dict[str, Any]) -> bool:
        event_type = str(envelope["event_type"])
        return event_type.startswith("copy_trade.") or event_type.startswith("execution_task.")

    @staticmethod
    def _parse_occurred_at(value: Any) -> datetime:
        if isinstance(value, datetime):
            return value
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
