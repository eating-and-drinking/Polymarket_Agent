"""Executor account sync service."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from executor.models.account import ExecutorAccount
from executor.schemas.account import ExecutorAccountSyncRequest, ExecutorAccountSyncResponse


class ExecutorAccountService:
    """Create or update executor account mappings from Kelly sync payloads."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def sync_account(self, payload: ExecutorAccountSyncRequest) -> ExecutorAccountSyncResponse:
        existing = await self._find_existing_account(payload)
        if existing is None:
            execution_account_id = self._build_execution_account_id(payload)
            account = ExecutorAccount(
                user_id=payload.user_id,
                polymarket_account_id=payload.polymarket_account_id,
                wallet_binding_id=payload.wallet_binding_id,
                execution_provider=payload.execution_provider,
                execution_region=payload.execution_region,
                execution_account_id=execution_account_id,
                account_sync_status="synced",
                account_snapshot=payload.model_dump(mode="json"),
                credentials_version=payload.clob_credentials.credentials_version,
                last_synced_at=datetime.now(UTC),
                last_error_code=None,
                last_error_message=None,
            )
            self.db.add(account)
            await self.db.commit()
            await self.db.refresh(account)
        else:
            existing.user_id = payload.user_id
            existing.wallet_binding_id = payload.wallet_binding_id
            existing.execution_region = payload.execution_region
            existing.account_sync_status = "synced"
            existing.account_snapshot = payload.model_dump(mode="json")
            existing.credentials_version = payload.clob_credentials.credentials_version
            existing.last_synced_at = datetime.now(UTC)
            existing.last_error_code = None
            existing.last_error_message = None
            account = existing
            await self.db.commit()
            await self.db.refresh(account)

        return ExecutorAccountSyncResponse(
            request_id=payload.idempotency_key,
            execution_account_id=account.execution_account_id,
            account_sync_status=account.account_sync_status,
            credentials_version=account.credentials_version or payload.clob_credentials.credentials_version,
            idempotent_replay=False,
        )

    async def _find_existing_account(self, payload: ExecutorAccountSyncRequest) -> ExecutorAccount | None:
        result = await self.db.execute(
            select(ExecutorAccount).where(
                ExecutorAccount.polymarket_account_id == payload.polymarket_account_id,
                ExecutorAccount.execution_provider == payload.execution_provider,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _build_execution_account_id(payload: ExecutorAccountSyncRequest) -> str:
        raw = f"{payload.execution_provider}|{payload.user_id}|{payload.polymarket_account_id}|{payload.wallet_binding_id}"
        return f"uk_acc_{sha256(raw.encode('utf-8')).hexdigest()[:16]}"
