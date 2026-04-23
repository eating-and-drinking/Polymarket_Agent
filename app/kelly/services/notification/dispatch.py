"""Kelly notification delivery dispatch helpers."""

from __future__ import annotations

from typing import Any, Callable

import httpx

from app.core.config import settings
from app.kelly.models.notification import KellyNotification, KellyNotificationDelivery


class KellyTelegramDispatchService:
    """Send Kelly notifications to Telegram Bot API."""

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        api_base_url: str | None = None,
        timeout_seconds: float | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self.bot_token = bot_token if bot_token is not None else settings.KELLY_TELEGRAM_BOT_TOKEN
        self.api_base_url = (api_base_url or settings.KELLY_TELEGRAM_API_BASE_URL).rstrip("/")
        self.timeout_seconds = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else float(settings.KELLY_TELEGRAM_TIMEOUT_SECONDS)
        )
        self.http_client_factory = http_client_factory or self._default_http_client

    async def send_notification(
        self,
        notification: KellyNotification,
        delivery: KellyNotificationDelivery,
    ) -> dict[str, Any]:
        if not self.bot_token:
            raise ValueError("kelly telegram bot token is not configured")

        chat_id = str(delivery.target_snapshot or "").strip()
        if not chat_id:
            raise ValueError("telegram delivery target is missing")

        payload = {
            "chat_id": chat_id,
            "text": self._build_message(notification),
            "disable_web_page_preview": True,
        }

        async with self.http_client_factory() as client:
            response = await client.post(
                f"{self.api_base_url}/bot{self.bot_token}/sendMessage",
                json=payload,
            )
            response.raise_for_status()
            body = response.json()

        if not isinstance(body, dict) or not bool(body.get("ok")):
            raise ValueError(f"telegram api returned non-ok payload: {body}")

        result = body.get("result") if isinstance(body.get("result"), dict) else {}
        provider_message_id = result.get("message_id")
        if provider_message_id is None:
            raise ValueError(f"telegram api response missing message_id: {body}")

        return {
            "provider_message_id": str(provider_message_id),
            "provider_payload": body,
        }

    @staticmethod
    def _build_message(notification: KellyNotification) -> str:
        title = str(notification.title or "").strip()
        message = str(notification.message or "").strip()
        if title and message:
            return f"{title}\n{message}"
        return title or message or "Kelly notification"

    def _default_http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=True)
