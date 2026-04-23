"""Polymarket-specific custody normalization for the Kelly onboarding flow."""

from __future__ import annotations

import asyncio
import os
import re
from datetime import UTC, datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

import httpx
from eth_account.messages import _hash_eip191_message, encode_defunct
from hexbytes import HexBytes

_PROXY_ENV_KEYS = (
    "ALL_PROXY",
    "all_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
)


def _first_env(*keys: str) -> str | None:
    for key in keys:
        value = os.getenv(key, "").strip()
        if value:
            return value
    return None


def _import_py_clob_client():
    saved = {key: os.environ.get(key) for key in _PROXY_ENV_KEYS}
    try:
        for key in _PROXY_ENV_KEYS:
            os.environ.pop(key, None)
        import py_clob_client.http_helpers.helpers as imported_clob_helpers
        from py_clob_client.client import ClobClient as ImportedClobClient
        from py_clob_client.clob_types import (
            ApiCreds as ImportedApiCreds,
            AssetType as ImportedAssetType,
            BalanceAllowanceParams as ImportedBalanceAllowanceParams,
            OrderArgs as ImportedOrderArgs,
        )
        from py_clob_client.order_builder.builder import (
            OrderBuilder as ImportedClobOrderBuilder,
            ROUNDING_CONFIG as ImportedRoundingConfig,
        )

        return (
            imported_clob_helpers,
            ImportedClobClient,
            ImportedApiCreds,
            ImportedAssetType,
            ImportedBalanceAllowanceParams,
            ImportedOrderArgs,
            ImportedClobOrderBuilder,
            ImportedRoundingConfig,
        )
    except ImportError:  # pragma: no cover - optional runtime dependency
        return None, None, None, None, None, None, None, None
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


clob_helpers, ClobClient, ApiCreds, AssetType, BalanceAllowanceParams, OrderArgs, ClobOrderBuilder, ROUNDING_CONFIG = (
    _import_py_clob_client()
)

try:
    from py_order_utils.builders.order_builder import OrderBuilder as UtilsOrderBuilder
    from py_order_utils.model.order import OrderData
except ImportError:  # pragma: no cover - optional runtime dependency
    UtilsOrderBuilder = OrderData = None  # type: ignore[assignment]

try:
    from py_builder_relayer_client.client import RelayClient
    from py_builder_relayer_client.models import OperationType, SafeTransaction
    from py_builder_signing_sdk.config import BuilderConfig
    from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds
except ImportError:  # pragma: no cover - optional runtime dependency
    RelayClient = OperationType = SafeTransaction = BuilderConfig = BuilderApiKeyCreds = None  # type: ignore[assignment]

try:
    from web3 import Web3 as _Web3
except ImportError:  # pragma: no cover - optional runtime dependency
    Web3: Any = None
else:  # pragma: no cover - import alias normalization
    Web3 = _Web3

from app.kelly.enums import (
    KellyExecutionAuthStatus,
    KellyFundingStatus,
    KellyPolymarketEnableStatus,
    KellyTradeReadyStatus,
)
from app.services.privy.wallet_service import PrivyWalletService
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


