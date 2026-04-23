"""Stable idempotency helpers for Kelly execution split flows."""

from __future__ import annotations

import hashlib


def build_execution_idempotency_key(
    kind: str,
    *,
    task_id: int | None = None,
    account_id: str | None = None,
    operation_key: str,
) -> str:
    """Build a stable idempotency key from business inputs."""

    raw = f"{kind}|task:{task_id or ''}|account:{account_id or ''}|{operation_key}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
