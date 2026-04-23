"""Kelly order execution service backed by the Polymarket custody layer."""

from __future__ import annotations

from typing import Any

from app.kelly.services.execution.trade import KellyTradeExecutionAuditService
from app.kelly.services.wallet.wallet import KellyWalletService


class KellyOrderExecutionService:
    """Execute a concrete Kelly order for a copy task and record audit events."""

    def __init__(
        self,
        wallet_service: KellyWalletService | None = None,
        audit_service: KellyTradeExecutionAuditService | None = None,
    ):
        self.wallet_service = wallet_service or KellyWalletService()
        self.audit_service = audit_service or KellyTradeExecutionAuditService()

    async def execute_task_order(
        self,
        task_id: int,
        *,
        polymarket_account_id: int,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
        market: str | None = None,
        outcome: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Submit a real Kelly order and write the resulting execution event."""
        result = await self.wallet_service.execute_order(
            polymarket_account_id,
            token_id=token_id,
            price=price,
            size=size,
            side=side,
        )

        order_id = self._first_present(result, "orderID", "orderId", "order_id", "id")
        payload = {
            "side": side,
            "market": market,
            "outcome": outcome,
            "amount_usdc": round(price * size, 8),
            "price": price,
            "size": size,
            "token_id": token_id,
            "source": source or "COPY_TASK",
            "tx_hash": self._first_present(result, "transaction_hash", "tx_hash"),
        }
        await self.audit_service.record_trade_executed(
            task_id,
            order_id=None if order_id is None else str(order_id),
            payload=payload,
        )
        return result

    async def record_task_order_failure(
        self,
        task_id: int,
        *,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a failed Kelly order execution for a copy task."""
        return await self.audit_service.record_trade_failed(task_id, reason=reason, payload=payload)

    @staticmethod
    def _first_present(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = payload.get(key)
            if value not in (None, ""):
                return value
        return None
