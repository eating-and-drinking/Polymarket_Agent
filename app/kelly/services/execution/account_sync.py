"""Account sync helpers for Kelly -> UK execution projection."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.kelly.models.execution import KellyExecutionAccount
from app.kelly.models.wallet import KellyPolymarketAccount, KellyWalletBinding
from app.kelly.services.execution.uk_client import KellyUKExecutionClient
from app.utils.encryption import encryption_service


class KellyExecutionAccountSyncService:
    """Build and send execution-account sync payloads to UK."""

    def __init__(self, uk_client: KellyUKExecutionClient | None = None, db: AsyncSession | None = None):
        self.uk_client = uk_client or KellyUKExecutionClient()
        self.db = db

    async def sync_account(
        self,
        *,
        user_id: int,
        wallet_binding: KellyWalletBinding,
        polymarket_account: KellyPolymarketAccount,
    ) -> dict[str, Any]:
        clob_credentials = self._clob_credentials_payload(polymarket_account)
        credentials_version = str(clob_credentials["credentials_version"])
        request = {
            "idempotency_key": f"kelly-account-sync-{user_id}-{polymarket_account.id}-{credentials_version}",
            "user_id": user_id,
            "polymarket_account_id": int(polymarket_account.id),
            "wallet_binding_id": int(wallet_binding.id),
            "execution_provider": "uk_polymarket",
            "execution_region": "uk",
            "account": {
                "privy_wallet_id": wallet_binding.privy_wallet_id,
                "privy_wallet_address": polymarket_account.privy_wallet_address,
                "polymarket_signer_address": polymarket_account.polymarket_signer_address,
                "polymarket_funder_address": polymarket_account.polymarket_funder_address,
                "signature_type": polymarket_account.signature_type,
                "enabled_status": polymarket_account.enabled_status,
                "funding_status": polymarket_account.funding_status,
                "trade_ready_status": polymarket_account.trade_ready_status,
                "execution_auth_status": polymarket_account.execution_auth_status,
            },
            "clob_credentials": clob_credentials,
        }
        response = await self.uk_client.sync_account(request)
        if self.db is not None:
            await self._upsert_local_execution_account(
                self.db,
                user_id=user_id,
                wallet_binding=wallet_binding,
                polymarket_account=polymarket_account,
                request=request,
                response=response,
                credentials_version=credentials_version,
            )
        return response

    async def _upsert_local_execution_account(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        wallet_binding: KellyWalletBinding,
        polymarket_account: KellyPolymarketAccount,
        request: dict[str, Any],
        response: dict[str, Any],
        credentials_version: str,
    ) -> KellyExecutionAccount:
        result = await session.execute(
            select(KellyExecutionAccount).where(
                KellyExecutionAccount.polymarket_account_id == int(polymarket_account.id),
                KellyExecutionAccount.execution_provider == "uk_polymarket",
            )
        )
        account = result.scalar_one_or_none()
        if account is None:
            account = KellyExecutionAccount(
                user_id=user_id,
                polymarket_account_id=int(polymarket_account.id),
                wallet_binding_id=int(wallet_binding.id),
                execution_provider="uk_polymarket",
                execution_region="uk",
            )
            session.add(account)

        account.execution_account_id = response.get("execution_account_id")
        account.account_sync_status = str(response.get("account_sync_status") or "synced")
        account.account_snapshot = jsonable_encoder(
            {
                "account": request.get("account") if isinstance(request.get("account"), dict) else {},
                "clob_credentials": (
                    request.get("clob_credentials") if isinstance(request.get("clob_credentials"), dict) else {}
                ),
            }
        )
        account.credentials_version = credentials_version
        account.last_error_code = response.get("last_error_code")
        account.last_error_message = response.get("last_error_message")
        account.last_synced_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(account)
        return account

    @staticmethod
    def _clob_credentials_payload(polymarket_account: KellyPolymarketAccount) -> dict[str, Any]:
        api_key = encryption_service.decrypt_if_needed(str(polymarket_account.clob_api_key or ""))
        api_secret = encryption_service.decrypt_if_needed(str(polymarket_account.clob_api_secret or ""))
        api_passphrase = encryption_service.decrypt_if_needed(str(polymarket_account.clob_api_passphrase or ""))
        raw = "|".join(
            [
                api_key,
                api_secret,
                api_passphrase,
                str(polymarket_account.clob_api_derived_at or ""),
                str(polymarket_account.clob_api_last_verified_at or ""),
            ]
        )
        return {
            "api_key": api_key,
            "api_secret": api_secret,
            "api_passphrase": api_passphrase,
            "derived_at": polymarket_account.clob_api_derived_at,
            "last_verified_at": polymarket_account.clob_api_last_verified_at,
            "credentials_version": f"clob-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}",
        }

    @staticmethod
    def _credentials_version(polymarket_account: KellyPolymarketAccount) -> str:
        return str(KellyExecutionAccountSyncService._clob_credentials_payload(polymarket_account)["credentials_version"])


class KellyExecutionAccountResolver:
    """Resolve the latest active execution-account mapping for a Kelly user."""

    def __init__(self, db: AsyncSession | None = None):
        self.db = db

    async def resolve_active_execution_account(
        self,
        *,
        user_id: int,
        provider: str = "uk_polymarket",
    ) -> KellyExecutionAccount | None:
        if self.db is not None:
            return await self._resolve_active_execution_account(self.db, user_id=user_id, provider=provider)
        async with AsyncSessionLocal() as session:
            return await self._resolve_active_execution_account(session, user_id=user_id, provider=provider)

    async def _resolve_active_execution_account(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        provider: str,
    ) -> KellyExecutionAccount | None:
        result = await session.execute(
            select(KellyExecutionAccount)
            .where(
                KellyExecutionAccount.user_id == user_id,
                KellyExecutionAccount.execution_provider == provider,
                KellyExecutionAccount.account_sync_status == "synced",
            )
            .order_by(
                desc(KellyExecutionAccount.last_synced_at),
                desc(KellyExecutionAccount.id),
            )
            .limit(1)
        )
        return result.scalar_one_or_none()
