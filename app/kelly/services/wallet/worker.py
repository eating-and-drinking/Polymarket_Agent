"""Asynchronous Kelly onboarding worker triggered from Privy login."""

from __future__ import annotations

import asyncio
from typing import Callable, Optional

from app.core.config import settings
from app.kelly.enums import (
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
)
from app.kelly.services.wallet.wallet import KellyWalletService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class KellyOnboardingWorkerService:
    """Schedules one background Kelly onboarding task per user."""

    def __init__(
        self,
        wallet_service_factory: Callable[[], KellyWalletService] | None = None,
    ):
        self._wallet_service_factory = wallet_service_factory or KellyWalletService
        self._user_tasks: dict[int, asyncio.Task] = {}
        self._started = False

    async def start(self) -> None:
        """Mark the worker available for request-driven scheduling."""
        if self._started:
            return

        self._started = True
        logger.info(
            "Kelly onboarding worker started poll_interval=%s retry_interval=%s",
            settings.KELLY_ONBOARDING_POLL_INTERVAL_SECONDS,
            settings.KELLY_ONBOARDING_RETRY_INTERVAL_SECONDS,
        )

    async def stop(self) -> None:
        """Cancel in-flight onboarding tasks and wait for cleanup."""
        self._started = False

        tasks = list(self._user_tasks.values())
        for task in tasks:
            task.cancel()

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._user_tasks.clear()
        logger.info("Kelly onboarding worker stopped")

    def schedule_user(self, user_id: int) -> bool:
        """Schedule one onboarding task per user until the current run finishes."""
        if not settings.KELLY_ONBOARDING_ENABLED:
            logger.debug("Kelly onboarding skipped because worker is disabled user_id=%s", user_id)
            return False

        task = self._user_tasks.get(user_id)
        if task and not task.done():
            return False

        task = asyncio.create_task(self._run_user(user_id))
        self._user_tasks[user_id] = task
        task.add_done_callback(lambda finished: self._cleanup_task(user_id, finished))
        return True

    async def _run_user(self, user_id: int) -> None:
        """Run the Kelly onboarding flow without blocking the login request."""
        wallet_service = self._wallet_service_factory()

        while True:
            try:
                account = await wallet_service.initialize_polymarket_account(user_id)
                if self._should_refresh_active_state(account):
                    account = await wallet_service.refresh_readiness(int(account.id))

                if self._should_stop_polling(account):
                    logger.info("Kelly onboarding finished user_id=%s", user_id)
                    return

                if not self._should_continue_polling(account):
                    logger.info("Kelly onboarding parked user_id=%s", user_id)
                    return

                while self._started:
                    account = await wallet_service.refresh_readiness(int(account.id))
                    if self._should_stop_polling(account):
                        logger.info("Kelly onboarding finished user_id=%s", user_id)
                        return
                    if not self._should_continue_polling(account):
                        logger.info("Kelly onboarding parked user_id=%s", user_id)
                        return
                    await asyncio.sleep(settings.KELLY_ONBOARDING_POLL_INTERVAL_SECONDS)

                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Kelly onboarding run failed user_id=%s", user_id)

                if not self._started:
                    return

                try:
                    await asyncio.sleep(settings.KELLY_ONBOARDING_RETRY_INTERVAL_SECONDS)
                except asyncio.CancelledError:
                    raise

    @staticmethod
    def _should_stop_polling(account: object) -> bool:
        enabled_status = getattr(account, "enabled_status", None)
        funding_status = getattr(account, "funding_status", None)
        trade_ready_status = getattr(account, "trade_ready_status", None)

        if enabled_status == KellyPolymarketEnableStatus.ENABLE_FAILED.value:
            return True
        if funding_status == KellyFundingStatus.FUNDING_FAILED.value:
            return True
        if trade_ready_status in {
            KellyTradeReadyStatus.TRADE_READY.value,
            KellyTradeReadyStatus.READINESS_FAILED.value,
        }:
            return True
        return False

    @staticmethod
    def _should_continue_polling(account: object) -> bool:
        funding_status = getattr(account, "funding_status", None)
        trade_ready_status = getattr(account, "trade_ready_status", None)
        return (
            funding_status == KellyFundingStatus.DEPOSIT_CONFIRMED.value
            and trade_ready_status != KellyTradeReadyStatus.TRADE_READY.value
        )

    @staticmethod
    def _should_refresh_active_state(account: object) -> bool:
        enabled_status = getattr(account, "enabled_status", None)
        return (
            enabled_status == KellyPolymarketEnableStatus.ENABLED.value
            and not KellyOnboardingWorkerService._should_stop_polling(account)
        )

    def _cleanup_task(self, user_id: int, finished_task: asyncio.Task) -> None:
        """Only clear the tracked task if the callback belongs to the current entry."""
        current = self._user_tasks.get(user_id)
        if current is finished_task:
            self._user_tasks.pop(user_id, None)


_kelly_onboarding_worker_service: Optional[KellyOnboardingWorkerService] = None


def get_kelly_onboarding_worker_service() -> KellyOnboardingWorkerService:
    """Return the Kelly onboarding worker singleton."""
    global _kelly_onboarding_worker_service
    if _kelly_onboarding_worker_service is None:
        _kelly_onboarding_worker_service = KellyOnboardingWorkerService()
    return _kelly_onboarding_worker_service
