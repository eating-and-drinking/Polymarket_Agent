"""Executor Polymarket provider backed by Kelly custody logic."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from executor.provider.order_executor import ExecutorPolymarketOrderExecutor


class ExecutorPolymarketProvider:
    """Submit Polymarket orders using a normalized account snapshot."""

    def __init__(
        self,
        custody_service: Any | None = None,
        order_executor=None,
    ):
        self.order_executor = order_executor or ExecutorPolymarketOrderExecutor(
            custody_service=custody_service
        ).execute

    async def submit_order(
        self,
        execution_task_id: str,
        payload: dict[str, Any],
        *,
        account_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del execution_task_id
        if not account_snapshot:
            raise ValueError("executor provider requires account snapshot")

        account = self._build_account_adapter(account_snapshot)
        order = payload["order"]
        if self.order_executor is not None:
            result = await self.order_executor(
                account,
                token_id=str(order["token_id"]),
                price=float(order["price"]),
                size=float(order["size"]),
                side=str(order["side"]),
            )
        else:
            result = await self.custody_service.execute_order(
                account,
                token_id=str(order["token_id"]),
                price=float(order["price"]),
                size=float(order["size"]),
                side=str(order["side"]),
            )
        return {
            "order_id": self._first_present(result, "orderID", "orderId", "order_id", "id"),
            "tx_hash": self._first_present(result, "transaction_hash", "tx_hash"),
            "executed_price": float(order["price"]),
            "executed_size": float(order["size"]),
        }

    async def get_order(
        self,
        execution_task_id: str,
        *,
        order_id: str,
        account_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del execution_task_id
        if not account_snapshot:
            raise ValueError("executor provider requires account snapshot")
        account = self._build_account_adapter(account_snapshot)
        if not hasattr(self.order_executor, "__self__") or self.order_executor.__self__ is None:
            raise ValueError("executor provider order executor is unavailable")
        executor = self.order_executor.__self__
        get_order = getattr(executor, "get_order", None)
        if not callable(get_order):
            raise ValueError("executor provider does not support order inspection")
        result = await get_order(account, order_id=order_id)
        return result if isinstance(result, dict) else {"result": result}

    @staticmethod
    def _build_account_adapter(account_snapshot: dict[str, Any]) -> SimpleNamespace:
        account = account_snapshot.get("account") if isinstance(account_snapshot.get("account"), dict) else {}
        creds = (
            account_snapshot.get("clob_credentials")
            if isinstance(account_snapshot.get("clob_credentials"), dict)
            else {}
        )
        return SimpleNamespace(
            privy_wallet_id=account.get("privy_wallet_id"),
            privy_wallet_address=account.get("privy_wallet_address"),
            polymarket_signer_address=account.get("polymarket_signer_address"),
            polymarket_funder_address=account.get("polymarket_funder_address"),
            signature_type=account.get("signature_type"),
            enabled_status=account.get("enabled_status"),
            funding_status=account.get("funding_status"),
            trade_ready_status=account.get("trade_ready_status"),
            execution_auth_status=account.get("execution_auth_status"),
            clob_api_key=creds.get("api_key"),
            clob_api_secret=creds.get("api_secret"),
            clob_api_passphrase=creds.get("api_passphrase"),
        )

    @staticmethod
    def _first_present(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return value
        return None
