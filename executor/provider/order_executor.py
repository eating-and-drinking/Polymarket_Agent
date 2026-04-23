"""Executor-local Polymarket order execution entrypoint."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

import httpx
from eth_account.messages import _hash_eip191_message, encode_defunct
from hexbytes import HexBytes
try:
    from py_order_utils.builders.order_builder import OrderBuilder as UtilsOrderBuilder
    from py_order_utils.model.order import OrderData
except ImportError:  # pragma: no cover - optional runtime dependency
    UtilsOrderBuilder = OrderData = None  # type: ignore[assignment]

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
        from py_clob_client.clob_types import ApiCreds as ImportedApiCreds, OrderArgs as ImportedOrderArgs
        from py_clob_client.order_builder.builder import (
            OrderBuilder as ImportedClobOrderBuilder,
            ROUNDING_CONFIG as ImportedRoundingConfig,
        )

        return (
            imported_clob_helpers,
            ImportedClobClient,
            ImportedApiCreds,
            ImportedOrderArgs,
            ImportedClobOrderBuilder,
            ImportedRoundingConfig,
        )
    except ImportError:  # pragma: no cover - optional runtime dependency
        return None, None, None, None, None, None
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


clob_helpers, ClobClient, ApiCreds, OrderArgs, ClobOrderBuilder, ROUNDING_CONFIG = _import_py_clob_client()

from app.services.privy.wallet_service import PrivyWalletService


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
        body = {"method": "secp256k1_sign", "params": {"hash": message_hash}}
        headers = self.service._build_headers(method="POST", url=url, body=body)

        http_proxy = _first_env("PRIVY_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("PRIVY_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        proxy = https_proxy or http_proxy or None

        with httpx.Client(timeout=20.0, http2=False, proxy=proxy, trust_env=False) as client:
            response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            result = response.json()

        signature_data = result.get("data") if isinstance(result, dict) else None
        signature = (
            signature_data.get("signature")
            if isinstance(signature_data, dict)
            else signature_data or result.get("signature") or result.get("result")
        )
        if not isinstance(signature, str) or not signature.startswith("0x"):
            raise ValueError("Privy secp256k1_sign returned invalid response")
        return signature


class ExecutorPolymarketOrderExecutor:
    """Local executor-side adapter for Polymarket order execution."""

    DEFAULT_CLOB_URL = "https://clob.polymarket.com"
    DEFAULT_POLYGON_CHAIN_ID = 137

    def __init__(
        self,
        execute_order: Callable[..., Any] | None = None,
        custody_service: Any | None = None,
    ):
        if execute_order is not None:
            self._execute_order = execute_order
        elif custody_service is not None and hasattr(custody_service, "execute_order"):
            self._execute_order = custody_service.execute_order
        else:
            self._execute_order = None

    async def execute(
        self,
        account: Any,
        *,
        token_id: str,
        price: float,
        size: float,
        side: str,
    ) -> dict[str, Any]:
        try:
            if self._execute_order is not None:
                result = await self._execute_order(
                    account,
                    token_id=token_id,
                    price=price,
                    size=size,
                    side=side,
                )
            else:
                result = await self._execute_with_clob(
                    account,
                    token_id=token_id,
                    price=price,
                    size=size,
                    side=side,
                )
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc

        return result if isinstance(result, dict) else {"result": result}

    async def _execute_with_clob(
        self,
        account: Any,
        *,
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
            or ROUNDING_CONFIG is None
            or UtilsOrderBuilder is None
            or OrderData is None
        ):
            raise RuntimeError("py_clob_client is not installed")

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None
        clob_helpers._http_client = httpx.Client(  # type: ignore[attr-defined]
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

        signer = _PrivyRemoteSignerAdapter(
            wallet_id=wallet_id,
            wallet_address=signer_address,
            chain_id=self._polygon_chain_id(),
            service=PrivyWalletService(),
        )

        api_key = str(getattr(account, "clob_api_key", "") or "").strip()
        api_secret = str(getattr(account, "clob_api_secret", "") or "").strip()
        api_passphrase = str(getattr(account, "clob_api_passphrase", "") or "").strip()
        if not api_key or not api_secret or not api_passphrase:
            raise ValueError("Missing Polymarket CLOB credentials")

        client = ClobClient(
            host=self._clob_url(),
            chain_id=self._polygon_chain_id(),
            signature_type=int(str(getattr(account, "signature_type", 2) or 2)),
            funder=funder_address,
            creds=ApiCreds(
                api_key=api_key,
                api_secret=api_secret,
                api_passphrase=api_passphrase,
            ),
        )
        client.signer = signer
        client.mode = client._get_client_mode()
        client.builder = ClobOrderBuilder(
            signer,
            sig_type=int(str(getattr(account, "signature_type", 2) or 2)),
            funder=funder_address,
        )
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
        signed_order = utils_builder.build_signed_order(order_data)
        result = client.post_order(signed_order)
        return result if isinstance(result, dict) else {"result": result}

    async def get_order(
        self,
        account: Any,
        *,
        order_id: str,
    ) -> dict[str, Any]:
        if clob_helpers is None or ClobClient is None or ApiCreds is None:
            raise RuntimeError("py_clob_client is not installed")

        http_proxy = _first_env("CLOB_HTTP_PROXY", "RELAYER_HTTP_PROXY", "http_proxy", "HTTP_PROXY")
        https_proxy = _first_env("CLOB_HTTPS_PROXY", "RELAYER_HTTPS_PROXY", "https_proxy", "HTTPS_PROXY")
        transport_proxy = https_proxy or http_proxy or None
        clob_helpers._http_client = httpx.Client(  # type: ignore[attr-defined]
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
            raise ValueError("Privy wallet id is required for order inspection")
        api_key = str(getattr(account, "clob_api_key", "") or "").strip()
        api_secret = str(getattr(account, "clob_api_secret", "") or "").strip()
        api_passphrase = str(getattr(account, "clob_api_passphrase", "") or "").strip()
        if not api_key or not api_secret or not api_passphrase:
            raise ValueError("Missing Polymarket CLOB credentials")

        client = ClobClient(
            host=self._clob_url(),
            chain_id=self._polygon_chain_id(),
            signature_type=int(str(getattr(account, "signature_type", 2) or 2)),
            funder=funder_address,
            creds=ApiCreds(
                api_key=api_key,
                api_secret=api_secret,
                api_passphrase=api_passphrase,
            ),
        )
        client.signer = _PrivyRemoteSignerAdapter(
            wallet_id=wallet_id,
            wallet_address=signer_address,
            chain_id=self._polygon_chain_id(),
            service=PrivyWalletService(),
        )
        client.set_api_creds(
            ApiCreds(
                api_key=api_key,
                api_secret=api_secret,
                api_passphrase=api_passphrase,
            )
        )
        client.mode = client._get_client_mode()
        payload = client.get_order(order_id)
        return payload if isinstance(payload, dict) else {"result": payload}

    @classmethod
    def _clob_url(cls) -> str:
        return os.getenv("POLYMARKET_CLOB_URL", cls.DEFAULT_CLOB_URL).rstrip("/")

    @classmethod
    def _polygon_chain_id(cls) -> int:
        return int(os.getenv("POLYGON_CHAIN_ID", str(cls.DEFAULT_POLYGON_CHAIN_ID)))

    @staticmethod
    def _normalize_address(value: str | None) -> str:
        if not value:
            raise ValueError("wallet address is required")
        lowered = str(value).strip().lower()
        if not lowered.startswith("0x"):
            lowered = "0x" + lowered
        return lowered