@dataclass
class _PrivyRemoteSignerAdapter:
    wallet_id: str
    wallet_address: str
    chain_id: int
    service: PrivyWalletService

    def __post_init__(self) -> None:
        self.wallet_address = self.wallet_address.lower()

    def address(self) -> str:
        return self.wallet_address

    def get_chain_id(self) -> int:
        return self.chain_id

    def sign(self, message_hash: str) -> str:
        return self._sign_raw_hash_sync(message_hash)

    def sign_eip712_struct_hash(self, message_hash: str) -> str:
        signable = encode_defunct(HexBytes(message_hash))
        prefixed_hash = _hash_eip191_message(signable)
        return self._sign_raw_hash_sync("0x" + prefixed_hash.hex())

    def _sign_raw_hash_sync(self, message_hash: str) -> str:
        self.service._validate_config()
        url = f"{self.service.base_url}/v1/wallets/{self.wallet_id}/rpc"
        body = {
            "method": "secp256k1_sign",
            "params": {"hash": message_hash},
        }
        headers = self.service._build_headers(method="POST", url=url, body=body)

        http_proxy = _first_env("PRIVY_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("PRIVY_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        proxy = https_proxy or http_proxy or None

        with httpx.Client(timeout=20.0, http2=False, proxy=proxy, trust_env=False) as client:
            response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            result = response.json()

        signature_data = result.get("data") if isinstance(result, dict) else None
        if isinstance(signature_data, dict):
            signature = signature_data.get("signature")
        else:
            signature = signature_data or result.get("signature") or result.get("result")
        if not isinstance(signature, str) or not signature.startswith("0x"):
            raise ValueError("Privy secp256k1_sign returned invalid response")
        return signature


class PolymarketCustodyService:
    """Wrap provider-specific Polymarket custody details behind a Kelly-local seam."""

    SIGNATURE_TYPE = 2
    DEPOSIT_ENTRY_TYPE = "bridge_intent"
    DEFAULT_BRIDGE_URL = "https://bridge.polymarket.com"
    DEFAULT_CLOB_URL = "https://clob.polymarket.com"
    DEFAULT_DATA_API_URL = "https://data-api.polymarket.com"
    DEFAULT_COLLATERAL_SYMBOL = "USDC.e"
    DEFAULT_COLLATERAL_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
    DEFAULT_POLYGON_CHAIN_ID = 137
    DEFAULT_COLLATERAL_DECIMALS = 6
    ALLOWANCE_PENDING_MESSAGE = (
        "Collateral detected but allowance to the configured Polymarket spender is still zero."
    )
    SAFE_TRANSFER_RETRYABLE_ERRORS = {"GS026"}
    ERC20_ABI = [
        {
            "constant": True,
            "inputs": [{"name": "_owner", "type": "address"}],
            "name": "balanceOf",
            "outputs": [{"name": "balance", "type": "uint256"}],
            "type": "function",
        },
        {
            "constant": True,
            "inputs": [
                {"name": "_owner", "type": "address"},
                {"name": "_spender", "type": "address"},
            ],
            "name": "allowance",
            "outputs": [{"name": "remaining", "type": "uint256"}],
            "type": "function",
        },
        {
            "constant": True,
            "inputs": [],
            "name": "decimals",
            "outputs": [{"name": "", "type": "uint8"}],
            "type": "function",
        },
        {
            "constant": True,
            "inputs": [],
            "name": "symbol",
            "outputs": [{"name": "", "type": "string"}],
            "type": "function",
        },
    ]

    def __init__(
        self,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        clock: Callable[[], datetime] | None = None,
        funder_address: str | None = None,
    ):
        self._http_client_factory = http_client_factory or self._default_http_client
        self._clock = clock or self._utcnow
        configured_funder_source = (
            funder_address if funder_address is not None else os.getenv("POLYMARKET_FUNDER_ADDRESS", "")
        )
        configured_funder = configured_funder_source.strip()
        self._configured_funder = configured_funder.lower() if configured_funder else None

    async def enable_polymarket(self, privy_wallet_id: str, wallet_address: str) -> dict[str, Any]:
        """Normalize Polymarket enablement into a stable Kelly account payload."""
        signer_address = self._normalize_address(wallet_address)
        funder_address = await self._ensure_funder(privy_wallet_id, signer_address)
        provider_deposit_intent = await self._generate_deposit_intent(funder_address)
        provider_supported_assets = await self._load_supported_assets()
        generated_at = self._clock()

        return {
            "polymarket_signer_address": signer_address,
            "polymarket_funder_address": funder_address,
            "signature_type": self.SIGNATURE_TYPE,
            "enabled_status": KellyPolymarketEnableStatus.ENABLED.value,
            "funding_status": KellyFundingStatus.AWAITING_DEPOSIT.value,
            "trade_ready_status": KellyTradeReadyStatus.NOT_READY.value,
            "deposit_entry_type": self.DEPOSIT_ENTRY_TYPE,
            "deposit_intent_snapshot": self._normalize_deposit_intent_snapshot(
                funder_address,
                provider_deposit_intent,
            ),
            "supported_assets_snapshot": self._normalize_supported_assets_snapshot(
                provider_supported_assets,
            ),
            "deposit_intent_generated_at": generated_at,
        }

    async def refresh_deposit_status(self, account: Any) -> dict[str, Any]:
        """Project deposit detection from collateral balance into Kelly state fields."""
        checked_at = self._clock()
        deposit_snapshot = getattr(account, "deposit_intent_snapshot", None)
        deposit_address = None
        if isinstance(deposit_snapshot, dict):
            deposit_address = deposit_snapshot.get("deposit_address")

        bridge_status = await self._load_bridge_deposit_status(deposit_address)
        if bridge_status is not None:
            status_payload = self._normalize_bridge_status(bridge_status, checked_at)
            if status_payload is not None:
                return status_payload

        funder_address = self._normalize_address(
            getattr(account, "polymarket_funder_address", None)
            or getattr(account, "privy_wallet_address", None)
        )
        balance_result = await self._load_collateral_balance(funder_address)
        amount = self._coerce_decimal(balance_result.get("amount"))
        symbol = str(
            balance_result.get("symbol")
            or getattr(account, "collateral_symbol", None)
            or self.DEFAULT_COLLATERAL_SYMBOL
        )

        payload: dict[str, Any] = {
            "deposit_last_checked_at": checked_at,
            "collateral_symbol": symbol,
        }

        if amount > 0:
            payload.update(
                {
                    "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED.value,
                    "deposit_detected_at": getattr(account, "deposit_detected_at", None) or checked_at,
                    "collateral_ready_amount": amount,
                }
            )
            if bool(balance_result.get("needs_activation")):
                payload["last_error_code"] = "needs_activation"
                payload["last_error_message"] = str(
                    balance_result.get("last_error_message")
                    or "Deposit detected but funds still need activate funds before trading."
                )
            else:
                payload["last_error_code"] = None
                payload["last_error_message"] = None
            return payload

        if getattr(account, "funding_status", None) == KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            payload["funding_status"] = KellyFundingStatus.DEPOSIT_CONFIRMED.value
            payload["deposit_detected_at"] = getattr(account, "deposit_detected_at", None)
            return payload

        payload["funding_status"] = KellyFundingStatus.AWAITING_DEPOSIT.value
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            payload["last_error_code"] = None
            payload["last_error_message"] = None
        return payload

    async def refresh_trade_readiness(self, account: Any) -> dict[str, Any]:
        """Project approval/readiness checks into a stable Kelly frontend state."""
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            return {
                "trade_ready_status": KellyTradeReadyStatus.NOT_READY.value,
            }

        if getattr(account, "trade_ready_status", None) == KellyTradeReadyStatus.TRADE_READY.value:
            ready_payload: dict[str, Any] = {
                "trade_ready_status": KellyTradeReadyStatus.TRADE_READY.value,
                "last_error_code": None,
                "last_error_message": None,
            }
            if getattr(account, "collateral_ready_amount", None) is not None:
                ready_payload["collateral_ready_amount"] = self._coerce_decimal(
                    getattr(account, "collateral_ready_amount", None)
                )
            return ready_payload

        readiness = await self._ensure_allowance_and_readiness(account)
        payload: dict[str, Any] = {}

        available_balance = readiness.get("available_balance")
        if available_balance is not None:
            payload["collateral_ready_amount"] = self._coerce_decimal(available_balance)

        if bool(readiness.get("trade_ready")):
            payload["trade_ready_status"] = KellyTradeReadyStatus.TRADE_READY.value
            payload["last_error_code"] = None
            payload["last_error_message"] = None
            return payload

        if bool(readiness.get("needs_activation")):
            payload["trade_ready_status"] = KellyTradeReadyStatus.APPROVING.value
            payload["last_error_code"] = "needs_activation"
            payload["last_error_message"] = str(
                readiness.get("last_error_message")
                or "Deposit detected but funds still need activate funds before trading."
            )
            return payload

        if bool(readiness.get("needs_approval")):
            payload["trade_ready_status"] = KellyTradeReadyStatus.APPROVING.value
            payload["last_error_code"] = None
            payload["last_error_message"] = readiness.get("last_error_message")
            return payload

        payload["trade_ready_status"] = KellyTradeReadyStatus.NOT_READY.value
        payload["last_error_code"] = None
        payload["last_error_message"] = readiness.get("last_error_message")
        return payload

    async def request_approval(self, account: Any) -> dict[str, Any]:
        """Attempt the lowest-risk approval path and return a post-write readiness snapshot."""
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            raise ValueError("Approval requires deposit_confirmed funding state")
        if getattr(account, "last_error_code", None) == "needs_activation":
            raise ValueError("Approval is blocked until activate funds is resolved")
        if not self._has_clob_write_config(account):
            raise ValueError("Approval write path is unavailable without CLOB credentials and wallet context")

        before_snapshot = await self._load_clob_balance_allowance(account)
        if before_snapshot is not None:
            before_readiness = self._normalize_allowance_readiness(before_snapshot)
            if before_readiness.get("trade_ready"):
                return {
                    "approval_attempted": False,
                    "already_authorized": True,
                    **before_readiness,
                }

        try:
            update_result = await asyncio.to_thread(self._update_clob_balance_allowance, account)
        except Exception as exc:
            if self._is_invalid_clob_credentials_error(exc):
                raise ValueError("Polymarket CLOB credentials are invalid or expired") from exc
            raise ValueError("Polymarket approval request failed") from exc

        after_snapshot = await self._load_clob_balance_allowance(account)
        if after_snapshot is None:
            return {
                "approval_attempted": True,
                "already_authorized": False,
                "trade_ready": False,
                "needs_approval": True,
                "needs_activation": False,
                "last_error_message": "Approval attempted but post-write allowance verification was unavailable.",
                "approval_result": update_result,
            }

        return {
            "approval_attempted": True,
            "already_authorized": False,
            **self._normalize_allowance_readiness(after_snapshot),
            "approval_result": update_result,
        }

    async def request_withdrawal(
        self,
        account: Any,
        *,
        destination_address: str,
        amount_usdc: float,
    ) -> dict[str, Any]:
        """Transfer collateral out from the Kelly safe to a destination address."""
        if amount_usdc <= 0:
            raise ValueError("Withdrawal amount must be positive")
        if not destination_address:
            raise ValueError("destination_address is required")
        if not self._has_clob_write_config(account):
            raise ValueError("Withdrawal write path is unavailable without wallet context")

        result = await asyncio.to_thread(
            self._execute_withdrawal_transfer,
            account,
            self._normalize_address(destination_address),
            amount_usdc,
        )
        return result

    async def load_positions_summary(self, account: Any) -> dict[str, Any]:
        """Read current Polymarket position summary for the account funder."""
        funder_address = self._normalize_address(
            getattr(account, "polymarket_funder_address", None)
            or getattr(account, "privy_wallet_address", None)
        )
        if not funder_address:
            return self._empty_positions_summary()

        url = f"{self._data_api_url()}/positions"
        client = self._http_client_factory()
        close_client = False
        if isinstance(client, httpx.AsyncClient):
            close_client = True
        try:
            response = await client.get(  # type: ignore[union-attr]
                url,
                params={"user": funder_address, "sizeThreshold": 0},
                timeout=20.0,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception:
            logger.warning(
                "Polymarket positions summary failed: funder=%s",
                funder_address,
                exc_info=True,
            )
            return self._empty_positions_summary()
        finally:
            if close_client:
                await client.aclose()  # type: ignore[union-attr]

        if not isinstance(payload, list):
            return self._empty_positions_summary()

        active_positions = []
        unrealized_pnl = Decimal("0")
        total_positions_value = Decimal("0")
        for item in payload:
            if not isinstance(item, dict):
                continue
            size = self._coerce_decimal(item.get("size"))
            if size <= 0:
                continue
            active_positions.append(item)
            total_positions_value += self._coerce_decimal(item.get("currentValue"))
            if item.get("cashPnl") is not None:
                unrealized_pnl += self._coerce_decimal(item.get("cashPnl"))
            else:
                unrealized_pnl += (
                    self._coerce_decimal(item.get("currentValue"))
                    - self._coerce_decimal(item.get("initialValue"))
                )

        return {
            "active_positions_count": len(active_positions),
            "unrealized_pnl": unrealized_pnl,
            "positions_value": total_positions_value,
        }

    async def request_activate_funds(self, account: Any) -> dict[str, Any]:
        """Controlled activate-funds preflight. Real write path remains intentionally deferred."""
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            raise ValueError("Activate funds requires deposit_confirmed funding state")
        if getattr(account, "last_error_code", None) != "needs_activation":
            raise ValueError("Activate funds is only available when needs_activation is present")
        raise NotImplementedError("Activate funds execution path is not implemented yet")

    async def preview_order_signature(
        self,
        account: Any,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, Any]:
        """Build a local order/signature preview without posting a real order."""
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            raise ValueError("Order preview requires deposit_confirmed funding state")
        if getattr(account, "last_error_code", None) == "needs_activation":
            raise ValueError("Order preview is blocked until activate funds is resolved")
        if getattr(account, "trade_ready_status", None) != KellyTradeReadyStatus.TRADE_READY.value:
            raise ValueError("Order preview requires trade_ready status")
        if not self._has_clob_write_config(account):
            raise ValueError("Order preview is unavailable without CLOB credentials and wallet context")
        if not token_id:
            raise ValueError("token_id is required")

        try:
            return await asyncio.to_thread(
                self._build_order_preview,
                account,
                token_id,
                price,
                size,
                side,
            )
        except Exception as exc:
            if self._is_invalid_clob_credentials_error(exc):
                raise ValueError("Polymarket CLOB credentials are invalid or expired") from exc
            raise

    async def execute_order(
        self,
        account: Any,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str = "BUY",
    ) -> dict[str, Any]:
        """Create and post a real Polymarket order for a Kelly account."""
        if getattr(account, "funding_status", None) != KellyFundingStatus.DEPOSIT_CONFIRMED.value:
            raise ValueError("Order execution requires deposit_confirmed funding state")
        if getattr(account, "execution_auth_status", None) != KellyExecutionAuthStatus.AUTHORIZED.value:
            raise ValueError("Order execution requires authorized execution status")
        if getattr(account, "last_error_code", None) == "needs_activation":
            raise ValueError("Order execution is blocked until activate funds is resolved")
        if getattr(account, "trade_ready_status", None) != KellyTradeReadyStatus.TRADE_READY.value:
            raise ValueError("Order execution requires trade_ready status")
        if not self._has_clob_write_config(account):
            raise ValueError("Order execution is unavailable without CLOB credentials and wallet context")
        if not token_id:
            raise ValueError("token_id is required")

        try:
            return await asyncio.to_thread(
                self._create_and_post_order,
                account,
                token_id,
                price,
                size,
                side,
            )
        except Exception as exc:
            if self._is_invalid_clob_credentials_error(exc):
                raise ValueError("Polymarket CLOB credentials are invalid or expired") from exc
            raise

    async def _ensure_funder(self, privy_wallet_id: str, wallet_address: str) -> str:
        """Resolve the signer's actual Polymarket funder/safe instead of reusing a stale global one."""
        signer_address = self._normalize_address(wallet_address)
        derived_funder = await asyncio.to_thread(
            self._derive_expected_funder_address,
            privy_wallet_id,
            signer_address,
        )
        if derived_funder:
            if self._configured_funder and self._configured_funder != derived_funder:
                logger.warning(
                    "Configured Polymarket funder mismatches current Kelly signer; "
                    "using derived safe instead: configured=%s derived=%s signer=%s",
                    self._configured_funder,
                    derived_funder,
                    signer_address,
                )
            return derived_funder

        if self._configured_funder:
            return self._configured_funder
        return signer_address

    def _derive_expected_funder_address(
        self,
        privy_wallet_id: str,
        wallet_address: str,
    ) -> str | None:
        if RelayClient is None or BuilderConfig is None or BuilderApiKeyCreds is None:
            return None

        builder_key = os.getenv("POLYMARKET_BUILDER_API_KEY", "").strip()
        builder_secret = os.getenv("POLYMARKET_BUILDER_API_SECRET", "").strip()
        builder_passphrase = os.getenv("POLYMARKET_BUILDER_API_PASSPHRASE", "").strip()
        if not builder_key or not builder_secret or not builder_passphrase:
            return None

        relayer_url = os.getenv("POLYMARKET_RELAYER_HOST", "https://relayer-v2.polymarket.com")
        builder_config = BuilderConfig(
            local_builder_creds=BuilderApiKeyCreds(
                key=builder_key,
                secret=builder_secret,
                passphrase=builder_passphrase,
            )
        )
        client = RelayClient(
            relayer_url=relayer_url,
            chain_id=self._polygon_chain_id(),
            builder_config=builder_config,
        )
        client.signer = _PrivyRemoteSignerAdapter(
            wallet_id=privy_wallet_id,
            wallet_address=wallet_address,
            chain_id=self._polygon_chain_id(),
            service=PrivyWalletService(),
        )
        try:
            return self._normalize_address(client.get_expected_safe())
        except Exception:
            logger.warning(
                "Failed to derive Polymarket expected safe; falling back to configured funder: wallet_id=%s signer=%s",
                privy_wallet_id,
                wallet_address,
                exc_info=True,
            )
            return None

    def _build_relayer_client(self, account: Any) -> Any:
        if RelayClient is None or BuilderConfig is None or BuilderApiKeyCreds is None:
            raise RuntimeError("py_builder_relayer_client is not installed")

        builder_key = os.getenv("POLYMARKET_BUILDER_API_KEY", "").strip()
        builder_secret = os.getenv("POLYMARKET_BUILDER_API_SECRET", "").strip()
        builder_passphrase = os.getenv("POLYMARKET_BUILDER_API_PASSPHRASE", "").strip()
        if not builder_key or not builder_secret or not builder_passphrase:
            raise ValueError("Builder credentials are required for withdrawal")

        wallet_id = str(getattr(account, "privy_wallet_id", "") or "").strip()
        signer_address = self._normalize_address(
            getattr(account, "polymarket_signer_address", None)
            or getattr(account, "privy_wallet_address", None)
        )

        client = RelayClient(
            relayer_url=os.getenv("POLYMARKET_RELAYER_HOST", "https://relayer-v2.polymarket.com"),
            chain_id=self._polygon_chain_id(),
            builder_config=BuilderConfig(
                local_builder_creds=BuilderApiKeyCreds(
                    key=builder_key,
                    secret=builder_secret,
                    passphrase=builder_passphrase,
                )
            ),
        )
        client.signer = _PrivyRemoteSignerAdapter(
            wallet_id=wallet_id,
            wallet_address=signer_address,
            chain_id=self._polygon_chain_id(),
            service=PrivyWalletService(),
        )
        return client

    def _execute_withdrawal_transfer(
        self,
        account: Any,
        destination_address: str,
        amount_usdc: float,
    ) -> dict[str, Any]:
        amount_raw = int(Decimal(str(amount_usdc)) * (Decimal(10) ** self.DEFAULT_COLLATERAL_DECIMALS))
        if amount_raw <= 0:
            raise ValueError("Withdrawal amount is too small")

        last_error: str | None = None
        for attempt in range(2):
            client = self._build_relayer_client(account)
            transaction = SafeTransaction(
                to=Web3.to_checksum_address(self._collateral_address()),
                operation=OperationType.Call,
                data=self._encode_erc20_transfer(destination_address, amount_raw),
                value="0",
            )
            result = client.execute(
                [transaction],
                metadata=f"kelly-withdraw:{amount_usdc}:{destination_address}:attempt-{attempt + 1}",
            )
            wait_result = result.wait()
            if wait_result:
                return {
                    "destination_address": destination_address,
                    "amount_usdc": amount_usdc,
                    "transaction_id": result.transaction_id,
                    "transaction_hash": result.transaction_hash,
                    "retry_count": attempt,
                }

            last_error = self._extract_safe_revert_reason(result.transaction_hash)
            if last_error in self.SAFE_TRANSFER_RETRYABLE_ERRORS and attempt == 0:
                continue
            break

        raise ValueError(
            "Kelly withdrawal failed"
            if last_error is None
            else f"Kelly withdrawal failed: {last_error}"
        )

    async def ensure_clob_credentials(
        self,
        account: Any,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        if not force_refresh:
            existing = self._account_clob_creds(account)
            if existing is not None:
                return None

        if not getattr(account, "privy_wallet_id", None):
            return None

        derived = await asyncio.to_thread(self._derive_clob_credentials, account)
        now = self._clock()
        return {
            "clob_api_key": encryption_service.encrypt(derived["api_key"]),
            "clob_api_secret": encryption_service.encrypt(derived["api_secret"]),
            "clob_api_passphrase": encryption_service.encrypt(derived["api_passphrase"]),
            "clob_api_derived_at": now,
            "clob_api_last_verified_at": now,
        }

    async def _generate_deposit_intent(self, funder_address: str) -> dict[str, Any]:
        response = await self._bridge_request("POST", "/deposit", json={"address": funder_address})
        if not isinstance(response, dict):
            raise ValueError("Unexpected Polymarket deposit response shape")
        return response

    async def _load_bridge_deposit_status(self, deposit_address: str | None) -> dict[str, Any] | None:
        if not deposit_address:
            return None
        try:
            response = await self._bridge_request("GET", f"/status/{deposit_address}")
        except Exception:
            logger.warning(
                "Polymarket bridge status inspection failed for deposit address=%s",
                deposit_address,
                exc_info=True,
            )
            return None
        return response if isinstance(response, dict) else None

    async def _load_supported_assets(self) -> list[dict[str, Any]]:
        response = await self._bridge_request("GET", "/supported-assets")
        assets: Any = response
        if isinstance(response, dict):
            assets = response.get("assets") or response.get("data") or response.get("supportedAssets") or []
        if not isinstance(assets, list):
            logger.warning("Unexpected supported-assets response shape: %s", type(response).__name__)
            return []
        return [asset for asset in assets if isinstance(asset, dict)]

    def _normalize_deposit_intent_snapshot(
        self,
        funder_address: str,
        provider_snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        """Collapse provider-specific bridge output into a Kelly-owned snapshot contract."""
        address_payload = provider_snapshot.get("address")
        evm_payload = provider_snapshot.get("evm")
        if evm_payload is None and isinstance(address_payload, dict):
            evm_payload = address_payload.get("evm")
        deposit_address = self._first_present(
            provider_snapshot,
            "deposit_address",
            "depositAddress",
        )
        if deposit_address is None and isinstance(address_payload, dict):
            deposit_address = self._first_present(
                address_payload,
                "deposit_address",
                "depositAddress",
                "address",
                "evm",
            )
        if deposit_address is None and isinstance(evm_payload, dict):
            deposit_address = self._first_present(
                evm_payload,
                "deposit_address",
                "depositAddress",
                "address",
            )
        if deposit_address is None and isinstance(evm_payload, str):
            deposit_address = evm_payload

        chain_id = self._coerce_int(
            self._first_present(provider_snapshot, "deposit_chain_id", "chain_id", "chainId")
        )
        if chain_id is None and isinstance(evm_payload, dict):
            chain_id = self._coerce_int(
                self._first_present(evm_payload, "deposit_chain_id", "chain_id", "chainId")
            )

        deposit_network = self._normalize_network_name(
            self._first_present(provider_snapshot, "deposit_network", "network", "chain")
        )
        if deposit_network is None and isinstance(evm_payload, dict):
            deposit_network = self._normalize_network_name(
                self._first_present(evm_payload, "deposit_network", "network", "chain")
            )
        if deposit_network is None and chain_id is not None:
            deposit_network = self._network_from_chain_id(chain_id)

        return {
            "funder_address": self._normalize_address(funder_address),
            "deposit_address": None if deposit_address is None else str(deposit_address),
            "deposit_network": deposit_network,
            "deposit_chain_id": chain_id,
            "deposit_addresses": {
                key: str(value)
                for key, value in (address_payload.items() if isinstance(address_payload, dict) else [])
                if value not in (None, "")
            } or None,
            "note": self._string_or_none(provider_snapshot.get("note")),
        }

    def _normalize_supported_assets_snapshot(
        self,
        provider_assets: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Persist only the Kelly-stable asset fields the onboarding UI needs."""
        normalized_assets: list[dict[str, Any]] = []
        for asset in provider_assets:
            token_payload = asset.get("token") if isinstance(asset, dict) else None
            normalized_assets.append(
                {
                    "asset_symbol": self._string_or_none(
                        self._first_present(asset, "asset_symbol", "symbol", "asset", "ticker")
                        or (
                            self._first_present(token_payload, "symbol")
                            if isinstance(token_payload, dict)
                            else None
                        )
                    ),
                    "network": self._normalize_network_name(
                        self._first_present(asset, "network", "chain", "blockchain", "chainName")
                        or (
                            self._first_present(asset, "chainName")
                            if isinstance(asset, dict)
                            else None
                        )
                    ),
                    "minimum_deposit_amount": self._string_or_none(
                        self._first_present(
                            asset,
                            "minimum_deposit_amount",
                            "min_amount",
                            "minAmount",
                            "minimumAmount",
                            "minCheckoutUsd",
                        )
                    )
                    or None,
                    "asset_address": self._string_or_none(
                        self._first_present(token_payload, "address")
                        if isinstance(token_payload, dict)
                        else None
                    ),
                    "asset_name": self._string_or_none(
                        self._first_present(token_payload, "name")
                        if isinstance(token_payload, dict)
                        else None
                    ),
                    "asset_decimals": self._coerce_int(
                        self._first_present(token_payload, "decimals")
                        if isinstance(token_payload, dict)
                        else None
                    ),
                    "chain_id": self._coerce_int(self._first_present(asset, "chainId", "chain_id")),
                }
            )
        return normalized_assets

    def _normalize_bridge_status(
        self,
        status_snapshot: dict[str, Any],
        checked_at: datetime,
    ) -> dict[str, Any] | None:
        transactions = status_snapshot.get("transactions")
        if not isinstance(transactions, list) or not transactions:
            return None

        normalized_transactions = [tx for tx in transactions if isinstance(tx, dict)]
        if not normalized_transactions:
            return None

        terminal_failed = next((tx for tx in normalized_transactions if tx.get("status") == "FAILED"), None)
        if terminal_failed is not None:
            return {
                "funding_status": KellyFundingStatus.FUNDING_FAILED.value,
                "deposit_last_checked_at": checked_at,
                "last_error_code": "bridge_failed",
                "last_error_message": "Bridge deposit failed according to Polymarket status.",
            }

        completed = next((tx for tx in normalized_transactions if tx.get("status") == "COMPLETED"), None)
        if completed is not None:
            detected_at = self._millis_to_datetime(completed.get("createdTimeMs")) or checked_at
            return {
                "funding_status": KellyFundingStatus.DEPOSIT_CONFIRMED.value,
                "deposit_last_checked_at": checked_at,
                "deposit_detected_at": detected_at,
                "last_error_code": None,
                "last_error_message": None,
            }

        return {
            "funding_status": KellyFundingStatus.DEPOSIT_DETECTING.value,
            "deposit_last_checked_at": checked_at,
            "last_error_code": None,
            "last_error_message": None,
        }

    async def _load_collateral_balance(self, funder_address: str) -> dict[str, Any]:
        """Read Polygon collateral balance when configured, else preserve the zero-risk fallback."""
        rpc_url = self._polygon_rpc_url()
        if not rpc_url:
            logger.info(
                "Polymarket balance refresh fallback used without Polygon RPC: funder=%s",
                funder_address,
            )
            return self._empty_balance_result()

        try:
            token_state = await asyncio.to_thread(
                self._read_polygon_collateral_state,
                funder_address,
                self._collateral_address(),
                None,
            )
        except Exception:
            logger.warning(
                "Polymarket balance refresh failed; keeping conservative fallback: funder=%s",
                funder_address,
                exc_info=True,
            )
            return self._empty_balance_result()

        return {
            "amount": self._to_token_amount(
                token_state.get("balance_raw"),
                token_state.get("decimals"),
            ),
            "symbol": str(token_state.get("symbol") or self.DEFAULT_COLLATERAL_SYMBOL),
            "needs_activation": False,
            "last_error_message": None,
        }

    async def _ensure_allowance_and_readiness(self, account: Any) -> dict[str, Any]:
        """Inspect real read-only allowance signals when configured, else keep the safe fallback."""
        clob_snapshot = await self._load_clob_balance_allowance(account)
        if clob_snapshot is not None:
            return self._normalize_allowance_readiness(clob_snapshot)

        rpc_url = self._polygon_rpc_url()
        spender_address = self._allowance_spender()
        if not rpc_url or not spender_address:
            logger.info(
                "Polymarket readiness fallback used without allowance read config: account_id=%s",
                getattr(account, "id", None),
            )
            return self._empty_readiness_result()

        funder_address = self._normalize_address(
            getattr(account, "polymarket_funder_address", None)
            or getattr(account, "privy_wallet_address", None)
        )
        try:
            token_state = await asyncio.to_thread(
                self._read_polygon_collateral_state,
                funder_address,
                self._collateral_address(),
                spender_address,
            )
        except Exception:
            logger.warning(
                "Polymarket allowance inspection failed; keeping conservative fallback: account_id=%s",
                getattr(account, "id", None),
                exc_info=True,
            )
            return self._empty_readiness_result()

        balance_amount = self._to_token_amount(
            token_state.get("balance_raw"),
            token_state.get("decimals"),
        )
        allowance_amount = self._to_token_amount(
            token_state.get("allowance_raw"),
            token_state.get("decimals"),
        )

        if balance_amount <= 0:
            return self._empty_readiness_result()

        if allowance_amount > 0:
            return {
                "trade_ready": True,
                "needs_approval": False,
                "needs_activation": False,
                "available_balance": balance_amount,
                "last_error_message": None,
            }

        return {
            "trade_ready": False,
            "needs_approval": True,
            "needs_activation": False,
            "available_balance": balance_amount,
            "last_error_message": self.ALLOWANCE_PENDING_MESSAGE,
        }

    async def _bridge_request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        url = self._bridge_url(path)
        async with self._http_client_factory() as client:
            response = await client.request(method, url, json=json)
            response.raise_for_status()
            return response.json()

    @classmethod
    def _normalize_address(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("wallet address is required")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("wallet address is required")
        return normalized

    @staticmethod
    def _coerce_decimal(value: Any) -> Decimal:
        if isinstance(value, Decimal):
            return value
        if value is None:
            return Decimal("0")
        return Decimal(str(value))

    def _bridge_url(self, path: str) -> str:
        base_url = os.getenv("POLYMARKET_BRIDGE_URL", self.DEFAULT_BRIDGE_URL).rstrip("/")
        return f"{base_url}{path}"

    def _data_api_url(self) -> str:
        return os.getenv("POLYMARKET_DATA_API_URL", self.DEFAULT_DATA_API_URL).rstrip("/")

    async def _load_clob_balance_allowance(self, account: Any) -> dict[str, Any] | None:
        if not self._has_clob_readiness_config(account):
            return None

        try:
            result = await asyncio.to_thread(self._read_clob_balance_allowance, account)
        except Exception:
            logger.warning(
                "Polymarket CLOB readiness inspection failed; falling back to chain allowance: account_id=%s",
                getattr(account, "id", None),
                exc_info=True,
            )
            return None

        return result if isinstance(result, dict) else None

    def _read_polygon_collateral_state(
        self,
        funder_address: str,
        collateral_address: str,
        spender_address: str | None,
    ) -> dict[str, Any]:
        if Web3 is None:
            raise RuntimeError("web3 is not installed")
        rpc_url = self._polygon_rpc_url()
        if not rpc_url:
            raise ValueError("POLYGON_RPC_URL is required for Polygon collateral reads")

        web3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 20}))
        if not web3.is_connected():
            raise RuntimeError("Polygon RPC is not reachable")

        token = web3.eth.contract(
            address=Web3.to_checksum_address(collateral_address),
            abi=self.ERC20_ABI,
        )
        decimals = int(token.functions.decimals().call())
        balance_raw = int(token.functions.balanceOf(Web3.to_checksum_address(funder_address)).call())

        try:
            symbol = str(token.functions.symbol().call())
        except Exception:
            symbol = self.DEFAULT_COLLATERAL_SYMBOL

        allowance_raw: int | None = None
        if spender_address:
            allowance_raw = int(
                token.functions.allowance(
                    Web3.to_checksum_address(funder_address),
                    Web3.to_checksum_address(spender_address),
                ).call()
            )

        return {
            "symbol": symbol,
            "decimals": decimals,
            "balance_raw": balance_raw,
            "allowance_raw": allowance_raw,
        }

    def _read_clob_balance_allowance(self, account: Any) -> dict[str, Any]:
        if (
            clob_helpers is None
            or ClobClient is None
            or ApiCreds is None
            or AssetType is None
            or BalanceAllowanceParams is None
        ):
            raise RuntimeError("py_clob_client is not installed")
        env_keys = (
            "ALL_PROXY",
            "all_proxy",
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
        )
        original_env = {key: os.environ.get(key) for key in env_keys}

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None

        try:
            if http_proxy:
                os.environ["HTTP_PROXY"] = http_proxy
                os.environ["http_proxy"] = http_proxy
            if https_proxy:
                os.environ["HTTPS_PROXY"] = https_proxy
                os.environ["https_proxy"] = https_proxy
            os.environ.pop("ALL_PROXY", None)
            os.environ.pop("all_proxy", None)

            clob_helpers._http_client = httpx.Client(
                http2=False,
                proxy=transport_proxy,
                timeout=20.0,
                trust_env=False,
            )

            class _AddressOnlySigner:
                def __init__(self, address: str):
                    self._address = address

                def address(self) -> str:
                    return self._address

            funder_address = self._normalize_address(
                getattr(account, "polymarket_funder_address", None)
                or getattr(account, "privy_wallet_address", None)
            )
            signer_address = self._normalize_address(
                getattr(account, "polymarket_signer_address", None)
                or getattr(account, "privy_wallet_address", None)
                or funder_address
            )
            signature_type_raw = getattr(account, "signature_type", None)
            if signature_type_raw in (None, ""):
                signature_type_raw = os.getenv("POLYMARKET_SIGNATURE_TYPE", str(self.SIGNATURE_TYPE))
            signature_type = int(str(signature_type_raw))

            api_key, api_secret, api_passphrase = self._require_clob_creds(account)

            client = ClobClient(
                host=self._clob_url(),
                chain_id=self._polygon_chain_id(),
                signature_type=signature_type,
                funder=funder_address,
                creds=ApiCreds(
                    api_key=api_key,
                    api_secret=api_secret,
                    api_passphrase=api_passphrase,
                ),
            )
            client.signer = _AddressOnlySigner(signer_address)
            client.mode = client._get_client_mode()

            params = BalanceAllowanceParams(
                asset_type=AssetType.COLLATERAL,
                signature_type=signature_type,
            )
            return client.get_balance_allowance(params)
        finally:
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def _update_clob_balance_allowance(self, account: Any) -> Any:
        if (
            clob_helpers is None
            or ClobClient is None
            or ApiCreds is None
            or AssetType is None
            or BalanceAllowanceParams is None
        ):
            raise RuntimeError("py_clob_client is not installed")
        env_keys = (
            "ALL_PROXY",
            "all_proxy",
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
        )
        original_env = {key: os.environ.get(key) for key in env_keys}

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None

        try:
            if http_proxy:
                os.environ["HTTP_PROXY"] = http_proxy
                os.environ["http_proxy"] = http_proxy
            if https_proxy:
                os.environ["HTTPS_PROXY"] = https_proxy
                os.environ["https_proxy"] = https_proxy
            os.environ.pop("ALL_PROXY", None)
            os.environ.pop("all_proxy", None)

            clob_helpers._http_client = httpx.Client(
                http2=False,
                proxy=transport_proxy,
                timeout=20.0,
                trust_env=False,
            )

            funder_address = self._normalize_address(
                getattr(account, "polymarket_funder_address", None)
                or getattr(account, "privy_wallet_address", None)
            )
            signer_address = self._normalize_address(
                getattr(account, "polymarket_signer_address", None)
                or getattr(account, "privy_wallet_address", None)
                or funder_address
            )
            wallet_id = str(getattr(account, "privy_wallet_id", "") or "").strip()
            if not wallet_id:
                raise ValueError("Privy wallet id is required for approval writes")

            signature_type_raw = getattr(account, "signature_type", None)
            if signature_type_raw in (None, ""):
                signature_type_raw = os.getenv("POLYMARKET_SIGNATURE_TYPE", str(self.SIGNATURE_TYPE))
            signature_type = int(str(signature_type_raw))

            signer = _PrivyRemoteSignerAdapter(
                wallet_id=wallet_id,
                wallet_address=signer_address,
                chain_id=self._polygon_chain_id(),
                service=PrivyWalletService(),
            )

            api_key, api_secret, api_passphrase = self._require_clob_creds(account)

            client = ClobClient(
                host=self._clob_url(),
                chain_id=self._polygon_chain_id(),
                signature_type=signature_type,
                funder=funder_address,
                creds=ApiCreds(
                    api_key=api_key,
                    api_secret=api_secret,
                    api_passphrase=api_passphrase,
                ),
            )
            client.signer = signer
            client.mode = client._get_client_mode()

            params = BalanceAllowanceParams(
                asset_type=AssetType.COLLATERAL,
                signature_type=signature_type,
            )
            return client.update_balance_allowance(params)
        finally:
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def _build_order_preview(
        self,
        account: Any,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, Any]:
        if (
            clob_helpers is None
            or ClobClient is None
            or ApiCreds is None
            or OrderArgs is None
            or ClobOrderBuilder is None
            or UtilsOrderBuilder is None
            or OrderData is None
            or ROUNDING_CONFIG is None
        ):
            raise RuntimeError("py_clob_client is not installed")
        env_keys = (
            "ALL_PROXY",
            "all_proxy",
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
        )
        original_env = {key: os.environ.get(key) for key in env_keys}

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None

        try:
            if http_proxy:
                os.environ["HTTP_PROXY"] = http_proxy
                os.environ["http_proxy"] = http_proxy
            if https_proxy:
                os.environ["HTTPS_PROXY"] = https_proxy
                os.environ["https_proxy"] = https_proxy
            os.environ.pop("ALL_PROXY", None)
            os.environ.pop("all_proxy", None)

            clob_helpers._http_client = httpx.Client(
                http2=False,
                proxy=transport_proxy,
                timeout=20.0,
                trust_env=False,
            )

            funder_address = self._normalize_address(
                getattr(account, "polymarket_funder_address", None)
                or getattr(account, "privy_wallet_address", None)
            )
            signer_address = self._normalize_address(
                getattr(account, "polymarket_signer_address", None)
                or getattr(account, "privy_wallet_address", None)
                or funder_address
            )
            wallet_id = str(getattr(account, "privy_wallet_id", "") or "").strip()
            if not wallet_id:
                raise ValueError("Privy wallet id is required for order preview")

            signature_type_raw = getattr(account, "signature_type", None)
            if signature_type_raw in (None, ""):
                signature_type_raw = os.getenv("POLYMARKET_SIGNATURE_TYPE", str(self.SIGNATURE_TYPE))
            signature_type = int(str(signature_type_raw))

            signer = _PrivyRemoteSignerAdapter(
                wallet_id=wallet_id,
                wallet_address=signer_address,
                chain_id=self._polygon_chain_id(),
                service=PrivyWalletService(),
            )

            api_key, api_secret, api_passphrase = self._require_clob_creds(account)

            client = ClobClient(
                host=self._clob_url(),
                chain_id=self._polygon_chain_id(),
                signature_type=signature_type,
                funder=funder_address,
                creds=ApiCreds(
                    api_key=api_key,
                    api_secret=api_secret,
                    api_passphrase=api_passphrase,
                ),
            )
            client.signer = signer
            client.mode = client._get_client_mode()
            client.builder = ClobOrderBuilder(signer, sig_type=signature_type, funder=funder_address)

            order_args = OrderArgs(
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )
            tick_size = client.get_tick_size(order_args.token_id)
            neg_risk = client.get_neg_risk(order_args.token_id)
            fee_rate_bps = client.get_fee_rate_bps(order_args.token_id)
            order_args.fee_rate_bps = fee_rate_bps

            side_value, maker_amount, taker_amount = client.builder.get_order_amounts(
                order_args.side,
                order_args.size,
                order_args.price,
                ROUNDING_CONFIG[tick_size],
            )

            order_data = OrderData(
                maker=client.builder.funder,
                taker=order_args.taker,
                tokenId=order_args.token_id,
                makerAmount=str(maker_amount),
                takerAmount=str(taker_amount),
                side=side_value,
                feeRateBps=str(order_args.fee_rate_bps),
                nonce=str(order_args.nonce),
                signer=client.signer.address(),
                expiration=str(order_args.expiration),
                signatureType=int(client.builder.sig_type),
            )

            contract_config = client.get_exchange_address(neg_risk)
            utils_builder = UtilsOrderBuilder(contract_config, client.signer.get_chain_id(), client.signer)
            order = utils_builder.build_signed_order(order_data)
            return {
                "token_id": token_id,
                "price": price,
                "size": size,
                "side": side,
                "order_type": type(order).__name__,
                "order_preview": str(order)[:1200],
                "tick_size": tick_size,
                "neg_risk": neg_risk,
                "fee_rate_bps": fee_rate_bps,
            }
        finally:
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def _create_and_post_order(
        self,
        account: Any,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, Any]:
        if clob_helpers is None or ClobClient is None or ApiCreds is None or OrderArgs is None:
            raise RuntimeError("py_clob_client is not installed")
        env_keys = (
            "ALL_PROXY",
            "all_proxy",
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
        )
        original_env = {key: os.environ.get(key) for key in env_keys}

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None

        try:
            if http_proxy:
                os.environ["HTTP_PROXY"] = http_proxy
                os.environ["http_proxy"] = http_proxy
            if https_proxy:
                os.environ["HTTPS_PROXY"] = https_proxy
                os.environ["https_proxy"] = https_proxy
            os.environ.pop("ALL_PROXY", None)
            os.environ.pop("all_proxy", None)

            clob_helpers._http_client = httpx.Client(
                http2=False,
                proxy=transport_proxy,
                timeout=20.0,
                trust_env=False,
            )

            funder_address = self._normalize_address(
                getattr(account, "polymarket_funder_address", None)
                or getattr(account, "privy_wallet_address", None)
            )
            signer_address = self._normalize_address(
                getattr(account, "polymarket_signer_address", None)
                or getattr(account, "privy_wallet_address", None)
                or funder_address
            )
            wallet_id = str(getattr(account, "privy_wallet_id", "") or "").strip()
            if not wallet_id:
                raise ValueError("Privy wallet id is required for order execution")

            signature_type_raw = getattr(account, "signature_type", None)
            if signature_type_raw in (None, ""):
                signature_type_raw = os.getenv("POLYMARKET_SIGNATURE_TYPE", str(self.SIGNATURE_TYPE))
            signature_type = int(str(signature_type_raw))

            signer = _PrivyRemoteSignerAdapter(
                wallet_id=wallet_id,
                wallet_address=signer_address,
                chain_id=self._polygon_chain_id(),
                service=PrivyWalletService(),
            )

            api_key, api_secret, api_passphrase = self._require_clob_creds(account)

            client = ClobClient(
                host=self._clob_url(),
                chain_id=self._polygon_chain_id(),
                signature_type=signature_type,
                funder=funder_address,
                creds=ApiCreds(
                    api_key=api_key,
                    api_secret=api_secret,
                    api_passphrase=api_passphrase,
                ),
            )
            client.signer = signer
            client.mode = client._get_client_mode()

            order_args = OrderArgs(
                token_id=token_id,
                price=price,
                size=size,
                side=side,
            )
            result = client.create_and_post_order(order_args)
            return result if isinstance(result, dict) else {"result": result}
        finally:
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def _normalize_allowance_readiness(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        balance_amount = self._coerce_decimal(snapshot.get("balance"))
        has_allowance = self._has_positive_allowance(snapshot.get("allowances"))
        if not has_allowance and snapshot.get("allowance") is not None:
            has_allowance = self._coerce_decimal(snapshot.get("allowance")) > 0

        if balance_amount <= 0:
            return self._empty_readiness_result()

        if has_allowance:
            return {
                "trade_ready": True,
                "needs_approval": False,
                "needs_activation": False,
                "available_balance": balance_amount,
                "last_error_message": None,
            }

        return {
            "trade_ready": False,
            "needs_approval": True,
            "needs_activation": False,
            "available_balance": balance_amount,
            "last_error_message": self.ALLOWANCE_PENDING_MESSAGE,
        }

    @staticmethod
    def _has_positive_allowance(value: Any) -> bool:
        if isinstance(value, dict):
            return any(PolymarketCustodyService._has_positive_allowance(item) for item in value.values())
        if isinstance(value, (list, tuple, set)):
            return any(PolymarketCustodyService._has_positive_allowance(item) for item in value)
        if value in (None, "", "0", 0):
            return False
        try:
            return Decimal(str(value)) > 0
        except Exception:
            return False

    @classmethod
    def _to_token_amount(cls, raw_amount: Any, decimals: Any) -> Decimal:
        normalized_decimals = int(decimals or 0)
        normalized_amount = Decimal(str(raw_amount or 0))
        return normalized_amount / (Decimal(10) ** normalized_decimals)

    @classmethod
    def _empty_balance_result(cls) -> dict[str, Any]:
        return {
            "amount": Decimal("0"),
            "symbol": cls.DEFAULT_COLLATERAL_SYMBOL,
            "needs_activation": False,
            "last_error_message": None,
        }

    @staticmethod
    def _empty_readiness_result() -> dict[str, Any]:
        return {
            "trade_ready": False,
            "needs_approval": False,
            "needs_activation": False,
            "last_error_message": None,
        }

    @staticmethod
    def _polygon_rpc_url() -> str:
        return os.getenv("POLYGON_RPC_URL", "").strip()

    @classmethod
    def _collateral_address(cls) -> str:
        return os.getenv("POLYMARKET_COLLATERAL_ADDRESS", cls.DEFAULT_COLLATERAL_ADDRESS).strip()

    @staticmethod
    def _allowance_spender() -> str | None:
        spender = os.getenv("POLYMARKET_ALLOWANCE_SPENDER", "").strip()
        return spender or None

    @classmethod
    def _clob_url(cls) -> str:
        return os.getenv("POLYMARKET_CLOB_URL", cls.DEFAULT_CLOB_URL).rstrip("/")

    @classmethod
    def _polygon_chain_id(cls) -> int:
        return int(os.getenv("POLYGON_CHAIN_ID", str(cls.DEFAULT_POLYGON_CHAIN_ID)))

    def _has_clob_readiness_config(self, account: Any) -> bool:
        if self._account_clob_creds(account) is None and not all(
            (
                os.getenv("POLYMARKET_API_KEY", "").strip(),
                os.getenv("POLYMARKET_API_SECRET", "").strip(),
                os.getenv("POLYMARKET_API_PASSPHRASE", "").strip(),
            )
        ):
            return False

        return bool(
            getattr(account, "polymarket_funder_address", None)
            or getattr(account, "privy_wallet_address", None)
        )

    def _has_clob_write_config(self, account: Any) -> bool:
        if not self._has_clob_readiness_config(account):
            return False
        return bool(
            getattr(account, "privy_wallet_id", None)
            and getattr(account, "privy_wallet_address", None)
        )

    def _account_clob_creds(self, account: Any) -> tuple[str, str, str] | None:
        encrypted_key = str(getattr(account, "clob_api_key", "") or "").strip()
        encrypted_secret = str(getattr(account, "clob_api_secret", "") or "").strip()
        encrypted_passphrase = str(getattr(account, "clob_api_passphrase", "") or "").strip()
        if not encrypted_key or not encrypted_secret or not encrypted_passphrase:
            return None
        return (
            encryption_service.decrypt_if_needed(encrypted_key),
            encryption_service.decrypt_if_needed(encrypted_secret),
            encryption_service.decrypt_if_needed(encrypted_passphrase),
        )

    def _require_clob_creds(self, account: Any) -> tuple[str, str, str]:
        stored = self._account_clob_creds(account)
        if stored is not None:
            return stored

        api_key = os.getenv("POLYMARKET_API_KEY", "").strip()
        api_secret = os.getenv("POLYMARKET_API_SECRET", "").strip()
        api_passphrase = os.getenv("POLYMARKET_API_PASSPHRASE", "").strip()
        if not api_key or not api_secret or not api_passphrase:
            raise ValueError("Missing Polymarket CLOB credentials")
        return api_key, api_secret, api_passphrase

    def _derive_clob_credentials(self, account: Any) -> dict[str, str]:
        if clob_helpers is None or ClobClient is None:
            raise RuntimeError("py_clob_client is not installed")

        env_keys = (
            "ALL_PROXY",
            "all_proxy",
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
        )
        original_env = {key: os.environ.get(key) for key in env_keys}

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None

        try:
            if http_proxy:
                os.environ["HTTP_PROXY"] = http_proxy
                os.environ["http_proxy"] = http_proxy
            if https_proxy:
                os.environ["HTTPS_PROXY"] = https_proxy
                os.environ["https_proxy"] = https_proxy
            os.environ.pop("ALL_PROXY", None)
            os.environ.pop("all_proxy", None)

            clob_helpers._http_client = httpx.Client(
                http2=False,
                proxy=transport_proxy,
                timeout=20.0,
                trust_env=False,
            )

            wallet_id = str(getattr(account, "privy_wallet_id", "") or "").strip()
            signer_address = self._normalize_address(
                getattr(account, "polymarket_signer_address", None)
                or getattr(account, "privy_wallet_address", None)
            )
            funder_address = self._normalize_address(
                getattr(account, "polymarket_funder_address", None)
                or signer_address
            )
            signature_type_raw = getattr(account, "signature_type", None)
            if signature_type_raw in (None, ""):
                signature_type_raw = os.getenv("POLYMARKET_SIGNATURE_TYPE", str(self.SIGNATURE_TYPE))
            signature_type = int(str(signature_type_raw))

            signer = _PrivyRemoteSignerAdapter(
                wallet_id=wallet_id,
                wallet_address=signer_address,
                chain_id=self._polygon_chain_id(),
                service=PrivyWalletService(),
            )
            client = ClobClient(
                host=self._clob_url(),
                chain_id=self._polygon_chain_id(),
                signature_type=signature_type,
                funder=funder_address,
            )
            client.signer = signer
            client.mode = client._get_client_mode()
            creds = client.create_or_derive_api_creds()
            return {
                "api_key": creds.api_key,
                "api_secret": creds.api_secret,
                "api_passphrase": creds.api_passphrase,
            }
        finally:
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    @staticmethod
    def _is_invalid_clob_credentials_error(exc: Exception) -> bool:
        parts = [str(exc)]
        cause = exc.__cause__
        while cause is not None:
            parts.append(str(cause))
            cause = cause.__cause__
        message = " ".join(parts).lower()
        return "invalid api key" in message or "unauthorized" in message

    @staticmethod
    def _empty_positions_summary() -> dict[str, Any]:
        return {
            "active_positions_count": 0,
            "unrealized_pnl": Decimal("0"),
            "positions_value": Decimal("0"),
        }

    def _extract_safe_revert_reason(self, transaction_hash: str | None) -> str | None:
        if not transaction_hash or Web3 is None:
            return None

        rpc_url = self._polygon_rpc_url()
        if not rpc_url:
            return None

        web3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 20}))
        if not web3.is_connected():
            return None

        try:
            tx = web3.eth.get_transaction(transaction_hash)
            receipt = web3.eth.get_transaction_receipt(transaction_hash)
            if int(receipt.status) != 0:
                return None
            web3.eth.call(
                {
                    "to": tx["to"],
                    "from": tx["from"],
                    "data": tx["input"],
                    "value": tx["value"],
                },
                block_identifier=max(int(tx["blockNumber"]) - 1, 0),
            )
            return None
        except Exception as exc:
            match = re.search(r"(GS\\d{3})", repr(exc))
            if match:
                return match.group(1)
            return str(exc)

    @staticmethod
    def _encode_erc20_transfer(destination_address: str, amount_raw: int) -> str:
        transfer_selector = "a9059cbb"
        destination_hex = destination_address.lower().replace("0x", "").rjust(64, "0")
        amount_hex = hex(amount_raw)[2:].rjust(64, "0")
        return "0x" + transfer_selector + destination_hex + amount_hex

    @staticmethod
    def _first_present(payload: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = payload.get(key)
            if value is not None:
                return value
        return None

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value is None:
            return None
        return str(value)

    @staticmethod
    def _coerce_int(value: Any) -> int | None:
        if value in (None, ""):
            return None
        return int(value)

    @classmethod
    def _normalize_network_name(cls, value: Any) -> str | None:
        if value in (None, ""):
            return None
        normalized = str(value).strip().lower()
        if normalized == "137":
            return "polygon"
        if normalized == "matic":
            return "polygon"
        if normalized == "evm":
            return "polygon"
        if normalized == "polygon pos":
            return "polygon"
        return normalized

    @staticmethod
    def _network_from_chain_id(chain_id: int) -> str | None:
        chain_networks = {
            137: "polygon",
            1: "ethereum",
        }
        return chain_networks.get(chain_id)

    @staticmethod
    def _millis_to_datetime(value: Any) -> datetime | None:
        if value in (None, ""):
            return None
        try:
            return datetime.fromtimestamp(int(value) / 1000, tz=UTC)
        except Exception:
            return None

    @staticmethod
    def _default_http_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=20.0)

    @staticmethod
    def _utcnow() -> datetime:
        return datetime.now(UTC)
