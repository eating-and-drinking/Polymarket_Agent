"""Shared notification delivery error sanitization helpers."""

from __future__ import annotations

import re

import httpx


def sanitize_delivery_error_message(exc: Exception) -> str:
    """Redact provider credentials from persisted delivery error text."""
    if isinstance(exc, httpx.HTTPStatusError):
        url = str(exc.request.url)
        sanitized_url = _sanitize_telegram_token(url)
        return (
            f"http_status_error status={exc.response.status_code} "
            f"method={exc.request.method} url={sanitized_url}"
        )
    if isinstance(exc, httpx.RequestError) and exc.request is not None:
        url = str(exc.request.url)
        sanitized_url = _sanitize_telegram_token(url)
        sanitized_message = _sanitize_telegram_token(str(exc))
        return (
            f"request_error method={exc.request.method} "
            f"url={sanitized_url} message={sanitized_message}"
        )

    return _sanitize_telegram_token(str(exc))


def _sanitize_telegram_token(value: str) -> str:
    sanitized = re.sub(r"/bot[^/\s]+", "/bot***", value)
    sanitized = re.sub(r"bot[0-9A-Za-z:_-]+", "bot***", sanitized)
    return sanitized
