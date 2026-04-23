#!/usr/bin/env python3

"""Live HTTP smoke client for the Kelly <-> executor split path."""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime

import httpx


def _utc_now() -> str:
    return datetime.now(tz=UTC).isoformat()


def _build_account_payload(user_id: int, polymarket_account_id: int, wallet_binding_id: int) -> dict:
    return {
        "idempotency_key": f"smoke-account-sync-{user_id}-{polymarket_account_id}",
        "user_id": user_id,
        "polymarket_account_id": polymarket_account_id,
        "wallet_binding_id": wallet_binding_id,
        "execution_provider": "uk_polymarket",
        "execution_region": "uk",
        "account": {
            "privy_wallet_id": f"privy-wallet-{user_id}",
            "privy_wallet_address": "0xabc123",
            "polymarket_signer_address": "0xsigner",
            "polymarket_funder_address": "0xfunder",
            "signature_type": 2,
            "enabled_status": "enabled",
            "funding_status": "deposit_confirmed",
            "trade_ready_status": "trade_ready",
            "execution_auth_status": "authorized",
        },
        "clob_credentials": {
            "api_key": "enc-key",
            "api_secret": "enc-secret",
            "api_passphrase": "enc-passphrase",
            "derived_at": _utc_now(),
            "last_verified_at": _utc_now(),
            "credentials_version": "clob-v3",
        },
    }


def _build_task_payload(user_id: int, kelly_task_id: int, execution_account_id: str) -> dict:
    return {
        "idempotency_key": f"smoke-task-sync-{user_id}-{kelly_task_id}",
        "user_id": user_id,
        "kelly_task_id": kelly_task_id,
        "execution_account_id": execution_account_id,
        "target_type": "wallet",
        "target_id": "0xsource_wallet",
        "task_status": "draft",
        "config_snapshot": {"copy_mode": "fixed_amount"},
    }


def _build_command_payload(user_id: int, kelly_task_id: int, suffix: str) -> dict:
    return {
        "idempotency_key": f"smoke-{suffix}-{user_id}-{kelly_task_id}",
        "user_id": user_id,
        "kelly_task_id": kelly_task_id,
    }


def _build_order_payload(user_id: int, kelly_task_id: int) -> dict:
    return {
        "idempotency_key": f"smoke-order-{user_id}-{kelly_task_id}",
        "user_id": user_id,
        "kelly_task_id": kelly_task_id,
        "source": "SMOKE",
        "order": {
            "token_id": "123456",
            "side": "SELL",
            "price": 0.41,
            "size": 12.5,
            "market_id": "mkt_001",
            "condition_id": "cond_001",
            "outcome": "YES",
        },
    }


def _print_json(label: str, payload: dict) -> None:
    print(f"\n[{label}]")
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor-base-url", default=os.getenv("EXECUTOR_BASE_URL", "http://127.0.0.1:8010"))
    parser.add_argument(
        "--executor-api-key",
        default=os.getenv("EXECUTOR_INTERNAL_API_KEY", "executor-internal-key-change-in-production"),
    )
    parser.add_argument("--user-id", type=int, default=int(os.getenv("SMOKE_USER_ID", "42")))
    parser.add_argument("--polymarket-account-id", type=int, default=int(os.getenv("SMOKE_ACCOUNT_ID", "77")))
    parser.add_argument("--wallet-binding-id", type=int, default=int(os.getenv("SMOKE_WALLET_BINDING_ID", "11")))
    parser.add_argument("--kelly-task-id", type=int, default=int(os.getenv("SMOKE_KELLY_TASK_ID", "301")))
    parser.add_argument("--timeout", type=float, default=float(os.getenv("SMOKE_HTTP_TIMEOUT_SECONDS", "10")))
    args = parser.parse_args()

    headers = {"X-API-Key": args.executor_api_key}
    with httpx.Client(base_url=args.executor_base_url.rstrip("/"), timeout=args.timeout, trust_env=True) as client:
        account_response = client.post(
            "/internal/execution/accounts/sync",
            headers=headers,
            json=_build_account_payload(args.user_id, args.polymarket_account_id, args.wallet_binding_id),
        )
        account_response.raise_for_status()
        account_payload = account_response.json()
        _print_json("account_sync", account_payload)

        execution_account_id = account_payload["execution_account_id"]
        task_response = client.post(
            "/internal/execution/tasks/sync",
            headers=headers,
            json=_build_task_payload(args.user_id, args.kelly_task_id, execution_account_id),
        )
        task_response.raise_for_status()
        task_payload = task_response.json()
        _print_json("task_sync", task_payload)

        execution_task_id = task_payload["execution_task_id"]
        start_response = client.post(
            f"/internal/execution/tasks/{execution_task_id}/commands/start",
            headers=headers,
            json=_build_command_payload(args.user_id, args.kelly_task_id, "start"),
        )
        start_response.raise_for_status()
        _print_json("start", start_response.json())

        order_response = client.post(
            f"/internal/execution/tasks/{execution_task_id}/orders",
            headers=headers,
            json=_build_order_payload(args.user_id, args.kelly_task_id),
        )
        order_response.raise_for_status()
        _print_json("order", order_response.json())

        task_summary = client.get(f"/internal/execution/tasks/{execution_task_id}", headers=headers)
        task_summary.raise_for_status()
        _print_json("task_summary", task_summary.json())

        task_events = client.get(f"/internal/execution/tasks/{execution_task_id}/events", headers=headers)
        task_events.raise_for_status()
        _print_json("task_events", task_events.json())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
