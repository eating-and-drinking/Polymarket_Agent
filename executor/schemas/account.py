"""Executor account sync schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class ExecutorAccountIdentity(BaseModel):
    privy_wallet_id: str
    privy_wallet_address: str
    polymarket_signer_address: str | None = None
    polymarket_funder_address: str | None = None
    signature_type: int
    enabled_status: str
    funding_status: str
    trade_ready_status: str
    execution_auth_status: str


class ExecutorClobCredentials(BaseModel):
    api_key: str
    api_secret: str
    api_passphrase: str
    derived_at: datetime | None = None
    last_verified_at: datetime | None = None
    credentials_version: str


class ExecutorAccountSyncRequest(BaseModel):
    idempotency_key: str
    user_id: int
    polymarket_account_id: int
    wallet_binding_id: int
    execution_provider: str
    execution_region: str
    account: ExecutorAccountIdentity
    clob_credentials: ExecutorClobCredentials


class ExecutorAccountSyncResponse(BaseModel):
    request_id: str
    execution_account_id: str
    account_sync_status: str
    credentials_version: str
    idempotent_replay: bool = False
