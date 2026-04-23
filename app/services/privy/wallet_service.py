import base64
import binascii
import json
from asyncio import Lock
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, Optional

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.config import settings
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class PrivyWalletService:
    """Privy 钱包查询与 RPC 服务。"""

    AUTH_API_BASE_URL = "https://auth.privy.io/api"
    _shared_client: ClassVar[Optional[httpx.AsyncClient]] = None
    _client_lock: ClassVar[Lock] = Lock()

    def __init__(self):
        self.base_url = settings.PRIVY_API_BASE_URL.rstrip("/")

    @classmethod
    async def initialize_shared_client(cls) -> None:
        """初始化进程级共享 HTTP 客户端。"""
        await cls._get_shared_client()

    @classmethod
    async def close_shared_client(cls) -> None:
        """关闭进程级共享 HTTP 客户端。"""
        async with cls._client_lock:
            if cls._shared_client is not None:
                await cls._shared_client.aclose()
                cls._shared_client = None

    @classmethod
    async def _get_shared_client(cls) -> httpx.AsyncClient:
        """懒加载共享 HTTP 客户端，避免每次请求重复建连。"""
        if cls._shared_client is not None:
            return cls._shared_client

        async with cls._client_lock:
            if cls._shared_client is None:
                cls._shared_client = httpx.AsyncClient(timeout=20.0, trust_env=True)
            return cls._shared_client

    async def get_wallet(self, wallet_id: str) -> dict[str, Any]:
        """按钱包 ID 查询 Privy 钱包详情。"""
        if not wallet_id:
            raise ValueError("缺少 Privy 钱包 ID")

        self._validate_config()
        url = f"{self.base_url}/v1/wallets/{wallet_id}"
        try:
            response = await self._request("GET", url, headers=self._build_headers())
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response else "unknown"
            logger.warning("查询 Privy 钱包失败: wallet_id=%s status=%s", wallet_id, status_code)
            raise ValueError("查询 Privy 钱包失败") from exc
        except httpx.HTTPError as exc:
            logger.exception("请求 Privy 钱包接口失败: wallet_id=%s error=%s", wallet_id, exc)
            raise ValueError("Privy 钱包服务暂时不可用") from exc

        data = response.json()
        if not isinstance(data, dict) or not data.get("id"):
            logger.error("Privy 钱包响应格式异常: wallet_id=%s data=%s", wallet_id, data)
            raise ValueError("Privy 钱包响应无效")

        return data

    async def create_wallet(
        self,
        external_id: str,
        display_name: str,
        chain_type: str = "ethereum",
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """通过 Privy 官方 create-wallet API 创建嵌入式钱包。"""
        if not external_id:
            raise ValueError("缺少 external_id")
        if not display_name:
            raise ValueError("缺少 display_name")

        self._validate_config()
        url = f"{self.base_url}/v1/wallets"
        headers = self._build_headers()
        if idempotency_key:
            headers["privy-idempotency-key"] = idempotency_key

        body = {
            "chain_type": chain_type,
            "external_id": external_id,
            "display_name": display_name,
        }

        try:
            response = await self._request("POST", url, headers=headers, json_body=body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response else "unknown"
            error_text = exc.response.text if exc.response else ""
            logger.warning(
                "创建 Privy 钱包失败: external_id=%s status=%s error=%s",
                external_id,
                status_code,
                error_text,
            )
            raise ValueError("创建 Privy 钱包失败") from exc
        except httpx.HTTPError as exc:
            logger.exception("请求 Privy 创建钱包接口失败: external_id=%s error=%s", external_id, exc)
            raise ValueError("Privy 钱包服务暂时不可用") from exc

        data = response.json()
        wallet_id = self._extract_string(data, "id", "wallet_id")
        wallet_address = self._extract_string(data, "address", "wallet_address")
        if wallet_id is None or wallet_address is None:
            nested_wallet = data.get("wallet") if isinstance(data, dict) else None
            if isinstance(nested_wallet, dict):
                wallet_id = wallet_id or self._extract_string(nested_wallet, "id", "wallet_id")
                wallet_address = wallet_address or self._extract_string(
                    nested_wallet,
                    "address",
                    "wallet_address",
                )

        if wallet_id is None or wallet_address is None:
            logger.error("Privy 创建钱包响应格式异常: external_id=%s data=%s", external_id, data)
            raise ValueError("Privy 创建钱包响应无效")

        return {
            "id": wallet_id,
            "address": wallet_address.lower(),
            "chain_type": str(
                self._extract_string(data, "chain_type")
                or (data.get("wallet") or {}).get("chain_type")
                if isinstance(data, dict)
                else chain_type
            ).lower(),
            "raw": data,
        }

    async def is_session_signer_authorized(
        self,
        wallet_id: str,
        expected_wallet_address: Optional[str] = None,
    ) -> bool:
        """检查 Privy 钱包是否已授权当前 Session Signer。"""
        wallet = await self.get_wallet(wallet_id)
        wallet_address = str(wallet.get("address") or "").lower()
        if expected_wallet_address and wallet_address != expected_wallet_address.lower():
            logger.warning(
                "Privy 钱包地址与本地记录不一致: wallet_id=%s privy_address=%s local_address=%s",
                wallet_id,
                wallet_address,
                expected_wallet_address.lower(),
            )
            return False

        signer_id = settings.PRIVY_SESSION_SIGNER_ID.strip()
        if not signer_id:
            raise ValueError("未配置 PRIVY_SESSION_SIGNER_ID")

        additional_signers = wallet.get("additional_signers") or []
        return signer_id in self._extract_signer_ids(additional_signers)

    async def send_transaction(
        self,
        wallet_id: str,
        caip2: str,
        transaction: dict[str, Any],
        sponsor: bool = False,
    ) -> dict[str, Any]:
        """通过 Privy 钱包发起链上交易。"""
        body: dict[str, Any] = {
            "method": "eth_sendTransaction",
            "caip2": caip2,
            "chain_type": "ethereum",
            "params": {"transaction": transaction},
        }
        if sponsor:
            body["sponsor"] = True

        return await self._post_rpc(wallet_id=wallet_id, body=body)

    async def sign_typed_data(
        self,
        wallet_id: str,
        typed_data: dict[str, Any],
    ) -> str:
        """通过 Privy 钱包执行 eth_signTypedData_v4。"""
        result = await self._post_rpc(
            wallet_id=wallet_id,
            body={
                "method": "eth_signTypedData_v4",
                "params": {"typed_data": typed_data},
            },
        )
        signature_data = result.get("data")
        if isinstance(signature_data, dict):
            signature = signature_data.get("signature")
        else:
            signature = signature_data or result.get("signature") or result.get("result")
        if not isinstance(signature, str) or not signature.startswith("0x"):
            logger.error("Privy typed data 签名返回异常: wallet_id=%s data=%s", wallet_id, result)
            raise ValueError("Privy typed data 签名失败")
        return signature

    async def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        """按 Privy transaction_id 查询交易状态。"""
        if not transaction_id:
            raise ValueError("缺少 Privy transaction_id")

        self._validate_config()
        url = f"{self.base_url}/v1/transactions/{transaction_id}"
        try:
            response = await self._request("GET", url, headers=self._build_headers())
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response else "unknown"
            error_text = exc.response.text if exc.response else ""
            logger.warning(
                "查询 Privy 交易失败: transaction_id=%s status=%s error=%s",
                transaction_id,
                status_code,
                error_text,
            )
            raise ValueError("查询 Privy 交易失败") from exc
        except httpx.HTTPError as exc:
            logger.exception("请求 Privy 交易接口失败: transaction_id=%s error=%s", transaction_id, exc)
            raise ValueError("Privy 交易服务暂时不可用") from exc

        data = response.json()
        if not isinstance(data, dict):
            logger.error("Privy 交易响应格式异常: transaction_id=%s data=%s", transaction_id, data)
            raise ValueError("Privy 交易响应无效")
        return data

    def build_add_session_signer_request(self, wallet_id: str) -> dict[str, Any]:
        """生成前端 addSessionSigners() 所需的请求参数"""
        if not wallet_id:
            raise ValueError("缺少 Privy 钱包 ID")

        signer_id = settings.PRIVY_SESSION_SIGNER_ID.strip()
        if not signer_id:
            raise ValueError("未配置 PRIVY_SESSION_SIGNER_ID")

        request_body = {
            "additional_signers": [
                {
                    "signer_id": signer_id,
                    "override_policy_ids": [],
                }
            ]
        }
        request_url = f"{self.AUTH_API_BASE_URL}/v1/wallets/{wallet_id}"

        return {
            "request_url": request_url,
            "request_body": request_body,
            "signer_id": signer_id,
            "authorization_signature": self._build_authorization_signature(
                method="PATCH",
                url=request_url,
                body=request_body,
            ),
        }

    @staticmethod
    def _extract_signer_ids(additional_signers: list[Any]) -> set[str]:
        """兼容 Privy 常见返回结构，提取 signer ID。"""
        signer_ids: set[str] = set()
        for signer in additional_signers:
            if not isinstance(signer, dict):
                continue

            for key in ("signer_id", "signerId", "id"):
                value = signer.get(key)
                if isinstance(value, str) and value:
                    signer_ids.add(value)

            nested_signer = signer.get("signer")
            if isinstance(nested_signer, dict):
                for key in ("id", "signer_id", "signerId"):
                    value = nested_signer.get(key)
                    if isinstance(value, str) and value:
                        signer_ids.add(value)

        return signer_ids

    @staticmethod
    def _extract_string(payload: Any, *keys: str) -> Optional[str]:
        if not isinstance(payload, dict):
            return None
        for key in keys:
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    async def _post_rpc(self, wallet_id: str, body: dict[str, Any]) -> dict[str, Any]:
        if not wallet_id:
            raise ValueError("缺少 Privy 钱包 ID")

        self._validate_config()
        url = f"{self.base_url}/v1/wallets/{wallet_id}/rpc"
        headers = self._build_headers(method="POST", url=url, body=body)

        try:
            response = await self._request("POST", url, headers=headers, json_body=body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response else "unknown"
            error_text = exc.response.text if exc.response else ""
            logger.warning(
                "Privy 钱包 RPC 失败: wallet_id=%s method=%s status=%s error=%s",
                wallet_id,
                body.get("method"),
                status_code,
                error_text,
            )
            raise ValueError(self._translate_rpc_error(error_text)) from exc
        except httpx.HTTPError as exc:
            logger.exception("请求 Privy 钱包 RPC 失败: wallet_id=%s method=%s error=%s", wallet_id, body.get("method"), exc)
            raise ValueError("Privy 钱包 RPC 暂时不可用") from exc

        data = response.json()
        if not isinstance(data, dict):
            logger.error("Privy 钱包 RPC 响应格式异常: wallet_id=%s data=%s", wallet_id, data)
            raise ValueError("Privy 钱包 RPC 响应无效")
        return data

    @staticmethod
    def _translate_rpc_error(error_text: str) -> str:
        normalized = (error_text or "").lower()
        insufficient_markers = (
            "insufficient funds",
            "gas required exceeds allowance",
            "funds for gas",
            "insufficient balance for transfer",
        )
        if any(marker in normalized for marker in insufficient_markers):
            return "当前 Arbitrum ETH 余额不足，暂时无法完成转账"
        return "Privy 钱包 RPC 调用失败"

    async def _request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> httpx.Response:
        """使用懒加载共享 HTTP 客户端，统一复用连接池。"""
        client = await type(self)._get_shared_client()
        return await client.request(method=method, url=url, headers=headers, json=json_body, params=params)

    def _build_headers(
        self,
        method: Optional[str] = None,
        url: Optional[str] = None,
        body: Optional[dict[str, Any]] = None,
    ) -> dict[str, str]:
        auth_token = base64.b64encode(
            f"{settings.PRIVY_APP_ID}:{settings.PRIVY_APP_SECRET}".encode("utf-8")
        ).decode("utf-8")
        headers = {
            "Authorization": f"Basic {auth_token}",
            "privy-app-id": settings.PRIVY_APP_ID,
        }
        if method and url and body and settings.PRIVY_AUTHORIZATION_PRIVATE_KEY.strip():
            headers["privy-authorization-signature"] = self._build_authorization_signature(
                method=method,
                url=url,
                body=body,
            )
        return headers

    def _build_authorization_signature(self, method: str, url: str, body: dict[str, Any]) -> str:
        """按 Privy 官方 direct implementation 生成授权签名。"""
        private_key_text = settings.PRIVY_AUTHORIZATION_PRIVATE_KEY.strip().replace("\\n", "\n")
        if not private_key_text:
            raise ValueError("未配置 PRIVY_AUTHORIZATION_PRIVATE_KEY")

        payload = {
            "version": 1,
            "method": method.upper(),
            "url": url,
            "body": body,
            "headers": {
                "privy-app-id": settings.PRIVY_APP_ID,
            },
        }
        payload_bytes = self._canonicalize_json(payload).encode("utf-8")
        private_key = self._load_authorization_private_key(private_key_text)
        if not isinstance(private_key, ec.EllipticCurvePrivateKey):
            raise ValueError("PRIVY_AUTHORIZATION_PRIVATE_KEY 不是有效的椭圆曲线私钥")

        signature = private_key.sign(payload_bytes, ec.ECDSA(hashes.SHA256()))
        return base64.b64encode(signature).decode("utf-8")

    @classmethod
    def _canonicalize_json(cls, value: Any) -> str:
        """按 RFC 8785 风格做最小 JSON canonicalization。"""
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError("授权签名 payload 包含无效数字")
            return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if isinstance(value, list):
            return "[" + ",".join(cls._canonicalize_json(item) for item in value) + "]"
        if isinstance(value, dict):
            items = sorted(value.items(), key=lambda item: item[0])
            return "{" + ",".join(
                f"{cls._canonicalize_json(str(key))}:{cls._canonicalize_json(item_value)}"
                for key, item_value in items
            ) + "}"

        raise ValueError(f"授权签名 payload 包含不支持的类型: {type(value).__name__}")

    @staticmethod
    def _load_authorization_private_key(private_key_text: str) -> ec.EllipticCurvePrivateKey:
        raw_key = private_key_text
        if not raw_key.startswith("wallet-auth:"):
            raise ValueError("PRIVY_AUTHORIZATION_PRIVATE_KEY 必须是 wallet-auth: 前缀格式")
        raw_key = raw_key.split(":", 1)[1]

        try:
            der_bytes = base64.b64decode(raw_key)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("PRIVY_AUTHORIZATION_PRIVATE_KEY 格式无效") from exc

        return serialization.load_der_private_key(der_bytes, password=None)

    async def get_wallet_balance(
        self,
        wallet_id: str,
        chain: str = "ethereum",
    ) -> dict[str, Any]:
        """查询 Privy 钱包在指定链上的 ETH 与 USDC 余额。"""
        if not wallet_id:
            raise ValueError("缺少 Privy 钱包 ID")

        self._validate_config()

        url = f"{self.base_url}/v1/wallets/{wallet_id}/balance"
        headers = self._build_headers()

        try:
            eth_response = await self._request(
                "GET",
                url,
                headers=headers,
                params={"chain": chain, "asset": "eth"},
            )
            usdc_response = await self._request(
                "GET",
                url,
                headers=headers,
                params={"chain": chain, "asset": "usdc"},
            )
            eth_response.raise_for_status()
            usdc_response.raise_for_status()

            eth_data = eth_response.json()
            usdc_data = usdc_response.json()
            eth_balances = self._extract_balances(eth_data, chain=chain)
            usdc_balances = self._extract_balances(usdc_data, chain=chain)
            eth_raw = self._find_balance_entry(eth_balances, chain=chain, assets={"eth"})
            usdc_raw = self._find_balance_entry(usdc_balances, chain=chain, assets={"usdc", "usdc.e"})
            eth_balance = self._balance_entry_to_display_amount(eth_raw, preferred_keys=("eth",))
            usdc_balance = self._balance_entry_to_display_amount(usdc_raw, preferred_keys=("usdc", "usdc.e"))

            logger.debug(
                f"Privy 余额查询成功: wallet_id={wallet_id[:10]}... chain={chain} "
                f"ETH={eth_balance} USDC={usdc_balance}"
            )

            return {
                "eth_balance": eth_balance,
                "usdc_balance": usdc_balance,
                "chain": chain,
                "balances": eth_balances + usdc_balances,
                "eth_raw": eth_raw,
                "usdc_raw": usdc_raw,
            }
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response else "unknown"
            error_text = exc.response.text if exc.response else ""
            logger.warning(
                f"Privy 余额查询失败: wallet_id={wallet_id} chain={chain} "
                f"status={status_code} error={error_text}"
            )
            raise ValueError(f"Privy 余额查询失败: {status_code}") from exc
        except httpx.HTTPError as exc:
            logger.exception(f"请求 Privy 余额接口失败: wallet_id={wallet_id} chain={chain} error={exc}")
            raise ValueError("Privy 余额服务暂时不可用") from exc

    @staticmethod
    def _extract_balances(data: Any, chain: str) -> list[dict[str, Any]]:
        if not isinstance(data, dict):
            logger.error("Privy 余额响应格式异常: chain=%s data=%s", chain, data)
            raise ValueError("Privy 余额响应无效")

        balances = data.get("balances")
        if balances is None:
            return []
        if not isinstance(balances, list):
            logger.error("Privy 余额 balances 字段格式异常: chain=%s balances=%s", chain, balances)
            raise ValueError("Privy 余额响应无效")

        return [item for item in balances if isinstance(item, dict)]

    @staticmethod
    def _find_balance_entry(
        balances: list[dict[str, Any]],
        chain: str,
        assets: set[str],
    ) -> Optional[dict[str, Any]]:
        normalized_chain = chain.strip().lower()
        normalized_assets = {asset.strip().lower() for asset in assets}

        for item in balances:
            item_chain = str(item.get("chain") or "").strip().lower()
            item_asset = str(item.get("asset") or "").strip().lower()
            if item_chain == normalized_chain and item_asset in normalized_assets:
                return item

        return None

    @staticmethod
    def _balance_entry_to_display_amount(
        entry: Optional[dict[str, Any]],
        preferred_keys: tuple[str, ...],
    ) -> str:
        if not entry:
            return "0"

        display_values = entry.get("display_values")
        if isinstance(display_values, dict):
            for key in preferred_keys:
                value = display_values.get(key)
                if value is not None:
                    return str(value)

        raw_value = entry.get("raw_value")
        raw_value_decimals = entry.get("raw_value_decimals")
        if raw_value is None:
            return "0"

        try:
            decimals = int(raw_value_decimals or 0)
            amount = Decimal(str(raw_value))
            if decimals > 0:
                amount /= Decimal(10) ** decimals
            normalized = format(amount.normalize(), "f")
            return normalized if normalized not in {"", "-0"} else "0"
        except (InvalidOperation, TypeError, ValueError):
            logger.warning("Privy 余额原始值解析失败: entry=%s", entry)
            return "0"

    @staticmethod
    def _validate_config() -> None:
        """校验调用 Privy 钱包接口所需配置。"""
        if not settings.PRIVY_APP_ID or not settings.PRIVY_APP_SECRET:
            raise ValueError("未配置 Privy 应用凭证")
