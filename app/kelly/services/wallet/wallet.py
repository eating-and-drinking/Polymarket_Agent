"""Kelly wallet binding service for Task 3 onboarding flow."""

from __future__ import annotations

from datetime import UTC, datetime, time
from datetime import timedelta
import csv
import hashlib
from inspect import isawaitable
import io
from decimal import Decimal
import re
from secrets import token_urlsafe
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.errors import KellyCopyTaskNotFoundError, KellyCopyTaskTransitionError
from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFrontendStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
    KellyWalletStatus,
)
from app.kelly.models.wallet import (
    KellyOnboardingEvent,
    KellyPolymarketAccount,
    KellyNotificationPreference,
    KellyTelegramBinding,
    KellyTelegramBindToken,
    KellyUserSettings,
    KellyWalletBinding,
)
from app.kelly.models.notification import KellyNotification, KellyNotificationDelivery
from app.kelly.models.strategy import KellyCopyConfig
from app.kelly.models.task import KellyCopyTask, KellyCopyTaskEvent
from app.kelly.services.execution.account_sync import KellyExecutionAccountResolver
from app.kelly.services.execution.commands import KellyExecutionCommandService
from app.kelly.services.execution.task_sync import KellyExecutionTaskSyncService
from app.kelly.services.notification.dispatch import KellyTelegramDispatchService
from app.kelly.services.notification.errors import sanitize_delivery_error_message
from app.kelly.services.wallet.custody import PolymarketCustodyService
from app.services.privy.wallet_service import PrivyWalletService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class KellyWalletService:
    """Coordinates Kelly-local wallet binding while hiding Privy specifics."""

    DOMAIN = "kelly"
    PURPOSE = "polymarket_trading"
    WALLET_PROVIDER = "privy"
    WALLET_KIND = "embedded_evm"
    CHAIN_TYPE = "ethereum"
    DEFAULT_CHAIN_ID = 1
    DEFAULT_TELEGRAM_BIND_TTL_MINUTES = 10
    COPY_TASK_API_TRANSITIONS: dict[str, set[str]] = {
        "draft": {"running"},
        "running": {"stopped"},
        "stopped": {"running"},
        "failed": {"running"},
        "completed": set(),
    }
    COPY_TASK_LIFECYCLE_EVENTS: dict[str, str] = {
        "copy_task.started": "running",
        "copy_task.stopped": "stopped",
        "copy_task.completed": "completed",
        "copy_task.failed": "failed",
    }

    def __init__(
        self,
        db: AsyncSession | None = None,
        privy_wallet_service: PrivyWalletService | None = None,
        custody_service: PolymarketCustodyService | None = None,
        runtime_service: Any | None = None,
        portfolio_truth_service: Any | None = None,
        notification_dispatch_service: KellyTelegramDispatchService | None = None,
        task_sync_service: KellyExecutionTaskSyncService | None = None,
        execution_account_resolver: KellyExecutionAccountResolver | None = None,
        execution_command_service: KellyExecutionCommandService | None = None,
    ):
        self.db = db
        self.privy_wallet_service = privy_wallet_service or PrivyWalletService()
        self.custody_service = custody_service or PolymarketCustodyService()
        self.runtime_service = runtime_service
        self.portfolio_truth_service = portfolio_truth_service
        self.notification_dispatch_service = notification_dispatch_service
        self.task_sync_service = task_sync_service
        self.execution_account_resolver = execution_account_resolver
        self.execution_command_service = execution_command_service

    @staticmethod
    def _copy_task_event_sort_timestamp():
        return func.coalesce(KellyCopyTaskEvent.occurred_at, KellyCopyTaskEvent.created_at)

    async def ensure_wallet_binding(self, user_id: int) -> KellyWalletBinding:
        """Return the active Kelly wallet binding, creating it once per user/purpose."""
        if self.db is not None:
            return await self._ensure_wallet_binding(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._ensure_wallet_binding(session, user_id)

    async def get_wallet_view(self, user_id: int) -> dict[str, Any]:
        """Project the current Kelly wallet binding for the read-only API."""
        if self.db is not None:
            binding = await self._get_active_binding(self.db, user_id)
            return self._build_wallet_view(binding)

        async with AsyncSessionLocal() as session:
            binding = await self._get_active_binding(session, user_id)
            return self._build_wallet_view(binding)

    async def get_wallet_list_view(self, user_id: int) -> dict[str, Any]:
        """Project the current user's Kelly wallet bindings into a list view."""
        if self.db is not None:
            bindings = await self._get_wallet_bindings(self.db, user_id)
            accounts = await self._get_polymarket_accounts(self.db, user_id)
            return self._build_wallet_list_view(bindings, accounts)

        async with AsyncSessionLocal() as session:
            bindings = await self._get_wallet_bindings(session, user_id)
            accounts = await self._get_polymarket_accounts(session, user_id)
            return self._build_wallet_list_view(bindings, accounts)

    async def activate_wallet_binding(self, user_id: int, binding_id: int) -> dict[str, object]:
        """Switch the user's active Kelly wallet and return the refreshed asset view."""
        if self.db is not None:
            return await self._activate_wallet_binding(self.db, user_id, binding_id)

        async with AsyncSessionLocal() as session:
            return await self._activate_wallet_binding(session, user_id, binding_id)

    async def get_general_settings_view(self, user_id: int) -> dict[str, Any]:
        """Return the current user's Kelly general settings."""
        if self.db is not None:
            settings = await self._get_or_create_general_settings(self.db, user_id)
            return self._build_general_settings_view(settings)

        async with AsyncSessionLocal() as session:
            settings = await self._get_or_create_general_settings(session, user_id)
            return self._build_general_settings_view(settings)

    async def update_general_settings(
        self,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Update the current user's Kelly general settings."""
        if self.db is not None:
            return await self._update_general_settings(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._update_general_settings(session, user_id, payload)

    async def get_history_view(
        self,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
        limit: int = 50,
    ) -> dict[str, Any]:
        """Return the Kelly history feed for the current user."""
        if self.db is not None:
            return await self._get_history_view(
                self.db,
                user_id,
                event_type=event_type,
                status=status,
                wallet_binding_id=wallet_binding_id,
                date_range=date_range,
                limit=limit,
            )

        async with AsyncSessionLocal() as session:
            return await self._get_history_view(
                session,
                user_id,
                event_type=event_type,
                status=status,
                wallet_binding_id=wallet_binding_id,
                date_range=date_range,
                limit=limit,
            )

    async def get_history_summary_view(self, user_id: int) -> dict[str, Any]:
        """Return summary metrics for Kelly history."""
        if self.db is not None:
            return await self._get_history_summary_view(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._get_history_summary_view(session, user_id)

    async def export_history_csv(
        self,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
    ) -> str:
        """Export the Kelly transaction history rows as a CSV document."""
        if self.db is not None:
            return await self._export_history_csv(
                self.db,
                user_id,
                event_type=event_type,
                status=status,
                wallet_binding_id=wallet_binding_id,
                date_range=date_range,
            )

        async with AsyncSessionLocal() as session:
            return await self._export_history_csv(
                session,
                user_id,
                event_type=event_type,
                status=status,
                wallet_binding_id=wallet_binding_id,
                date_range=date_range,
            )

    async def get_copy_config_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            config = await self._get_or_create_copy_config(self.db, user_id)
            return self._build_copy_config_view(config)

        async with AsyncSessionLocal() as session:
            config = await self._get_or_create_copy_config(session, user_id)
            return self._build_copy_config_view(config)

    async def update_copy_config(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._update_copy_config(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._update_copy_config(session, user_id, payload)

    async def get_copy_runtime_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_copy_runtime_view(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._get_copy_runtime_view(session, user_id)

    async def get_copy_config_recommendation_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            config = await self._get_or_create_copy_config(self.db, user_id)
            return self._build_copy_config_recommendation_view(config)

        async with AsyncSessionLocal() as session:
            config = await self._get_or_create_copy_config(session, user_id)
            return self._build_copy_config_recommendation_view(config)

    async def create_copy_task(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._create_copy_task(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._create_copy_task(session, user_id, payload)

    async def get_copy_task_events_view(self, user_id: int, task_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._get_copy_task_events_view(self.db, user_id, task_id)

        async with AsyncSessionLocal() as session:
            return await self._get_copy_task_events_view(session, user_id, task_id)

    async def start_copy_task(self, user_id: int, task_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._start_copy_task_with_session(self.db, user_id, task_id)

        async with AsyncSessionLocal() as session:
            return await self._start_copy_task_with_session(session, user_id, task_id)

    async def stop_copy_task(self, user_id: int, task_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._stop_copy_task_with_session(self.db, user_id, task_id)

        async with AsyncSessionLocal() as session:
            return await self._stop_copy_task_with_session(session, user_id, task_id)

    async def submit_copy_task_order(self, user_id: int, task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._submit_copy_task_order(self.db, user_id, task_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._submit_copy_task_order(session, user_id, task_id, payload)

    async def record_copy_task_event(
        self,
        task_id: int,
        *,
        event_type: str,
        event_status: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.db is not None:
            return await self._record_copy_task_event(
                self.db,
                task_id,
                event_type=event_type,
                event_status=event_status,
                payload=payload,
            )

        async with AsyncSessionLocal() as session:
            return await self._record_copy_task_event(
                session,
                task_id,
                event_type=event_type,
                event_status=event_status,
                payload=payload,
            )

    async def get_telegram_binding_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            binding = await self._get_telegram_binding(self.db, user_id)
            return self._build_telegram_binding_view(binding)

        async with AsyncSessionLocal() as session:
            binding = await self._get_telegram_binding(session, user_id)
            return self._build_telegram_binding_view(binding)

    async def start_telegram_binding(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._start_telegram_binding(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._start_telegram_binding(session, user_id, payload)

    async def confirm_telegram_binding(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._confirm_telegram_binding(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._confirm_telegram_binding(session, user_id, payload)

    async def delete_telegram_binding(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            return await self._delete_telegram_binding(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._delete_telegram_binding(session, user_id)

    async def get_telegram_preferences_view(self, user_id: int) -> dict[str, Any]:
        if self.db is not None:
            prefs = await self._get_or_create_notification_preferences(self.db, user_id)
            return self._build_telegram_preferences_view(prefs)

        async with AsyncSessionLocal() as session:
            prefs = await self._get_or_create_notification_preferences(session, user_id)
            return self._build_telegram_preferences_view(prefs)

    async def update_telegram_preferences(self, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if self.db is not None:
            return await self._update_telegram_preferences(self.db, user_id, payload)

        async with AsyncSessionLocal() as session:
            return await self._update_telegram_preferences(session, user_id, payload)

    async def initialize_polymarket_account(self, user_id: int) -> KellyPolymarketAccount:
        """Create the Kelly Polymarket projection once, reusing the Task 3 wallet seam."""
        if self.db is not None:
            return await self._initialize_polymarket_account(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._initialize_polymarket_account(session, user_id)

    async def refresh_readiness(self, polymarket_account_id: int) -> KellyPolymarketAccount:
        """Refresh deposit detection and trade readiness for one existing account."""
        if self.db is not None:
            return await self._refresh_readiness(self.db, polymarket_account_id)

        async with AsyncSessionLocal() as session:
            return await self._refresh_readiness(session, polymarket_account_id)

    async def request_approval(self, polymarket_account_id: int) -> KellyPolymarketAccount:
        """Execute the narrow approval-only write path, then re-read readiness."""
        if self.db is not None:
            return await self._request_approval(self.db, polymarket_account_id)

        async with AsyncSessionLocal() as session:
            return await self._request_approval(session, polymarket_account_id)

    async def request_approval_for_user(self, user_id: int) -> dict[str, object]:
        """Trigger approval for the current user's latest Kelly Polymarket account."""
        if self.db is not None:
            return await self._request_approval_for_user(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._request_approval_for_user(session, user_id)

    async def request_activate_funds_for_user(self, user_id: int) -> dict[str, object]:
        """Trigger the controlled activate-funds path for the current user's latest account."""
        if self.db is not None:
            return await self._request_activate_funds_for_user(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._request_activate_funds_for_user(session, user_id)

    async def request_withdrawal_for_user(
        self,
        user_id: int,
        *,
        destination_address: str,
        amount_usdc: float,
    ) -> dict[str, object]:
        """Transfer USDC out from the user's Kelly safe."""
        if self.db is not None:
            return await self._request_withdrawal_for_user(
                self.db,
                user_id,
                destination_address=destination_address,
                amount_usdc=amount_usdc,
            )

        async with AsyncSessionLocal() as session:
            return await self._request_withdrawal_for_user(
                session,
                user_id,
                destination_address=destination_address,
                amount_usdc=amount_usdc,
            )

    async def refresh_execution_authorization_for_user(self, user_id: int) -> dict[str, object]:
        """Refresh Kelly execution authorization state from Privy Session Signer status."""
        if self.db is not None:
            return await self._refresh_execution_authorization_for_user(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._refresh_execution_authorization_for_user(session, user_id)

    async def get_session_signer_request_for_user(self, user_id: int) -> dict[str, object]:
        """Return backend-generated addSessionSigners payload for the user's Kelly wallet."""
        if self.db is not None:
            return await self._get_session_signer_request_for_user(self.db, user_id)

        async with AsyncSessionLocal() as session:
            return await self._get_session_signer_request_for_user(session, user_id)

    async def preview_order_signature(
        self,
        polymarket_account_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, object]:
        """Build a local signed-order preview without posting a real order."""
        if self.db is not None:
            return await self._preview_order_signature(
                self.db,
                polymarket_account_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

        async with AsyncSessionLocal() as session:
            return await self._preview_order_signature(
                session,
                polymarket_account_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

    async def execute_order(
        self,
        polymarket_account_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, Any]:
        """Submit a real Polymarket order for the specified Kelly account."""
        if self.db is not None:
            return await self._execute_order(
                self.db,
                polymarket_account_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

        async with AsyncSessionLocal() as session:
            return await self._execute_order(
                session,
                polymarket_account_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

    async def preview_order_signature_for_user(
        self,
        user_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, object]:
        """Build a local signed-order preview for the user's latest Kelly Polymarket account."""
        if self.db is not None:
            return await self._preview_order_signature_for_user(
                self.db,
                user_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

        async with AsyncSessionLocal() as session:
            return await self._preview_order_signature_for_user(
                session,
                user_id,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )

    async def get_onboarding_view(self, user_id: int) -> dict[str, object]:
        if self.db is not None:
            binding = await self._get_active_binding(self.db, user_id)
            account = await self._get_polymarket_account(self.db, user_id)
            return self._build_onboarding_view(binding, account)

        async with AsyncSessionLocal() as session:
            binding = await self._get_active_binding(session, user_id)
            account = await self._get_polymarket_account(session, user_id)
            return self._build_onboarding_view(binding, account)

    async def get_assets_view(self, user_id: int) -> dict[str, object]:
        if self.db is not None:
            bindings = await self._get_wallet_bindings(self.db, user_id)
            binding = next((item for item in bindings if item.is_active), None)
            accounts = await self._get_polymarket_accounts(self.db, user_id)
            account = None if binding is None else accounts.get(int(binding.id))
            return await self._build_assets_view(bindings, binding, account, accounts)

        async with AsyncSessionLocal() as session:
            bindings = await self._get_wallet_bindings(session, user_id)
            binding = next((item for item in bindings if item.is_active), None)
            accounts = await self._get_polymarket_accounts(session, user_id)
            account = None if binding is None else accounts.get(int(binding.id))
            return await self._build_assets_view(bindings, binding, account, accounts)

    async def _ensure_wallet_binding(self, db: AsyncSession, user_id: int) -> KellyWalletBinding:
        binding = await self._get_active_binding(db, user_id)
        if binding is not None:
            return binding

        try:
            created_wallet = await self._create_privy_wallet(user_id)
        except Exception:
            await self._save_failed_binding(db, user_id)
            raise

        return await self._save_binding(db, user_id, created_wallet)

    async def _get_active_binding(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyWalletBinding | None:
        result = await db.execute(
            select(KellyWalletBinding)
            .where(
                KellyWalletBinding.user_id == user_id,
                KellyWalletBinding.domain == self.DOMAIN,
                KellyWalletBinding.purpose == self.PURPOSE,
                KellyWalletBinding.is_active.is_(True),
            )
            .order_by(KellyWalletBinding.id.desc())
        )
        return result.scalar_one_or_none()

    async def _get_latest_inactive_binding(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyWalletBinding | None:
        result = await db.execute(
            select(KellyWalletBinding)
            .where(
                KellyWalletBinding.user_id == user_id,
                KellyWalletBinding.domain == self.DOMAIN,
                KellyWalletBinding.purpose == self.PURPOSE,
                KellyWalletBinding.is_active.is_(False),
            )
            .order_by(KellyWalletBinding.id.desc())
        )
        return result.scalar_one_or_none()

    async def _get_wallet_bindings(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> list[KellyWalletBinding]:
        result = await db.execute(
            select(KellyWalletBinding)
            .where(
                KellyWalletBinding.user_id == user_id,
                KellyWalletBinding.domain == self.DOMAIN,
                KellyWalletBinding.purpose == self.PURPOSE,
            )
            .order_by(KellyWalletBinding.is_active.desc(), KellyWalletBinding.id.desc())
        )
        return list(result.scalars().all())

    async def _activate_wallet_binding(
        self,
        db: AsyncSession,
        user_id: int,
        binding_id: int,
    ) -> dict[str, object]:
        bindings = await self._get_wallet_bindings(db, user_id)
        target = next((binding for binding in bindings if int(binding.id) == binding_id), None)
        if target is None:
            raise ValueError(f"Kelly wallet binding {binding_id} not found")

        for binding in bindings:
            binding.is_active = int(binding.id) == binding_id

        await db.commit()

        accounts = await self._get_polymarket_accounts(db, user_id)
        account = accounts.get(binding_id)
        return await self._build_assets_view(bindings, target, account, accounts)

    async def _get_or_create_general_settings(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyUserSettings:
        result = await db.execute(
            select(KellyUserSettings).where(KellyUserSettings.user_id == user_id)
        )
        settings = result.scalar_one_or_none()
        if settings is not None:
            return settings

        settings = KellyUserSettings(user_id=user_id)
        db.add(settings)
        await db.commit()
        await db.refresh(settings)
        return settings

    async def _get_or_create_copy_config(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyCopyConfig:
        result = await db.execute(
            select(KellyCopyConfig).where(KellyCopyConfig.user_id == user_id)
        )
        config = result.scalar_one_or_none()
        if config is not None:
            return config

        config = KellyCopyConfig(user_id=user_id)
        db.add(config)
        await db.commit()
        await db.refresh(config)
        return config

    async def _get_telegram_binding(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyTelegramBinding | None:
        result = await db.execute(
            select(KellyTelegramBinding).where(KellyTelegramBinding.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def _get_or_create_notification_preferences(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyNotificationPreference:
        result = await db.execute(
            select(KellyNotificationPreference).where(KellyNotificationPreference.user_id == user_id)
        )
        prefs = result.scalar_one_or_none()
        if prefs is not None:
            return prefs

        prefs = KellyNotificationPreference(user_id=user_id)
        db.add(prefs)
        await db.commit()
        await db.refresh(prefs)
        return prefs

    async def _get_history_records(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        onboarding_result = await db.execute(
            select(KellyOnboardingEvent)
            .where(KellyOnboardingEvent.user_id == user_id)
            .order_by(KellyOnboardingEvent.occurred_at.desc(), KellyOnboardingEvent.id.desc())
            .limit(limit)
        )
        onboarding_events = list(onboarding_result.scalars().all())
        copy_result = await db.execute(
            select(KellyCopyTaskEvent)
            .where(KellyCopyTaskEvent.user_id == user_id)
            .order_by(KellyCopyTaskEvent.created_at.desc(), KellyCopyTaskEvent.id.desc())
            .limit(limit)
        )
        copy_events = list(copy_result.scalars().all())

        records = [
            {
                "record_kind": "onboarding_event",
                "record_id": int(event.id),
                "occurred_at": event.occurred_at,
                "event_type": str(event.event_type),
                "event_status": str(event.event_status),
                "payload": event.payload if isinstance(event.payload, dict) else {},
                "wallet_binding_id": (
                    None if event.kelly_wallet_binding_id is None else int(event.kelly_wallet_binding_id)
                ),
                "error_message": None if event.error_message is None else str(event.error_message),
            }
            for event in onboarding_events
        ]
        records.extend(
            {
                "record_kind": "copy_task_event",
                "record_id": int(event.id),
                "occurred_at": event.created_at,
                "event_type": str(event.event_type),
                "event_status": str(event.event_status),
                "payload": event.payload if isinstance(event.payload, dict) else {},
                "wallet_binding_id": None,
                "error_message": None,
            }
            for event in copy_events
        )
        records.sort(
            key=lambda item: (item["occurred_at"], item["record_id"]),
            reverse=True,
        )
        return records

    async def _create_privy_wallet(self, user_id: int) -> dict[str, Any]:
        return await self.privy_wallet_service.create_wallet(
            external_id=f"kelly-user-{user_id}-{self.PURPOSE}",
            display_name=f"Kelly Wallet {user_id}",
            chain_type=self.CHAIN_TYPE,
            idempotency_key=f"kelly-wallet-create-{user_id}-{self.PURPOSE}",
        )

    async def _save_binding(
        self,
        db: AsyncSession,
        user_id: int,
        wallet: dict[str, Any],
    ) -> KellyWalletBinding:
        binding = KellyWalletBinding(
            user_id=user_id,
            domain=self.DOMAIN,
            purpose=self.PURPOSE,
            wallet_provider=self.WALLET_PROVIDER,
            wallet_kind=self.WALLET_KIND,
            privy_wallet_id=str(wallet["id"]),
            wallet_address=str(wallet["address"]).lower(),
            chain_id=self._chain_id_for_wallet(wallet),
            wallet_status=KellyWalletStatus.WALLET_READY.value,
            is_active=True,
        )
        db.add(binding)

        try:
            await db.flush()
            await db.commit()
        except IntegrityError:
            await db.rollback()
            existing_binding = await self._get_active_binding(db, user_id)
            if existing_binding is not None:
                logger.info(
                    "Kelly wallet binding already exists after concurrent creation: user_id=%s",
                    user_id,
                )
                return existing_binding
            raise

        await db.refresh(binding)
        return binding

    async def _initialize_polymarket_account(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyPolymarketAccount:
        account = await self._get_polymarket_account(db, user_id)
        if account is not None:
            return account

        binding = await self._ensure_wallet_binding(db, user_id)
        payload = await self.custody_service.enable_polymarket(
            str(binding.privy_wallet_id),
            str(binding.wallet_address),
        )

        account = KellyPolymarketAccount(
            user_id=user_id,
            kelly_wallet_binding_id=binding.id,
            privy_wallet_id=binding.privy_wallet_id,
            privy_wallet_address=binding.wallet_address,
            polymarket_signer_address=payload["polymarket_signer_address"],
            polymarket_funder_address=payload["polymarket_funder_address"],
            signature_type=int(payload["signature_type"]),
            enabled_status=str(payload["enabled_status"]),
            funding_status=str(payload["funding_status"]),
            trade_ready_status=str(payload["trade_ready_status"]),
            execution_auth_status=KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
            deposit_entry_type=str(payload["deposit_entry_type"]),
            deposit_intent_snapshot=payload["deposit_intent_snapshot"],
            supported_assets_snapshot=payload["supported_assets_snapshot"],
            deposit_intent_generated_at=payload["deposit_intent_generated_at"],
        )
        db.add(account)

        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            existing_account = await self._get_polymarket_account(db, user_id)
            if existing_account is not None:
                logger.info(
                    "Kelly Polymarket account already exists after concurrent initialization: user_id=%s",
                    user_id,
                )
                return existing_account
            raise

        await db.refresh(account)
        await self._ensure_account_clob_credentials(db, account)
        return account

    async def _save_failed_binding(self, db: AsyncSession, user_id: int) -> KellyWalletBinding:
        binding = await self._get_latest_inactive_binding(db, user_id)
        if binding is None:
            binding = KellyWalletBinding(
                user_id=user_id,
                domain=self.DOMAIN,
                purpose=self.PURPOSE,
                wallet_provider=self.WALLET_PROVIDER,
                wallet_kind=self.WALLET_KIND,
                privy_wallet_id=f"failed-kelly-user-{user_id}-{self.PURPOSE}",
                wallet_address="0x0000000000000000000000000000000000000000",
                chain_id=self.DEFAULT_CHAIN_ID,
                wallet_status=KellyWalletStatus.WALLET_FAILED.value,
                is_active=False,
            )
            db.add(binding)
        else:
            setattr(binding, "wallet_status", KellyWalletStatus.WALLET_FAILED.value)
            setattr(binding, "is_active", False)
            setattr(binding, "wallet_provider", self.WALLET_PROVIDER)
            setattr(binding, "wallet_kind", self.WALLET_KIND)
            setattr(binding, "chain_id", self.DEFAULT_CHAIN_ID)
            setattr(binding, "privy_wallet_id", f"failed-kelly-user-{user_id}-{self.PURPOSE}")
            setattr(binding, "wallet_address", "0x0000000000000000000000000000000000000000")

        await db.commit()
        await db.refresh(binding)
        return binding

    async def _update_general_settings(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        settings = await self._get_or_create_general_settings(db, user_id)
        for field in (
            "language",
            "theme",
            "slippage_tolerance",
            "amount_per_transaction",
            "minimum_limit_usdc",
            "slippage_value",
            "daily_trade_limit_usdc",
            "max_drawdown_percent",
            "global_kill_switch",
        ):
            setattr(settings, field, payload[field])
        await db.commit()
        await db.refresh(settings)
        return self._build_general_settings_view(settings)

    async def _update_copy_config(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        config = await self._get_or_create_copy_config(db, user_id)
        for field in (
            "copy_mode",
            "conviction_filter",
            "min_per_trade",
            "max_per_trade",
            "buy_cost_cap",
            "max_price_deviation",
            "price_range_min",
            "price_range_max",
            "copy_sell",
            "auto_tpsl",
            "no_auto_sell",
            "authorization_period_days",
            "auto_renew_authorization",
            "remind_before_authorization_expire",
        ):
            setattr(config, field, payload[field])
        await db.commit()
        await db.refresh(config)
        return self._build_copy_config_view(config)

    async def _get_copy_runtime_view(self, db: AsyncSession, user_id: int) -> dict[str, Any]:
        result = await db.execute(
            select(KellyCopyTask)
            .where(KellyCopyTask.user_id == user_id)
            .order_by(KellyCopyTask.updated_at.desc(), KellyCopyTask.id.desc())
            .limit(1)
        )
        task = result.scalar_one_or_none()
        if task is None:
            return {
                "active_task_id": None,
                "active_task_status": None,
                "target_type": None,
                "target_id": None,
                "config_source": None,
                "config_snapshot": None,
                "last_event_type": None,
                "last_event_status": None,
                "last_event_payload": None,
                "updated_at": None,
            }
        last_event_result = await db.execute(
            select(KellyCopyTaskEvent)
            .where(KellyCopyTaskEvent.task_id == task.id)
            .order_by(
                self._copy_task_event_sort_timestamp().desc(),
                KellyCopyTaskEvent.created_at.desc(),
                KellyCopyTaskEvent.id.desc(),
            )
            .limit(1)
        )
        last_event = last_event_result.scalar_one_or_none()
        return {
            "active_task_id": int(task.id),
            "active_task_status": str(task.task_status),
            "target_type": str(task.target_type),
            "target_id": str(task.target_id),
            "config_source": str(task.config_source),
            "config_snapshot": task.config_snapshot if isinstance(task.config_snapshot, dict) else {},
            "last_event_type": None if last_event is None else str(last_event.event_type),
            "last_event_status": None if last_event is None else str(last_event.event_status),
            "last_event_payload": None if last_event is None else last_event.payload,
            "last_event_occurred_at": (
                None
                if last_event is None
                else (getattr(last_event, "occurred_at", None) or getattr(last_event, "created_at", None))
            ),
            "updated_at": task.updated_at or task.created_at,
        }

    async def _record_copy_task_event(
        self,
        db: AsyncSession,
        task_id: int,
        *,
        event_type: str,
        event_status: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task_result = await db.execute(
            select(KellyCopyTask).where(KellyCopyTask.id == task_id)
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")

        lifecycle_status = self.COPY_TASK_LIFECYCLE_EVENTS.get(event_type)
        if lifecycle_status is not None:
            task_id_value = int(task.id)
            self._validate_copy_task_transition(str(task.task_status), lifecycle_status, task_id=task_id_value)

        event = KellyCopyTaskEvent(
            task_id=task.id,
            user_id=task.user_id,
            event_type=event_type,
            event_status=event_status,
            payload=payload or {},
        )
        db.add(event)
        await db.flush()
        await self._maybe_add_copy_task_notification(
            db,
            task,
            event=event,
            event_type=event_type,
            event_status=event_status,
            payload=payload or {},
        )
        if lifecycle_status is not None:
            task.task_status = lifecycle_status
        await db.commit()
        await db.refresh(task)
        await self._maybe_refresh_portfolio_truth(db, int(task.user_id), event_type=event_type)
        return await self._get_copy_runtime_view(db, int(task.user_id))

    async def _transition_copy_task(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
        next_status: str,
        event_type: str,
    ) -> dict[str, Any]:
        task_result = await db.execute(
            select(KellyCopyTask).where(
                KellyCopyTask.id == task_id,
                KellyCopyTask.user_id == user_id,
            )
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")
        self._validate_copy_task_transition(str(task.task_status), next_status, task_id=int(task.id))
        runtime = await self._record_copy_task_event(
            db,
            task_id,
            event_type=event_type,
            event_status=next_status,
            payload={"target_type": task.target_type, "target_id": task.target_id},
        )
        return {
            "task_id": task_id,
            "task_status": runtime["active_task_status"],
            "last_event_type": runtime["last_event_type"],
            "last_event_status": runtime["last_event_status"],
            "updated_at": runtime["updated_at"],
        }

    async def _start_copy_task_with_session(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
    ) -> dict[str, Any]:
        task = await self._get_user_copy_task_for_transition(db, user_id, task_id)
        self._validate_copy_task_transition(str(task.task_status), "running", task_id=int(task.id))
        if self._is_uk_execution_provider(task):
            await self._execution_command_service_for(db).start_task(task=task, user_id=user_id)
            return await self._transition_copy_task(db, user_id, task_id, "running", "copy_task.started")

        payload = await self._transition_copy_task(db, user_id, task_id, "running", "copy_task.started")
        runtime_service = self.runtime_service
        if runtime_service is None and self.db is None:
            from app.kelly.services.runtime.pulse import get_kelly_copy_task_runtime_service

            runtime_service = get_kelly_copy_task_runtime_service()
        if runtime_service is not None:
            runtime_service.start_task(task_id)
        return payload

    async def _stop_copy_task_with_session(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
    ) -> dict[str, Any]:
        task = await self._get_user_copy_task_for_transition(db, user_id, task_id)
        self._validate_copy_task_transition(str(task.task_status), "stopped", task_id=int(task.id))
        if self._is_uk_execution_provider(task):
            await self._execution_command_service_for(db).stop_task(task=task, user_id=user_id)
            return await self._transition_copy_task(db, user_id, task_id, "stopped", "copy_task.stopped")

        payload = await self._transition_copy_task(db, user_id, task_id, "stopped", "copy_task.stopped")
        runtime_service = self.runtime_service
        if runtime_service is None and self.db is None:
            from app.kelly.services.runtime.pulse import get_kelly_copy_task_runtime_service

            runtime_service = get_kelly_copy_task_runtime_service()
        if runtime_service is not None:
            await runtime_service.stop_task(task_id)
        return payload

    async def _get_user_copy_task_for_transition(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
    ) -> KellyCopyTask:
        task_result = await db.execute(
            select(KellyCopyTask).where(
                KellyCopyTask.id == task_id,
                KellyCopyTask.user_id == user_id,
            )
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")
        return task

    def _validate_copy_task_transition(self, current_status: str, next_status: str, *, task_id: int) -> None:
        allowed_statuses = self.COPY_TASK_API_TRANSITIONS.get(current_status, set())
        if next_status not in allowed_statuses:
            raise KellyCopyTaskTransitionError(
                f"task {task_id} cannot transition from {current_status} to {next_status}"
            )

    async def _get_copy_task_events_view(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
    ) -> dict[str, Any]:
        task_result = await db.execute(
            select(KellyCopyTask).where(
                KellyCopyTask.id == task_id,
                KellyCopyTask.user_id == user_id,
            )
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            raise ValueError(f"Kelly copy task {task_id} not found")

        events_result = await db.execute(
            select(KellyCopyTaskEvent)
            .where(KellyCopyTaskEvent.task_id == task_id)
            .order_by(
                self._copy_task_event_sort_timestamp().desc(),
                KellyCopyTaskEvent.created_at.desc(),
                KellyCopyTaskEvent.id.desc(),
            )
        )
        events = list(events_result.scalars().all())
        return {
            "items": [
                {
                    "id": int(event.id),
                    "task_id": int(event.task_id),
                    "event_type": str(event.event_type),
                    "event_status": str(event.event_status),
                    "payload": event.payload if isinstance(event.payload, dict) else {},
                    "source_system": (
                        None
                        if getattr(event, "source_system", None) is None
                        else str(getattr(event, "source_system"))
                    ),
                    "source_event_id": (
                        None
                        if getattr(event, "source_event_id", None) is None
                        else str(getattr(event, "source_event_id"))
                    ),
                    "dedupe_key": (
                        None
                        if getattr(event, "dedupe_key", None) is None
                        else str(getattr(event, "dedupe_key"))
                    ),
                    "occurred_at": getattr(event, "occurred_at", None) or event.created_at,
                    "created_at": event.created_at,
                }
                for event in events
            ]
        }

    async def _submit_copy_task_order(
        self,
        db: AsyncSession,
        user_id: int,
        task_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        task_result = await db.execute(
            select(KellyCopyTask).where(
                KellyCopyTask.id == task_id,
                KellyCopyTask.user_id == user_id,
            )
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")
        if str(task.task_status) != "running":
            raise KellyCopyTaskTransitionError(f"task {task_id} cannot accept orders while {task.task_status}")

        account = await self._get_polymarket_account_by_id(db, int(payload["polymarket_account_id"]))
        if account is None or int(account.user_id) != user_id:
            raise ValueError(f"Kelly Polymarket account {payload['polymarket_account_id']} not found")

        self._validate_copy_task_order_payload(task, payload)
        normalized_payload = dict(payload)
        normalized_payload.setdefault("source", self._copy_task_order_source(task))
        normalized_payload.setdefault("target_type", str(task.target_type))
        normalized_payload.setdefault("target_id", str(task.target_id))

        if self._is_uk_execution_provider(task):
            remote_payload = {
                "token_id": str(normalized_payload["token_id"]),
                "side": str(normalized_payload.get("side", "BUY")).upper(),
                "price": float(normalized_payload["price"]),
                "size": float(normalized_payload["size"]),
                "source": str(normalized_payload["source"]),
            }
            if normalized_payload.get("market_id") not in (None, ""):
                remote_payload["market_id"] = str(normalized_payload["market_id"])
            if normalized_payload.get("condition_id") not in (None, ""):
                remote_payload["condition_id"] = str(normalized_payload["condition_id"])
            if normalized_payload.get("outcome") not in (None, ""):
                remote_payload["outcome"] = str(normalized_payload["outcome"])
            if normalized_payload.get("market") not in (None, ""):
                remote_payload["market"] = str(normalized_payload["market"])
            await self._execution_command_service_for(db).submit_order(
                task=task,
                user_id=user_id,
                order_payload=remote_payload,
            )
        else:
            runtime_service = self.runtime_service
            if runtime_service is None and self.db is None:
                from app.kelly.services.runtime.pulse import get_kelly_copy_task_runtime_service

                runtime_service = get_kelly_copy_task_runtime_service()
            if runtime_service is None:
                raise ValueError("Kelly copy task runtime service is unavailable")

            accepted = await runtime_service.submit_order_request(task_id, normalized_payload)
            if not accepted:
                raise ValueError(f"Kelly copy task {task_id} is not running")
            await self._record_copy_task_event(
                db,
                task_id,
                event_type="copy_trade.queued",
                event_status="pending",
                payload=normalized_payload,
            )
        return {"task_id": task_id, "accepted": True}

    def _validate_copy_task_order_payload(self, task: KellyCopyTask, payload: dict[str, Any]) -> None:
        snapshot = task.config_snapshot if isinstance(task.config_snapshot, dict) else {}
        price = float(payload["price"])
        size = float(payload["size"])
        notional = price * size
        side = str(payload.get("side", "BUY")).upper()

        min_price = self._optional_float(snapshot.get("price_range_min"))
        max_price = self._optional_float(snapshot.get("price_range_max"))
        if min_price is not None and price < min_price:
            raise ValueError(f"Order price {price} is below task minimum price range {min_price}")
        if max_price is not None and price > max_price:
            raise ValueError(f"Order price {price} is above task maximum price range {max_price}")

        min_per_trade = self._optional_float(snapshot.get("min_per_trade"))
        max_per_trade = self._optional_float(snapshot.get("max_per_trade"))
        if min_per_trade is not None and notional < min_per_trade:
            raise ValueError(f"Order value {notional} is below task minimum per trade {min_per_trade}")
        if max_per_trade is not None and notional > max_per_trade:
            raise ValueError(f"Order value {notional} exceeds task maximum per trade {max_per_trade}")

        buy_cost_cap = self._optional_float(snapshot.get("buy_cost_cap"))
        if side == "BUY" and buy_cost_cap is not None and notional > buy_cost_cap:
            raise ValueError(f"Order value {notional} exceeds task buy cost cap {buy_cost_cap}")

        copy_sell = bool(snapshot.get("copy_sell", True))
        no_auto_sell = bool(snapshot.get("no_auto_sell", False))
        if side == "SELL" and (not copy_sell or no_auto_sell):
            raise ValueError("Sell execution is disabled by the current task config")

    @staticmethod
    def _optional_float(value: Any) -> float | None:
        if value in (None, ""):
            return None
        return float(value)

    @staticmethod
    def _copy_task_order_source(task: KellyCopyTask) -> str:
        return f"COPY_TASK({task.target_id})"

    async def _create_copy_task(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        config = await self._get_or_create_copy_config(db, user_id)
        config_snapshot = self._build_copy_config_view(config)
        execution_account = await self._execution_account_resolver_for(db).resolve_active_execution_account(user_id=user_id)
        execution_provider = "uk_polymarket" if execution_account is not None else "local"
        task = KellyCopyTask(
            user_id=user_id,
            target_type=payload["target_type"],
            target_id=payload["target_id"],
            task_status="draft",
            execution_provider=execution_provider,
            execution_region=None if execution_account is None else execution_account.execution_region,
            execution_account_id=None if execution_account is None else execution_account.execution_account_id,
            config_source=payload.get("config_source") or "user_default",
            config_snapshot=config_snapshot,
        )
        db.add(task)
        await db.flush()
        await db.refresh(task)
        try:
            if execution_provider == "uk_polymarket" and task.execution_account_id:
                sync_result = await self._task_sync_service_for(db).sync_task(
                    task=task,
                    execution_account_id=str(task.execution_account_id),
                )
                task.execution_task_id = sync_result.get("execution_task_id")
                task.execution_status = sync_result.get("execution_status")
                task.execution_last_synced_at = datetime.now(UTC)
            event = KellyCopyTaskEvent(
                task_id=task.id,
                user_id=user_id,
                event_type="copy_task.created",
                event_status="completed",
                payload={
                    "target_type": task.target_type,
                    "target_id": task.target_id,
                    "config_source": task.config_source,
                    "config_snapshot": task.config_snapshot,
                },
            )
            db.add(event)
            await db.flush()
            await self._maybe_add_copy_task_notification(
                db,
                task,
                event=event,
                event_type="copy_task.created",
                event_status="completed",
                payload={
                    "target_type": task.target_type,
                    "target_id": task.target_id,
                    "config_source": task.config_source,
                    "config_snapshot": task.config_snapshot,
                },
            )
            await db.commit()
            await db.refresh(task)
        except Exception:
            await db.rollback()
            raise
        await self._maybe_refresh_portfolio_truth(db, user_id, event_type="copy_task.created")
        return {
            "task_id": int(task.id),
            "task_status": str(task.task_status),
            "target_type": str(task.target_type),
            "target_id": str(task.target_id),
            "execution_provider": str(task.execution_provider),
            "execution_account_id": task.execution_account_id,
            "execution_task_id": task.execution_task_id,
            "config_source": str(task.config_source),
            "config_snapshot": task.config_snapshot if isinstance(task.config_snapshot, dict) else {},
        }

    async def _get_task_by_id(self, task_id: int) -> KellyCopyTask:
        if self.db is not None:
            task = await self._get_task_by_id_from_session(self.db, task_id)
            if task is None:
                raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")
            return task

        async with AsyncSessionLocal() as session:
            task = await self._get_task_by_id_from_session(session, task_id)
            if task is None:
                raise KellyCopyTaskNotFoundError(f"Kelly copy task {task_id} not found")
            return task

    @staticmethod
    async def _get_task_by_id_from_session(db: AsyncSession, task_id: int) -> KellyCopyTask | None:
        task_result = await db.execute(select(KellyCopyTask).where(KellyCopyTask.id == task_id))
        return task_result.scalar_one_or_none()

    @staticmethod
    def _is_uk_execution_provider(task: KellyCopyTask | Any) -> bool:
        return str(getattr(task, "execution_provider", "local") or "local") == "uk_polymarket"

    def _task_sync_service_for(self, db: AsyncSession | None) -> KellyExecutionTaskSyncService:
        if self.task_sync_service is not None:
            return self.task_sync_service
        return KellyExecutionTaskSyncService()

    def _execution_account_resolver_for(self, db: AsyncSession | None) -> KellyExecutionAccountResolver:
        if self.execution_account_resolver is not None:
            return self.execution_account_resolver
        return KellyExecutionAccountResolver(db=db)

    def _execution_command_service_for(self, db: AsyncSession | None) -> KellyExecutionCommandService:
        if self.execution_command_service is not None:
            return self.execution_command_service
        return KellyExecutionCommandService()

    async def _maybe_refresh_portfolio_truth(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        event_type: str,
    ) -> None:
        if not (
            event_type.startswith("copy_task.")
            or event_type.startswith("copy_trade.")
        ):
            return

        truth_service = self.portfolio_truth_service
        if truth_service is None and not isinstance(db, AsyncSession):
            return
        if truth_service is None and self.db is None:
            from app.kelly.services.portfolio.truth import KellyPortfolioTruthService

            truth_service = KellyPortfolioTruthService(db=db)
        elif truth_service is None:
            from app.kelly.services.portfolio.truth import KellyPortfolioTruthService

            truth_service = KellyPortfolioTruthService(db=db)

        try:
            await truth_service.rebuild_portfolio_truth_for_user(user_id)
        except Exception:
            logger.exception("Portfolio truth refresh failed after %s for user %s", event_type, user_id)

    async def _notifications_table_available(self, db: AsyncSession) -> bool:
        if not isinstance(db, AsyncSession):
            return False
        result = await db.execute(text("select to_regclass('kelly_notifications') is not null"))
        return bool(result.scalar())

    async def _maybe_add_copy_task_notification(
        self,
        db: AsyncSession,
        task: KellyCopyTask | Any,
        event: KellyCopyTaskEvent | Any | None = None,
        *,
        event_type: str,
        event_status: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        notification = self._build_copy_task_notification(
            task,
            event=event,
            event_type=event_type,
            event_status=event_status,
            payload=payload or {},
        )
        if notification is None:
            return
        if not await self._notifications_table_available(db):
            return
        db.add(notification)
        await self._maybe_add_notification_deliveries(db, notification)

    async def _maybe_add_onboarding_notification(
        self,
        db: AsyncSession,
        account: KellyPolymarketAccount | Any,
        *,
        event_type: str,
        event_status: str,
        idempotency_key: str,
        payload: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        notification = self._build_onboarding_notification(
            account,
            event_type=event_type,
            event_status=event_status,
            idempotency_key=idempotency_key,
            payload=payload or {},
            error_message=error_message,
        )
        if notification is None:
            return
        if not await self._notifications_table_available(db):
            return
        db.add(notification)
        await self._maybe_add_notification_deliveries(db, notification)

    async def _maybe_add_notification_deliveries(
        self,
        db: AsyncSession,
        notification: KellyNotification,
    ) -> None:
        await db.flush()
        notification_id = getattr(notification, "id", None)
        if notification_id is None:
            return

        in_app_delivery = KellyNotificationDelivery(
            notification_id=int(notification_id),
            channel="in_app",
            delivery_status="delivered",
            status_reason=None,
            target_snapshot="inbox",
            attempt_count=1,
            payload_snapshot=self._build_delivery_payload_snapshot(notification),
            sent_at=datetime.now(UTC),
            delivered_at=datetime.now(UTC),
        )
        db.add(in_app_delivery)

        prefs = await self._get_notification_preferences_for_delivery(db, int(notification.user_id))
        binding = await self._get_telegram_binding(db, int(notification.user_id))
        telegram_delivery = self._build_telegram_delivery(notification, prefs=prefs, binding=binding)
        db.add(telegram_delivery)
        await db.flush()

    async def _get_notification_preferences_for_delivery(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> Any:
        result = await db.execute(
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

    def _build_telegram_delivery(
        self,
        notification: KellyNotification,
        *,
        prefs: Any,
        binding: KellyTelegramBinding | Any | None,
    ) -> KellyNotificationDelivery:
        target_snapshot = None if binding is None else str(getattr(binding, "telegram_chat_id", "") or "")
        payload_snapshot = self._build_delivery_payload_snapshot(notification)

        if binding is None or not target_snapshot:
            return KellyNotificationDelivery(
                notification_id=int(notification.id),
                channel="telegram",
                delivery_status="skipped",
                status_reason="telegram_unbound",
                target_snapshot=None,
                attempt_count=0,
                payload_snapshot=payload_snapshot,
            )

        pref_key = self._telegram_preference_key(str(notification.notification_type))
        if pref_key is not None and not bool(getattr(prefs, pref_key, True)):
            return KellyNotificationDelivery(
                notification_id=int(notification.id),
                channel="telegram",
                delivery_status="skipped",
                status_reason="preference_disabled",
                target_snapshot=target_snapshot,
                attempt_count=0,
                payload_snapshot=payload_snapshot,
            )

        if self._is_quiet_hours_active(prefs):
            return KellyNotificationDelivery(
                notification_id=int(notification.id),
                channel="telegram",
                delivery_status="skipped",
                status_reason="quiet_hours",
                target_snapshot=target_snapshot,
                attempt_count=0,
                payload_snapshot=payload_snapshot,
            )

        return KellyNotificationDelivery(
            notification_id=int(notification.id),
            channel="telegram",
            delivery_status="pending",
            status_reason=None,
            target_snapshot=target_snapshot,
            attempt_count=0,
            payload_snapshot=payload_snapshot,
        )

    async def _dispatch_telegram_delivery_if_needed(
        self,
        db: AsyncSession,
        notification: KellyNotification,
        delivery: KellyNotificationDelivery,
    ) -> None:
        if str(delivery.channel) != "telegram":
            return
        if str(delivery.delivery_status) != "pending":
            return

        dispatch_service = self.notification_dispatch_service or KellyTelegramDispatchService()
        try:
            result = await dispatch_service.send_notification(notification, delivery)
        except Exception as exc:
            await self._mark_delivery_failed(
                db,
                notification,
                delivery,
                exc,
            )
            return

        now = datetime.now(UTC)
        delivery.delivery_status = "delivered"
        delivery.status_reason = None
        delivery.attempt_count = int(delivery.attempt_count or 0) + 1
        delivery.provider_message_id = str(result.get("provider_message_id"))
        delivery.last_attempt_at = now
        delivery.sent_at = now
        delivery.delivered_at = now
        delivery.next_retry_at = None
        delivery.last_error_code = None
        delivery.last_error_message = None

    async def _mark_delivery_failed(
        self,
        db: AsyncSession,
        notification: KellyNotification,
        delivery: KellyNotificationDelivery,
        exc: Exception,
    ) -> None:
        now = datetime.now(UTC)
        attempt_count = int(delivery.attempt_count or 0) + 1
        sanitized_error_message = self._sanitize_delivery_error_message(exc)
        delivery.delivery_status = "failed"
        delivery.status_reason = "provider_error"
        delivery.attempt_count = attempt_count
        delivery.last_attempt_at = now
        delivery.last_error_code = self._delivery_error_code(exc)
        delivery.last_error_message = sanitized_error_message
        delivery.next_retry_at = self._next_delivery_retry_at(now, attempt_count)

        await self._maybe_add_delivery_failed_notification(
            db,
            notification,
            delivery,
            error_message=sanitized_error_message,
        )

    @staticmethod
    def _sanitize_delivery_error_message(exc: Exception) -> str:
        return sanitize_delivery_error_message(exc)

    async def _maybe_add_delivery_failed_notification(
        self,
        db: AsyncSession,
        notification: KellyNotification,
        delivery: KellyNotificationDelivery,
        *,
        error_message: str,
    ) -> None:
        if str(notification.notification_type) == "notification.delivery_failed":
            return

        failed_notification = KellyNotification(
            user_id=int(notification.user_id),
            notification_type="notification.delivery_failed",
            severity="warning",
            title="Notification delivery failed",
            message=f"Telegram delivery failed for {notification.notification_type}",
            source_type="notification_delivery",
            source_id=str(getattr(delivery, "id", "") or ""),
            task_id=None if notification.task_id is None else int(notification.task_id),
            entity_address=notification.entity_address,
            market_slug=notification.market_slug,
            amount_usdc=None,
            metadata_json={
                "failed_notification_type": str(notification.notification_type),
                "failed_channel": str(delivery.channel),
                "delivery_status": str(delivery.delivery_status),
                "error_message": error_message,
            },
            dedupe_key=(
                f"delivery-failed:{notification.user_id}:"
                f"{notification.notification_type}:{delivery.channel}:{getattr(delivery, 'id', '')}"
            ),
            is_read=False,
            occurred_at=datetime.now(UTC),
        )
        db.add(failed_notification)
        await db.flush()

        db.add(
            KellyNotificationDelivery(
                notification_id=int(failed_notification.id),
                channel="in_app",
                delivery_status="delivered",
                status_reason=None,
                target_snapshot="inbox",
                attempt_count=1,
                payload_snapshot=self._build_delivery_payload_snapshot(failed_notification),
                sent_at=datetime.now(UTC),
                delivered_at=datetime.now(UTC),
            )
        )

    @staticmethod
    def _build_delivery_payload_snapshot(notification: KellyNotification) -> dict[str, Any]:
        metadata = notification.metadata_json if isinstance(notification.metadata_json, dict) else {}
        return {
            "notification_type": str(notification.notification_type),
            "severity": str(notification.severity),
            "title": str(notification.title),
            "message": str(notification.message),
            "source_type": str(notification.source_type),
            "source_id": None if notification.source_id is None else str(notification.source_id),
            "task_id": None if notification.task_id is None else int(notification.task_id),
            "entity_address": None if notification.entity_address is None else str(notification.entity_address),
            "market_slug": None if notification.market_slug is None else str(notification.market_slug),
            "amount_usdc": None if notification.amount_usdc is None else float(notification.amount_usdc),
            "metadata": metadata,
        }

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
    def _delivery_error_code(exc: Exception) -> str:
        if isinstance(exc, ValueError):
            return "invalid_request"
        return "provider_error"

    @staticmethod
    def _next_delivery_retry_at(base_time: datetime, attempt_count: int) -> datetime:
        backoff_seconds = min(300, 60 * max(1, attempt_count))
        return base_time + timedelta(seconds=backoff_seconds)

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

    def _build_copy_task_notification(
        self,
        task: KellyCopyTask | Any,
        event: KellyCopyTaskEvent | Any | None = None,
        *,
        event_type: str,
        event_status: str,
        payload: dict[str, Any],
    ) -> KellyNotification | None:
        target_id = str(getattr(task, "target_id", ""))
        side = str(payload.get("side", "")).upper() if payload.get("side") else None
        amount_usdc = self._optional_float(payload.get("amount_usdc"))
        if amount_usdc is None and payload.get("price") is not None and payload.get("size") is not None:
            try:
                amount_usdc = float(payload["price"]) * float(payload["size"])
            except (TypeError, ValueError):
                amount_usdc = None

        notification_type: str | None = None
        severity = "info"
        title: str | None = None
        message: str | None = None

        if event_type == "copy_trade.executed":
            notification_type = "portfolio.trade_executed"
            severity = "success"
            title = "Copy trade executed"
            action = side or "TRADE"
            amount_text = "" if amount_usdc is None else f" ${amount_usdc:g}"
            message = f"Copy task {target_id} executed {action}{amount_text}".strip()
        elif event_type == "copy_trade.failed":
            notification_type = "portfolio.trade_failed"
            severity = "error"
            title = "Copy trade failed"
            message = f"Copy task {target_id} failed: {payload.get('reason') or event_status}"
        elif event_type == "copy_task.completed":
            notification_type = "portfolio.task_completed"
            title = "Copy task completed"
            message = f"{target_id} copy task completed"
        elif event_type == "copy_task.failed":
            notification_type = "portfolio.task_failed"
            severity = "error"
            title = "Copy task failed"
            message = f"{target_id} copy task failed"
        elif event_type == "copy_task.started":
            notification_type = "portfolio.task_started"
            title = "Copy task started"
            message = f"{target_id} copy task started"
        elif event_type == "copy_task.stopped":
            notification_type = "portfolio.task_stopped"
            severity = "warning"
            title = "Copy task stopped"
            message = f"{target_id} copy task stopped"
        elif event_type == "copy_task.created":
            notification_type = "portfolio.task_created"
            title = "Copy task created"
            message = f"{target_id} copy task created"

        if notification_type is None or title is None or message is None:
            return None

        event_id = None if event is None else getattr(event, "id", None)
        order_id_part = self._bounded_notification_key_part(payload.get("order_id"))
        reason_part = self._bounded_notification_key_part(payload.get("reason"))
        dedupe_parts = [
            "copy",
            str(getattr(task, "id", "")),
            "" if event_id is None else str(event_id),
            event_type,
            event_status,
            order_id_part,
            reason_part,
        ]
        source_id = self._join_bounded_notification_key_parts(dedupe_parts[1:], max_length=255)
        dedupe_key = self._join_bounded_notification_key_parts(dedupe_parts, max_length=255)
        return KellyNotification(
            user_id=int(getattr(task, "user_id")),
            notification_type=notification_type,
            severity=severity,
            title=title,
            message=message,
            source_type="copy_task_event",
            source_id=source_id,
            task_id=int(getattr(task, "id")),
            entity_address=target_id or None,
            market_slug=None if payload.get("market_slug") is None else str(payload.get("market_slug")),
            amount_usdc=amount_usdc,
            metadata_json=payload,
            dedupe_key=dedupe_key,
            is_read=False,
            occurred_at=datetime.now(UTC),
        )

    @staticmethod
    def _bounded_notification_key_part(value: Any, *, keep_prefix: int = 32) -> str:
        if value is None:
            return ""
        text = str(value)
        if len(text) <= 64:
            return text
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        return f"{text[:keep_prefix]}#{digest}"

    @classmethod
    def _join_bounded_notification_key_parts(
        cls,
        parts: list[str],
        *,
        max_length: int,
    ) -> str:
        filtered_parts = [part for part in parts if part]
        joined = ":".join(filtered_parts)
        if len(joined) <= max_length:
            return joined

        compact_parts = [
            cls._bounded_notification_key_part(part, keep_prefix=16)
            for part in filtered_parts
        ]
        joined = ":".join(compact_parts)
        if len(joined) <= max_length:
            return joined

        digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]
        head = joined[: max_length - 17]
        return f"{head}#{digest}"

    def _build_onboarding_notification(
        self,
        account: KellyPolymarketAccount | Any,
        *,
        event_type: str,
        event_status: str,
        idempotency_key: str,
        payload: dict[str, Any],
        error_message: str | None,
    ) -> KellyNotification | None:
        notification_type: str | None = None
        severity = "info"
        title: str | None = None
        message: str | None = None
        amount_usdc = self._optional_float(payload.get("amount_usdc"))

        if event_type == "approval.completed":
            notification_type = "system.approval_completed"
            severity = "success"
            title = "Approval completed"
            message = "Trading approval completed"
        elif event_type == "approval.failed":
            notification_type = "system.approval_failed"
            severity = "error"
            title = "Approval failed"
            message = error_message or "Trading approval failed"
        elif event_type == "activate.failed":
            notification_type = "system.activate_failed"
            severity = "error"
            title = "Activate funds failed"
            message = error_message or "Activate funds failed"
        elif event_type == "withdraw.completed":
            notification_type = "system.withdraw_completed"
            severity = "success"
            title = "Withdrawal completed"
            tx_hash = payload.get("transaction_hash")
            message = "Withdrawal completed" if tx_hash is None else f"Withdrawal completed: {tx_hash}"
        elif event_type == "withdraw.failed":
            notification_type = "system.withdraw_failed"
            severity = "error"
            title = "Withdrawal failed"
            message = error_message or "Withdrawal failed"
        elif event_type == "trade.ready":
            notification_type = "system.trade_ready"
            severity = "success"
            title = "Trade ready"
            message = "Kelly trading is ready"
        elif event_type == "deposit.detected":
            notification_type = "system.deposit_detected"
            severity = "success"
            title = "Deposit detected"
            message = "Kelly detected your deposit"

        if notification_type is None or title is None or message is None:
            return None

        return KellyNotification(
            user_id=int(getattr(account, "user_id")),
            notification_type=notification_type,
            severity=severity,
            title=title,
            message=message,
            source_type="onboarding_event",
            source_id=idempotency_key,
            task_id=None,
            entity_address=None,
            market_slug=None,
            amount_usdc=amount_usdc,
            metadata_json=payload,
            dedupe_key=f"onboarding:{getattr(account, 'id', '')}:{event_type}:{event_status}:{idempotency_key}",
            is_read=False,
            occurred_at=datetime.now(UTC),
        )

    async def _start_telegram_binding(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        del payload
        bind_token = token_urlsafe(24)
        expires_at = datetime.now(UTC) + timedelta(minutes=self.DEFAULT_TELEGRAM_BIND_TTL_MINUTES)
        token = KellyTelegramBindToken(
            user_id=user_id,
            bind_token=bind_token,
            expires_at=expires_at,
        )
        db.add(token)
        await db.commit()
        bot_username = "kelly_agent_bot"
        return {
            "bind_token": bind_token,
            "bot_username": bot_username,
            "deep_link": f"https://t.me/{bot_username}?start={bind_token}",
            "expires_at": expires_at,
        }

    async def _confirm_telegram_binding(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        result = await db.execute(
            select(KellyTelegramBindToken).where(
                KellyTelegramBindToken.user_id == user_id,
                KellyTelegramBindToken.bind_token == payload["bind_token"],
            )
        )
        token = result.scalar_one_or_none()
        if token is None:
            raise ValueError("Telegram bind token is invalid")
        if token.used_at is not None:
            raise ValueError("Telegram bind token has already been used")
        if token.expires_at < datetime.now(UTC):
            raise ValueError("Telegram bind token has expired")

        binding = await self._get_telegram_binding(db, user_id)
        if binding is None:
            binding = KellyTelegramBinding(user_id=user_id, telegram_chat_id=payload["telegram_chat_id"])
            db.add(binding)
        binding.telegram_chat_id = payload["telegram_chat_id"]
        binding.telegram_user_id = payload.get("telegram_user_id")
        binding.telegram_username = payload.get("telegram_username")
        binding.binding_status = "bound"
        binding.bound_at = datetime.now(UTC)
        token.used_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(binding)
        return self._build_telegram_binding_view(binding)

    async def _delete_telegram_binding(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[str, Any]:
        binding = await self._get_telegram_binding(db, user_id)
        if binding is not None:
            await db.delete(binding)
            await db.commit()
        return self._build_telegram_binding_view(None)

    async def _update_telegram_preferences(
        self,
        db: AsyncSession,
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        prefs = await self._get_or_create_notification_preferences(db, user_id)
        for field in (
            "trade_alerts",
            "risk_alerts",
            "market_updates",
            "session_summaries",
            "quiet_hours_from",
            "quiet_hours_to",
            "rate_limit",
        ):
            setattr(prefs, field, payload[field])
        await db.commit()
        await db.refresh(prefs)
        return self._build_telegram_preferences_view(prefs)

    async def _get_history_view(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
        limit: int = 50,
    ) -> dict[str, Any]:
        records = await self._get_history_records(
            db,
            user_id,
            limit=max(limit * 4, 200),
        )
        filtered_records = [
            record
            for record in records
            if self._history_record_matches(
                record,
                event_type=event_type,
                status=status,
                wallet_binding_id=wallet_binding_id,
                date_range=date_range,
            )
        ]
        has_more = len(filtered_records) > limit
        items = [self._build_history_item(record) for record in filtered_records[:limit]]
        return {
            "items": items,
            "limit": limit,
            "has_more": has_more,
        }

    async def _get_history_summary_view(self, db: AsyncSession, user_id: int) -> dict[str, Any]:
        records = await self._get_history_records(db, user_id, limit=500)
        cutoff = datetime.now(UTC).timestamp() - (30 * 24 * 60 * 60)
        total_volume_30d = Decimal("0")
        items_30d = 0
        for record in records:
            occurred_at = record.get("occurred_at")
            if occurred_at is None or occurred_at.timestamp() < cutoff:
                continue
            items_30d += 1
            total_volume_30d += self._extract_history_amount_from_payload(record.get("payload"))
        return {
            "total_volume_30d": float(total_volume_30d),
            "items_30d": items_30d,
        }

    async def _export_history_csv(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        event_type: str | None = None,
        status: str | None = None,
        wallet_binding_id: int | None = None,
        date_range: str = "all",
    ) -> str:
        view = await self._get_history_view(
            db,
            user_id,
            event_type=event_type,
            status=status,
            wallet_binding_id=wallet_binding_id,
            date_range=date_range,
            limit=5000,
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["time", "type", "market", "outcome", "amount", "price", "source", "status", "tx_hash"])
        for item in view["items"]:
            writer.writerow(
                [
                    item["occurred_at"].isoformat(),
                    item["type"],
                    item.get("market") or "",
                    item.get("outcome") or "",
                    item.get("amount") if item.get("amount") is not None else "",
                    item.get("price") if item.get("price") is not None else "",
                    item.get("source") or "",
                    item["status"],
                    item.get("tx_hash") or "",
                ]
            )
        return buffer.getvalue()

    async def _get_polymarket_account(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> KellyPolymarketAccount | None:
        result = await db.execute(
            select(KellyPolymarketAccount)
            .where(KellyPolymarketAccount.user_id == user_id)
            .order_by(KellyPolymarketAccount.id.desc())
        )
        return result.scalar_one_or_none()

    async def _get_polymarket_accounts(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[int, KellyPolymarketAccount]:
        result = await db.execute(
            select(KellyPolymarketAccount).where(KellyPolymarketAccount.user_id == user_id)
        )
        accounts = list(result.scalars().all())
        return {int(account.kelly_wallet_binding_id): account for account in accounts}

    async def _get_polymarket_account_by_id(
        self,
        db: AsyncSession,
        polymarket_account_id: int,
    ) -> KellyPolymarketAccount | None:
        result = await db.execute(
            select(KellyPolymarketAccount)
            .where(KellyPolymarketAccount.id == polymarket_account_id)
            .order_by(KellyPolymarketAccount.id.desc())
        )
        return result.scalar_one_or_none()

    async def _refresh_readiness(
        self,
        db: AsyncSession,
        polymarket_account_id: int,
    ) -> KellyPolymarketAccount:
        account = await self._get_polymarket_account_by_id(db, polymarket_account_id)
        if account is None:
            raise ValueError(f"Kelly Polymarket account {polymarket_account_id} not found")

        if self._has_terminal_failure(account):
            return account

        previous_funding_status = str(account.funding_status)
        previous_trade_ready_status = str(account.trade_ready_status)

        await self._ensure_account_clob_credentials(db, account)

        deposit_payload = await self.custody_service.refresh_deposit_status(account)
        self._apply_account_updates(account, deposit_payload)

        readiness_payload = await self.custody_service.refresh_trade_readiness(account)
        self._apply_account_updates(account, readiness_payload)

        await self._record_transition_events(
            db,
            account,
            previous_funding_status=previous_funding_status,
            previous_trade_ready_status=previous_trade_ready_status,
        )

        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            existing_account = await self._get_polymarket_account_by_id(db, polymarket_account_id)
            if existing_account is not None:
                logger.info(
                    "Kelly readiness refresh already committed concurrently: account_id=%s",
                    polymarket_account_id,
                )
                return existing_account
            raise

        await db.refresh(account)
        return account

    async def _request_approval(
        self,
        db: AsyncSession,
        polymarket_account_id: int,
    ) -> KellyPolymarketAccount:
        account = await self._get_polymarket_account_by_id(db, polymarket_account_id)
        if account is None:
            raise ValueError(f"Kelly Polymarket account {polymarket_account_id} not found")
        await self._ensure_account_clob_credentials(db, account)
        if str(account.funding_status) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            raise ValueError("Approval requires deposit_confirmed funding state")
        if str(account.last_error_code or "") == "needs_activation":
            raise ValueError("Approval is blocked until activate funds is resolved")

        requested_at = datetime.now(UTC)
        requested_idempotency_key = f"kelly-onboarding:{account.id}:approval.requested:{requested_at.isoformat()}"
        db.add(
            KellyOnboardingEvent(
                user_id=account.user_id,
                kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                polymarket_account_id=account.id,
                event_type="approval.requested",
                event_status="pending",
                idempotency_key=requested_idempotency_key,
                payload={
                    "funding_status": account.funding_status,
                    "trade_ready_status": account.trade_ready_status,
                },
            )
        )

        try:
            approval_payload = await self.custody_service.request_approval(account)
        except Exception as exc:
            if self._should_refresh_clob_credentials(exc):
                await self._ensure_account_clob_credentials(db, account, force_refresh=True)
                approval_payload = await self.custody_service.request_approval(account)
            else:
                failed_idempotency_key = f"kelly-onboarding:{account.id}:approval.failed:{requested_at.isoformat()}"
                failed_payload = {
                    "funding_status": account.funding_status,
                    "trade_ready_status": account.trade_ready_status,
                }
                db.add(
                    KellyOnboardingEvent(
                        user_id=account.user_id,
                        kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                        polymarket_account_id=account.id,
                        event_type="approval.failed",
                        event_status="failed",
                        idempotency_key=failed_idempotency_key,
                        payload=failed_payload,
                        error_code="approval_failed",
                        error_message=str(exc),
                    )
                )
                await self._maybe_add_onboarding_notification(
                    db,
                    account,
                    event_type="approval.failed",
                    event_status="failed",
                    idempotency_key=failed_idempotency_key,
                    payload=failed_payload,
                    error_message=str(exc),
                )
                await db.commit()
                raise

        completed_idempotency_key = f"kelly-onboarding:{account.id}:approval.completed:{requested_at.isoformat()}"
        completed_payload = {
            "approval_attempted": approval_payload.get("approval_attempted"),
            "already_authorized": approval_payload.get("already_authorized"),
            "trade_ready": approval_payload.get("trade_ready"),
            "needs_approval": approval_payload.get("needs_approval"),
            "needs_activation": approval_payload.get("needs_activation"),
        }
        db.add(
            KellyOnboardingEvent(
                user_id=account.user_id,
                kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                polymarket_account_id=account.id,
                event_type="approval.completed",
                event_status="completed",
                idempotency_key=completed_idempotency_key,
                payload=completed_payload,
                error_code=None,
                error_message=approval_payload.get("last_error_message"),
            )
        )
        await self._maybe_add_onboarding_notification(
            db,
            account,
            event_type="approval.completed",
            event_status="completed",
            idempotency_key=completed_idempotency_key,
            payload=completed_payload,
            error_message=approval_payload.get("last_error_message"),
        )

        return await self._refresh_readiness(db, polymarket_account_id)

    async def _request_approval_for_user(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[str, object]:
        account = await self._get_polymarket_account(db, user_id)
        if account is None:
            raise ValueError("No Kelly Polymarket account is available for this user")

        await self._request_approval(db, int(account.id))
        return self._build_onboarding_view(
            await self._get_active_binding(db, user_id),
            await self._get_polymarket_account(db, user_id),
        )

    async def _request_activate_funds_for_user(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[str, object]:
        account = await self._get_polymarket_account(db, user_id)
        if account is None:
            raise ValueError("No Kelly Polymarket account is available for this user")

        requested_at = datetime.now(UTC)
        activate_requested_idempotency_key = f"kelly-onboarding:{account.id}:activate.requested:{requested_at.isoformat()}"
        db.add(
            KellyOnboardingEvent(
                user_id=account.user_id,
                kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                polymarket_account_id=account.id,
                event_type="activate.requested",
                event_status="pending",
                idempotency_key=activate_requested_idempotency_key,
                payload={
                    "funding_status": account.funding_status,
                    "trade_ready_status": account.trade_ready_status,
                    "last_error_code": account.last_error_code,
                },
            )
        )

        try:
            await self.custody_service.request_activate_funds(account)
        except Exception as exc:
            activate_failed_idempotency_key = f"kelly-onboarding:{account.id}:activate.failed:{requested_at.isoformat()}"
            activate_failed_payload = {
                "funding_status": account.funding_status,
                "trade_ready_status": account.trade_ready_status,
                "last_error_code": account.last_error_code,
            }
            db.add(
                KellyOnboardingEvent(
                    user_id=account.user_id,
                    kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                    polymarket_account_id=account.id,
                    event_type="activate.failed",
                    event_status="failed",
                    idempotency_key=activate_failed_idempotency_key,
                    payload=activate_failed_payload,
                    error_code="activate_failed",
                    error_message=str(exc),
                )
            )
            await self._maybe_add_onboarding_notification(
                db,
                account,
                event_type="activate.failed",
                event_status="failed",
                idempotency_key=activate_failed_idempotency_key,
                payload=activate_failed_payload,
                error_message=str(exc),
            )
            await db.commit()
            raise

        return self._build_onboarding_view(
            await self._get_active_binding(db, user_id),
            await self._get_polymarket_account(db, user_id),
        )

    async def _refresh_execution_authorization_for_user(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[str, object]:
        binding = await self._get_active_binding(db, user_id)
        account = await self._get_polymarket_account(db, user_id)
        if binding is None or account is None:
            raise ValueError("No Kelly Polymarket account is available for this user")
        if not binding.privy_wallet_id:
            raise ValueError("Kelly wallet is missing a Privy wallet id")

        authorized = await self.privy_wallet_service.is_session_signer_authorized(
            wallet_id=str(binding.privy_wallet_id),
            expected_wallet_address=str(binding.wallet_address),
        )
        setattr(
            account,
            "execution_auth_status",
            KellyExecutionAuthStatus.AUTHORIZED.value
            if authorized
            else KellyExecutionAuthStatus.NOT_AUTHORIZED.value,
        )
        await db.commit()
        return self._build_onboarding_view(binding, account)

    async def _request_withdrawal_for_user(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        destination_address: str,
        amount_usdc: float,
    ) -> dict[str, object]:
        account = await self._get_polymarket_account(db, user_id)
        if account is None:
            raise ValueError("No Kelly Polymarket account is available for this user")

        await self._ensure_account_clob_credentials(db, account)
        requested_at = datetime.now(UTC)
        withdraw_requested_idempotency_key = f"kelly-onboarding:{account.id}:withdraw.requested:{requested_at.isoformat()}"
        requested_payload = {
            "destination_address": destination_address,
            "amount_usdc": amount_usdc,
            "funding_status": account.funding_status,
            "trade_ready_status": account.trade_ready_status,
        }
        db.add(
            KellyOnboardingEvent(
                user_id=account.user_id,
                kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                polymarket_account_id=account.id,
                event_type="withdraw.requested",
                event_status="pending",
                idempotency_key=withdraw_requested_idempotency_key,
                payload=requested_payload,
            )
        )

        try:
            withdrawal_payload = await self.custody_service.request_withdrawal(
                account,
                destination_address=destination_address,
                amount_usdc=amount_usdc,
            )
        except Exception as exc:
            withdraw_failed_idempotency_key = f"kelly-onboarding:{account.id}:withdraw.failed:{requested_at.isoformat()}"
            failed_payload = {
                "destination_address": destination_address,
                "amount_usdc": amount_usdc,
            }
            db.add(
                KellyOnboardingEvent(
                    user_id=account.user_id,
                    kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                    polymarket_account_id=account.id,
                    event_type="withdraw.failed",
                    event_status="failed",
                    idempotency_key=withdraw_failed_idempotency_key,
                    payload=failed_payload,
                    error_code="withdraw_failed",
                    error_message=str(exc),
                )
            )
            await self._maybe_add_onboarding_notification(
                db,
                account,
                event_type="withdraw.failed",
                event_status="failed",
                idempotency_key=withdraw_failed_idempotency_key,
                payload=failed_payload,
                error_message=str(exc),
            )
            await db.commit()
            raise

        withdraw_completed_idempotency_key = f"kelly-onboarding:{account.id}:withdraw.completed:{requested_at.isoformat()}"
        db.add(
            KellyOnboardingEvent(
                user_id=account.user_id,
                kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                polymarket_account_id=account.id,
                event_type="withdraw.completed",
                event_status="completed",
                idempotency_key=withdraw_completed_idempotency_key,
                payload=withdrawal_payload,
            )
        )
        await self._maybe_add_onboarding_notification(
            db,
            account,
            event_type="withdraw.completed",
            event_status="completed",
            idempotency_key=withdraw_completed_idempotency_key,
            payload=withdrawal_payload,
            error_message=None,
        )
        await db.commit()

        refreshed_account = await self._refresh_readiness(db, int(account.id))
        binding = await self._get_active_binding(db, user_id)
        return {
            **withdrawal_payload,
            "onboarding": self._build_onboarding_view(binding, refreshed_account),
        }

    async def _get_session_signer_request_for_user(
        self,
        db: AsyncSession,
        user_id: int,
    ) -> dict[str, object]:
        binding = await self._get_active_binding(db, user_id)
        if binding is None:
            raise ValueError("No Kelly wallet is available for this user")
        if not binding.privy_wallet_id:
            raise ValueError("Kelly wallet is missing a Privy wallet id")

        signature_data = self.privy_wallet_service.build_add_session_signer_request(
            str(binding.privy_wallet_id)
        )
        return {
            "wallet_address": str(binding.wallet_address),
            "privy_wallet_id": str(binding.privy_wallet_id),
            "signer_id": signature_data["signer_id"],
            "request_url": signature_data["request_url"],
            "request_body": signature_data["request_body"],
            "authorization_signature": signature_data["authorization_signature"],
        }

    async def _preview_order_signature(
        self,
        db: AsyncSession,
        polymarket_account_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, object]:
        account = await self._get_polymarket_account_by_id(db, polymarket_account_id)
        if account is None:
            raise ValueError(f"Kelly Polymarket account {polymarket_account_id} not found")
        await self._ensure_account_clob_credentials(db, account)

        try:
            return await self.custody_service.preview_order_signature(
                account,
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )
        except ValueError as exc:
            if self._should_refresh_clob_credentials(exc):
                await self._ensure_account_clob_credentials(db, account, force_refresh=True)
                return await self.custody_service.preview_order_signature(
                    account,
                    token_id=token_id,
                    price=price,
                    size=size,
                    side=side,
                )
            raise

    async def _preview_order_signature_for_user(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, object]:
        account = await self._get_polymarket_account(db, user_id)
        if account is None:
            raise ValueError("No Kelly Polymarket account is available for this user")

        return await self._preview_order_signature(
            db,
            int(account.id),
            token_id=token_id,
            price=price,
            size=size,
            side=side,
        )

    async def _execute_order(
        self,
        db: AsyncSession,
        polymarket_account_id: int,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, Any]:
        account = await self._get_polymarket_account_by_id(db, polymarket_account_id)
        if account is None:
            raise ValueError(f"Kelly Polymarket account {polymarket_account_id} not found")
        await self._ensure_account_clob_credentials(db, account)
        return await self.custody_service.execute_order(
            account,
            token_id=token_id,
            price=price,
            size=size,
            side=side,
        )

    def _build_wallet_view(self, binding: KellyWalletBinding | None) -> dict[str, Any]:
        return {
            "frontend_status": self._project_frontend_status(binding, None),
            "wallet_status": self._wallet_status_value(binding),
            "wallet_address": None if binding is None else binding.wallet_address,
            "chain_id": None if binding is None else binding.chain_id,
            "wallet_provider": self.WALLET_PROVIDER if binding is None else binding.wallet_provider,
            "wallet_kind": self.WALLET_KIND if binding is None else binding.wallet_kind,
            "privy_wallet_id": None if binding is None else binding.privy_wallet_id,
        }

    def _build_wallet_list_view(
        self,
        bindings: list[KellyWalletBinding],
        accounts: dict[int, KellyPolymarketAccount] | None,
    ) -> dict[str, Any]:
        items = [
            self._build_wallet_list_item(
                binding,
                None if accounts is None else accounts.get(int(binding.id)),
            )
            for binding in bindings
        ]
        return {"items": items}

    def _build_wallet_list_item(
        self,
        binding: KellyWalletBinding,
        account: KellyPolymarketAccount | None,
    ) -> dict[str, Any]:
        wallet_payload = self._build_wallet_view(binding)
        return {
            "binding_id": int(binding.id),
            "is_active": bool(binding.is_active),
            "created_at": binding.created_at,
            "updated_at": binding.updated_at,
            "available_balance": (
                None
                if account is None or getattr(account, "collateral_ready_amount", None) is None
                else float(account.collateral_ready_amount)
            ),
            "total_value": (
                None
                if account is None or getattr(account, "collateral_ready_amount", None) is None
                else float(account.collateral_ready_amount)
            ),
            **wallet_payload,
            "enabled_status": None if account is None else account.enabled_status,
            "funding_status": None if account is None else account.funding_status,
            "trade_ready_status": None if account is None else account.trade_ready_status,
            "execution_auth_status": None if account is None else account.execution_auth_status,
        }

    @staticmethod
    def _build_general_settings_view(settings: KellyUserSettings) -> dict[str, Any]:
        return {
            "language": str(settings.language),
            "theme": str(settings.theme),
            "slippage_tolerance": str(settings.slippage_tolerance),
            "amount_per_transaction": float(settings.amount_per_transaction),
            "minimum_limit_usdc": float(settings.minimum_limit_usdc),
            "slippage_value": float(settings.slippage_value),
            "daily_trade_limit_usdc": float(settings.daily_trade_limit_usdc),
            "max_drawdown_percent": float(settings.max_drawdown_percent),
            "global_kill_switch": bool(settings.global_kill_switch),
        }

    @staticmethod
    def _build_copy_config_view(config: KellyCopyConfig) -> dict[str, Any]:
        return {
            "copy_mode": str(config.copy_mode),
            "conviction_filter": str(config.conviction_filter),
            "min_per_trade": float(config.min_per_trade),
            "max_per_trade": float(config.max_per_trade),
            "buy_cost_cap": float(config.buy_cost_cap),
            "max_price_deviation": float(config.max_price_deviation),
            "price_range_min": float(config.price_range_min),
            "price_range_max": float(config.price_range_max),
            "copy_sell": bool(config.copy_sell),
            "auto_tpsl": bool(config.auto_tpsl),
            "no_auto_sell": bool(config.no_auto_sell),
            "authorization_period_days": int(config.authorization_period_days),
            "auto_renew_authorization": bool(config.auto_renew_authorization),
            "remind_before_authorization_expire": bool(config.remind_before_authorization_expire),
        }

    def _build_copy_config_recommendation_view(self, config: KellyCopyConfig) -> dict[str, Any]:
        recommended = self._build_copy_config_view(config)
        return {
            "recommended_config": recommended,
            "rationale": [
                "Recommendation starts from your saved default copy config.",
                (
                    "Accepting an AI suggestion should overwrite your default config "
                    "rather than create a separate config source."
                ),
                "Each created task still stores a frozen config_snapshot for audit.",
            ],
        }

    @staticmethod
    def _build_telegram_binding_view(binding: KellyTelegramBinding | None) -> dict[str, Any]:
        if binding is None:
            return {
                "is_bound": False,
                "telegram_chat_id": None,
                "telegram_user_id": None,
                "telegram_username": None,
                "binding_status": None,
                "bound_at": None,
            }
        return {
            "is_bound": True,
            "telegram_chat_id": str(binding.telegram_chat_id),
            "telegram_user_id": None if binding.telegram_user_id is None else str(binding.telegram_user_id),
            "telegram_username": None if binding.telegram_username is None else str(binding.telegram_username),
            "binding_status": str(binding.binding_status),
            "bound_at": binding.bound_at,
        }

    @staticmethod
    def _build_telegram_preferences_view(prefs: KellyNotificationPreference) -> dict[str, Any]:
        return {
            "trade_alerts": bool(prefs.trade_alerts),
            "risk_alerts": bool(prefs.risk_alerts),
            "market_updates": bool(prefs.market_updates),
            "session_summaries": bool(prefs.session_summaries),
            "quiet_hours_from": str(prefs.quiet_hours_from),
            "quiet_hours_to": str(prefs.quiet_hours_to),
            "rate_limit": str(prefs.rate_limit),
        }

    def _build_history_item(self, record: dict[str, Any]) -> dict[str, Any]:
        raw_payload = record.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        event_type = str(record["event_type"])
        error_message = record.get("error_message")
        amount = self._extract_history_amount_from_payload(payload)
        transaction_hash = self._first_present(payload, "transaction_hash", "tx_hash")
        order_id = self._first_present(payload, "orderID", "orderId", "order_id")
        asset_symbol = self._first_present(payload, "asset_symbol", "collateral_symbol")
        price = self._extract_history_price(payload)
        return {
            "id": int(record["record_id"]),
            "type": self._history_type_label(event_type, payload),
            "status": self._history_status_label(str(record["event_status"])),
            "title": self._history_title(event_type),
            "description": self._history_description(event_type, payload, error_message),
            "occurred_at": record["occurred_at"],
            "market": self._history_market(payload),
            "outcome": self._history_outcome(payload),
            "wallet_binding_id": record.get("wallet_binding_id"),
            "transaction_hash": None if transaction_hash is None else str(transaction_hash),
            "tx_hash": None if transaction_hash is None else str(transaction_hash),
            "order_id": None if order_id is None else str(order_id),
            "amount": None if amount == Decimal("0") else float(amount),
            "price": None if price is None else float(price),
            "asset_symbol": None if asset_symbol is None else str(asset_symbol),
            "source": self._history_source_label(event_type, payload),
            "metadata": payload or None,
        }

    @staticmethod
    def _history_title(event_type: str) -> str:
        mapping = {
            "deposit.detected": "Deposit detected",
            "trade.ready": "Trade ready",
            "approval.requested": "Approval requested",
            "approval.completed": "Approval completed",
            "approval.failed": "Approval failed",
            "withdraw.requested": "Withdraw requested",
            "withdraw.completed": "Withdraw completed",
            "withdraw.failed": "Withdraw failed",
            "activate.requested": "Activate requested",
            "activate.failed": "Activate failed",
        }
        return mapping.get(event_type, event_type.replace(".", " ").replace("_", " ").title())

    @staticmethod
    def _history_description(event_type: str, payload: dict[str, Any], error_message: str | None) -> str:
        if error_message:
            return error_message
        if event_type == "copy_trade.failed":
            reason = payload.get("reason")
            if reason:
                return f"Copy trade failed: {reason}"
            return "Copy trade failed"
        if event_type == "deposit.detected":
            amount = payload.get("collateral_ready_amount")
            symbol = payload.get("collateral_symbol") or "USDC"
            return f"Deposit confirmed: {amount} {symbol}"
        if event_type == "withdraw.completed":
            return (
                f"Withdraw completed to {payload.get('destination_address')}"
                if payload.get("destination_address")
                else "Withdraw completed"
            )
        if event_type == "approval.completed":
            return "Approval flow completed"
        if event_type == "trade.ready":
            return "Account is ready to trade"
        return "Kelly account activity"

    def _extract_history_amount_from_payload(self, payload: dict[str, Any] | None) -> Decimal:
        payload = payload if isinstance(payload, dict) else {}
        for key in ("amount_usdc", "collateral_ready_amount", "makingAmount", "takingAmount", "amount"):
            value = payload.get(key)
            if value not in (None, ""):
                try:
                    return self._coerce_decimal_for_history(value)
                except Exception:
                    continue
        return Decimal("0")

    def _history_record_matches(
        self,
        record: dict[str, Any],
        *,
        event_type: str | None,
        status: str | None,
        wallet_binding_id: int | None,
        date_range: str,
    ) -> bool:
        occurred_at = record["occurred_at"]
        if date_range == "7d" and occurred_at < datetime.now(UTC) - timedelta(days=7):
            return False
        if date_range == "30d" and occurred_at < datetime.now(UTC) - timedelta(days=30):
            return False
        if wallet_binding_id is not None and record.get("wallet_binding_id") != wallet_binding_id:
            return False

        raw_payload = record.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        type_label = self._history_type_label(str(record["event_type"]), payload)
        if event_type and event_type not in {"all", ""}:
            if event_type == "buy_sell" and type_label not in {"BUY", "SELL", "COPY_BUY", "COPY_SELL"}:
                return False
            elif event_type == "transfer" and type_label != "TRANSFER":
                return False
            elif event_type not in {"buy_sell", "transfer"} and str(record["event_type"]) != event_type:
                return False

        if status and status.lower() not in {"all", ""}:
            if self._history_status_label(str(record["event_status"])).lower() != status.lower():
                return False
        return True

    @staticmethod
    def _history_status_label(event_status: str) -> str:
        lowered = event_status.lower()
        if lowered in {"completed", "authorized", "success", "succeeded"}:
            return "Success"
        if lowered in {"failed", "error"}:
            return "Failed"
        return "Pending"

    def _history_type_label(self, event_type: str, payload: dict[str, Any]) -> str:
        if event_type in {"copy_trade.executed", "copy_trade.failed", "copy_trade.queued"}:
            side = str(payload.get("side") or "BUY").upper()
            return f"COPY_{side}"
        if event_type.startswith("withdraw.") or event_type.startswith("deposit."):
            return "TRANSFER"
        if event_type.startswith("approval.") or event_type.startswith("trade.ready"):
            return "TRANSFER"
        if event_type.startswith("order.") and payload.get("side"):
            return str(payload.get("side")).upper()
        return event_type.replace(".", "_").upper()

    @staticmethod
    def _history_market(payload: dict[str, Any]) -> str | None:
        market = payload.get("market") or payload.get("market_name") or payload.get("question")
        return None if market in (None, "") else str(market)

    @staticmethod
    def _history_outcome(payload: dict[str, Any]) -> str | None:
        outcome = payload.get("outcome") or payload.get("side_label")
        return None if outcome in (None, "") else str(outcome)

    def _extract_history_price(self, payload: dict[str, Any]) -> Decimal | None:
        value = payload.get("price")
        if value in (None, ""):
            return None
        try:
            return self._coerce_decimal_for_history(value)
        except Exception:
            return None

    @staticmethod
    def _history_source_label(event_type: str, payload: dict[str, Any]) -> str:
        source = payload.get("source")
        if source not in (None, ""):
            return str(source)
        if event_type.startswith("copy_trade."):
            return "COPY_TASK"
        if event_type.startswith("withdraw.") or event_type.startswith("deposit."):
            return "TRANSFER"
        return "KELLY"

    @staticmethod
    def _coerce_decimal_for_history(value: Any) -> Decimal:
        return value if isinstance(value, Decimal) else Decimal(str(value))

    @staticmethod
    def _first_present(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = payload.get(key)
            if value is not None:
                return value
        return None

    def _build_onboarding_view(
        self,
        binding: KellyWalletBinding | None,
        account: KellyPolymarketAccount | None,
    ) -> dict[str, Any]:
        return {
            "frontend_status": self._project_frontend_status(binding, account),
            "wallet_status": self._wallet_status_value(binding),
            "enabled_status": None if account is None else account.enabled_status,
            "funding_status": None if account is None else account.funding_status,
            "trade_ready_status": None if account is None else account.trade_ready_status,
            "execution_auth_status": (
                KellyExecutionAuthStatus.NOT_AUTHORIZED.value
                if account is None
                else account.execution_auth_status
            ),
            "deposit_intent_snapshot": None if account is None else account.deposit_intent_snapshot,
            "deposit_intent_generated_at": (
                None if account is None else account.deposit_intent_generated_at
            ),
            "supported_assets_snapshot": None if account is None else account.supported_assets_snapshot,
            "can_request_approval": self._can_request_approval(account),
            "can_activate_funds": self._can_activate_funds(account),
            "can_preview_order": self._can_preview_order(account),
        }

    async def _build_assets_view(
        self,
        bindings: list[KellyWalletBinding],
        binding: KellyWalletBinding | None,
        account: KellyPolymarketAccount | None,
        accounts: dict[int, KellyPolymarketAccount] | None = None,
    ) -> dict[str, Any]:
        payload = self._build_onboarding_view(binding, account)
        available_balance = None
        last_synced_at = self._latest_assets_sync_at(account)
        positions_summary = {"active_positions_count": 0, "unrealized_pnl": 0.0, "positions_value": 0.0}
        if account is not None and account.collateral_ready_amount is not None:
            available_balance = float(account.collateral_ready_amount)
        if account is not None:
            raw_positions_summary = await self.custody_service.load_positions_summary(account)
            positions_summary = {
                "active_positions_count": int(raw_positions_summary.get("active_positions_count") or 0),
                "unrealized_pnl": float(raw_positions_summary.get("unrealized_pnl") or 0),
                "positions_value": float(raw_positions_summary.get("positions_value") or 0),
            }

        total_value = None
        if available_balance is not None:
            total_value = available_balance + float(positions_summary["positions_value"])

        wallet_items = self._build_wallet_list_view(bindings, accounts)["items"]
        active_wallet = next((item for item in wallet_items if item["is_active"]), None)
        if active_wallet is not None:
            active_wallet["available_balance"] = available_balance
            active_wallet["total_value"] = total_value

        payload.update(
            {
                "active_wallet": active_wallet,
                "wallets": wallet_items,
                "available_balance": available_balance,
                "total_value": total_value,
                "unrealized_pnl": positions_summary["unrealized_pnl"],
                "active_positions_count": positions_summary["active_positions_count"],
                "last_synced_at": last_synced_at,
                "can_withdraw": bool(available_balance and available_balance > 0),
            }
        )
        return payload

    @staticmethod
    def _latest_assets_sync_at(account: KellyPolymarketAccount | None) -> datetime | None:
        if account is None:
            return None

        candidates = [
            getattr(account, "deposit_last_checked_at", None),
            getattr(account, "clob_api_last_verified_at", None),
            getattr(account, "deposit_intent_generated_at", None),
            getattr(account, "updated_at", None),
            getattr(account, "created_at", None),
        ]
        available = [candidate for candidate in candidates if candidate is not None]
        return max(available, default=None)

    @classmethod
    def _wallet_status_value(cls, binding: KellyWalletBinding | None) -> str:
        if binding is None:
            return KellyWalletStatus.WALLET_MISSING.value
        return str(binding.wallet_status)

    @classmethod
    def _project_frontend_status(
        cls,
        binding: KellyWalletBinding | None,
        account: KellyPolymarketAccount | None,
    ) -> KellyFrontendStatus:
        if binding is None:
            return KellyFrontendStatus.CREATING

        wallet_status = cls._wallet_status_value(binding)
        if wallet_status in {
            KellyWalletStatus.WALLET_MISSING.value,
            KellyWalletStatus.WALLET_CREATING.value,
        }:
            return KellyFrontendStatus.CREATING
        if wallet_status == KellyWalletStatus.WALLET_FAILED.value:
            return KellyFrontendStatus.PROCESSING
        if account is None:
            return KellyFrontendStatus.CREATING

        if cls._is_frontend_trade_ready(account):
            return KellyFrontendStatus.TRADE_READY
        if account.funding_status == KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            return KellyFrontendStatus.PROCESSING
        if account.enabled_status == KellyPolymarketEnableStatus.ENABLED.value:
            return KellyFrontendStatus.AWAITING_DEPOSIT
        if account.enabled_status in {
            KellyPolymarketEnableStatus.NOT_ENABLED.value,
            KellyPolymarketEnableStatus.ENABLING.value,
        }:
            return KellyFrontendStatus.CREATING
        return KellyFrontendStatus.PROCESSING

    @staticmethod
    def _is_frontend_trade_ready(account: KellyPolymarketAccount) -> bool:
        return bool(
            str(account.trade_ready_status) == KellyTradeReadyStatus.TRADE_READY.value
            and str(account.execution_auth_status) == KellyExecutionAuthStatus.AUTHORIZED.value
        )

    @staticmethod
    def _can_request_approval(account: KellyPolymarketAccount | None) -> bool:
        if account is None:
            return False
        return (
            str(account.funding_status) == KellyFundingStatus.DEPOSIT_CONFIRMED.value
            and str(account.trade_ready_status) != KellyTradeReadyStatus.TRADE_READY.value
            and str(account.last_error_code or "") != "needs_activation"
        )

    @staticmethod
    def _can_activate_funds(account: KellyPolymarketAccount | None) -> bool:
        if account is None:
            return False
        return (
            str(account.funding_status) == KellyFundingStatus.DEPOSIT_CONFIRMED.value
            and str(account.last_error_code or "") == "needs_activation"
        )

    @staticmethod
    def _can_preview_order(account: KellyPolymarketAccount | None) -> bool:
        if account is None:
            return False
        return (
            str(account.trade_ready_status) == KellyTradeReadyStatus.TRADE_READY.value
            and str(account.execution_auth_status) == KellyExecutionAuthStatus.AUTHORIZED.value
        )

    @classmethod
    def _chain_id_for_wallet(cls, wallet: dict[str, Any]) -> int:
        chain_type = str(wallet.get("chain_type") or cls.CHAIN_TYPE).strip().lower()
        if chain_type == "ethereum":
            return cls.DEFAULT_CHAIN_ID
        return cls.DEFAULT_CHAIN_ID

    @staticmethod
    def _apply_account_updates(
        account: KellyPolymarketAccount,
        payload: dict[str, Any],
    ) -> None:
        for field, value in payload.items():
            setattr(account, field, value)

    def _should_refresh_clob_credentials(self, exc: Exception) -> bool:
        detector = getattr(self.custody_service, "_is_invalid_clob_credentials_error", None)
        if not callable(detector):
            return False
        try:
            result = detector(exc)
        except Exception:
            return False
        return result is True

    async def _ensure_account_clob_credentials(
        self,
        db: AsyncSession,
        account: KellyPolymarketAccount,
        *,
        force_refresh: bool = False,
    ) -> None:
        maybe_payload = self.custody_service.ensure_clob_credentials(
            account,
            force_refresh=force_refresh,
        )
        payload = await maybe_payload if isawaitable(maybe_payload) else maybe_payload
        if not isinstance(payload, dict) or not payload:
            return

        changed = False
        for field, value in payload.items():
            if getattr(account, field, None) != value:
                setattr(account, field, value)
                changed = True

        if not changed:
            return

        await db.commit()
        await db.refresh(account)

    async def _record_transition_events(
        self,
        db: AsyncSession,
        account: KellyPolymarketAccount,
        *,
        previous_funding_status: str,
        previous_trade_ready_status: str,
    ) -> None:
        if (
            previous_funding_status != KellyFundingStatus.DEPOSIT_CONFIRMED.value
            and account.funding_status == KellyFundingStatus.DEPOSIT_CONFIRMED.value
            and account.deposit_detected_at is not None
        ):
            idempotency_key = f"kelly-onboarding:{account.id}:deposit.detected"
            if not await self._event_exists(db, idempotency_key):
                payload = {
                    "funding_status": account.funding_status,
                    "deposit_detected_at": account.deposit_detected_at.isoformat(),
                    "collateral_symbol": account.collateral_symbol,
                    "collateral_ready_amount": self._string_or_none(
                        account.collateral_ready_amount
                    ),
                }
                db.add(
                    KellyOnboardingEvent(
                        user_id=account.user_id,
                        kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                        polymarket_account_id=account.id,
                        event_type="deposit.detected",
                        event_status="completed",
                        idempotency_key=idempotency_key,
                        payload=payload,
                        error_code=account.last_error_code,
                        error_message=account.last_error_message,
                    )
                )
                await self._maybe_add_onboarding_notification(
                    db,
                    account,
                    event_type="deposit.detected",
                    event_status="completed",
                    idempotency_key=idempotency_key,
                    payload=payload,
                    error_message=account.last_error_message,
                )

        if (
            previous_trade_ready_status != KellyTradeReadyStatus.TRADE_READY.value
            and account.trade_ready_status == KellyTradeReadyStatus.TRADE_READY.value
        ):
            idempotency_key = f"kelly-onboarding:{account.id}:trade.ready"
            if not await self._event_exists(db, idempotency_key):
                payload = {
                    "funding_status": account.funding_status,
                    "trade_ready_status": account.trade_ready_status,
                    "collateral_symbol": account.collateral_symbol,
                    "collateral_ready_amount": self._string_or_none(
                        account.collateral_ready_amount
                    ),
                }
                db.add(
                    KellyOnboardingEvent(
                        user_id=account.user_id,
                        kelly_wallet_binding_id=account.kelly_wallet_binding_id,
                        polymarket_account_id=account.id,
                        event_type="trade.ready",
                        event_status="completed",
                        idempotency_key=idempotency_key,
                        payload=payload,
                        error_code=account.last_error_code,
                        error_message=account.last_error_message,
                    )
                )
                await self._maybe_add_onboarding_notification(
                    db,
                    account,
                    event_type="trade.ready",
                    event_status="completed",
                    idempotency_key=idempotency_key,
                    payload=payload,
                    error_message=account.last_error_message,
                )

    @staticmethod
    async def _event_exists(db: AsyncSession, idempotency_key: str) -> bool:
        result = await db.execute(
            select(KellyOnboardingEvent.id).where(
                KellyOnboardingEvent.idempotency_key == idempotency_key
            )
        )
        return result.scalar_one_or_none() is not None

    @staticmethod
    def _has_terminal_failure(account: KellyPolymarketAccount) -> bool:
        return str(account.enabled_status) == KellyPolymarketEnableStatus.ENABLE_FAILED.value or str(
            account.funding_status
        ) == KellyFundingStatus.FUNDING_FAILED.value or str(
            account.trade_ready_status
        ) == KellyTradeReadyStatus.READINESS_FAILED.value

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value is None:
            return None
        return str(value)
