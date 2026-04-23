import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any, Awaitable, Callable, Optional

import httpx
import msgpack
from eth_abi import encode
from web3 import Web3

from app.core.config import settings
from app.models.hyperliquid_models import HLUserWallet
from app.services.hyperliquid.api.hyperliquid_api_client import HyperliquidAPIClient, get_hyperliquid_client
from app.services.privy.wallet_service import PrivyWalletService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

@dataclass
class HyperliquidActionReceipt:
    """Hyperliquid 动作执行结果。"""

    tx_hash: Optional[str] = None
    transaction_id: Optional[str] = None
    user_operation_hash: Optional[str] = None
    payload: Optional[dict[str, Any]] = None


class HyperliquidFundingActionService:
    """资金钱包激活所需的 Hyperliquid 动作接口。"""

    ARBITRUM_MAINNET_CAIP2 = "eip155:42161"
    ARBITRUM_SEPOLIA_CAIP2 = "eip155:421614"
    ARBITRUM_MAINNET_SIGNATURE_CHAIN_ID = 0xA4B1
    ARBITRUM_SEPOLIA_SIGNATURE_CHAIN_ID = 0x66EEE
    ERC20_TRANSFER_SELECTOR = bytes.fromhex("a9059cbb")
    ERC20_NONCES_SELECTOR = Web3.keccak(text="nonces(address)")[:4]
    BRIDGE2_BATCHED_DEPOSIT_WITH_PERMIT_SELECTOR = Web3.keccak(
        text="batchedDepositWithPermit((address,uint64,uint64,(uint256,uint256,uint8))[])"
    )[:4]
    ERC20_TRANSFER_TOPIC = Web3.keccak(text="Transfer(address,address,uint256)").hex()
    USDC_PERMIT_NAME = "USD Coin"
    USDC_PERMIT_VERSION = "2"
    PERMIT_DEADLINE_SECONDS = 30 * 60
    HYPERLIQUID_ACCOUNT_READY_TIMEOUT_SECONDS = 90
    HYPERLIQUID_ACCOUNT_READY_RETRY_INTERVAL_SECONDS = 3
    HYPERLIQUID_ACCOUNT_READY_INITIAL_DELAY_SECONDS = 1
    HYPERLIQUID_ACCOUNT_READY_MAX_DELAY_SECONDS = 5
    ARBITRUM_RPC_TIMEOUT_SECONDS = 10.0

    def __init__(
        self,
        privy_wallet_service: Optional[PrivyWalletService] = None,
        api_client: Optional[HyperliquidAPIClient] = None,
    ):
        self.privy_wallet_service = privy_wallet_service or PrivyWalletService()
        self.api_client = api_client or get_hyperliquid_client(use_testnet=settings.USE_TESTNET)

    async def bridge_usdc(
        self,
        wallet: HLUserWallet,
        amount_usdc: Decimal,
        bridge_address: str,
    ) -> HyperliquidActionReceipt:
        """执行 Arbitrum USDC 到 Hyperliquid Bridge2 的入金。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        wallet_address = Web3.to_checksum_address(wallet.wallet_address)
        bridge_contract_address = Web3.to_checksum_address(bridge_address)
        amount_raw = self._to_usdc_base_units(amount_usdc)
        if amount_raw > (2**64 - 1):
            raise ValueError("入金金额超出 Bridge2 支持范围")

        transaction = {
            "from": wallet_address,
            "to": Web3.to_checksum_address(self._get_usdc_contract_address()),
            "data": self._build_erc20_transfer_data(
                to_address=bridge_contract_address,
                amount_raw=amount_raw,
            ),
            "value": "0x0",
        }
        result = await self.privy_wallet_service.send_transaction(
            wallet_id=privy_wallet_id,
            caip2=self._get_arbitrum_caip2(),
            transaction=transaction,
            sponsor=True,
        )
        tx_hash = self._extract_tx_hash(result)
        transaction_id = self._extract_transaction_id(result)
        user_operation_hash = self._extract_user_operation_hash(result)
        return HyperliquidActionReceipt(
            tx_hash=tx_hash,
            transaction_id=transaction_id,
            user_operation_hash=user_operation_hash,
            payload={
                "bridge_rpc_result": result,
                "bridge_privy_transaction_id": transaction_id,
                "bridge_user_operation_hash": user_operation_hash,
                "bridge_amount_usdc": str(amount_usdc),
                "bridge_transfer_method": "usdc_transfer",
            },
        )

    async def wait_for_privy_transaction_hash(
        self,
        transaction_id: str,
        timeout_seconds: int = 180,
        poll_interval: float = 3.0,
    ) -> dict[str, Any]:
        """等待 Privy sponsored transaction 产出链上交易哈希。"""
        if not transaction_id:
            raise ValueError("缺少 Privy transaction_id")

        deadline = asyncio.get_event_loop().time() + timeout_seconds
        terminal_failed_statuses = {"execution_reverted", "failed", "provider_error"}
        while True:
            transaction = await self.privy_wallet_service.get_transaction(transaction_id)
            tx_hash = transaction.get("transaction_hash")
            if isinstance(tx_hash, str) and tx_hash.startswith("0x"):
                return transaction

            tx_status = str(transaction.get("status") or "").lower()
            if tx_status in terminal_failed_statuses:
                raise ValueError(f"Privy sponsored transaction 执行失败: status={tx_status}")

            if asyncio.get_event_loop().time() >= deadline:
                raise ValueError(f"等待 Privy sponsored transaction 上链超时: transaction_id={transaction_id}")

            await asyncio.sleep(poll_interval)

    async def wait_for_bridge_transaction_receipt(
        self,
        tx_hash: str,
        timeout_seconds: int = 60,
        poll_interval: float = 3.0,
    ) -> dict[str, Any]:
        """等待 Bridge2 入金交易上链确认（异步轮询，复用连接）。"""
        provider_url = settings.ARBITRUM_SEPOLIA_RPC_URL if settings.USE_TESTNET else settings.ARBITRUM_RPC_URL
        if not provider_url:
            raise ValueError("未配置 Arbitrum RPC 地址")

        deadline = asyncio.get_event_loop().time() + timeout_seconds
        async with httpx.AsyncClient(timeout=10.0) as client:
            while True:
                try:
                    resp = await client.post(
                        provider_url,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "eth_getTransactionReceipt",
                            "params": [tx_hash],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                except httpx.HTTPError as exc:
                    raise ValueError(f"查询交易回执失败: {exc}") from exc

                result = data.get("result")
                if result is not None:
                    tx_status = int(result.get("status", "0x0"), 16)
                    return {
                        "transaction_hash": result.get("transactionHash", tx_hash),
                        "block_number": int(result.get("blockNumber", "0x0"), 16),
                        "status": tx_status,
                        "logs": result.get("logs") or [],
                    }

                if asyncio.get_event_loop().time() >= deadline:
                    raise ValueError(f"等待交易上链超时: tx_hash={tx_hash}")

                await asyncio.sleep(poll_interval)

    async def set_referrer(
        self,
        wallet: HLUserWallet,
        referral_code: str,
    ) -> HyperliquidActionReceipt:
        """执行 setReferrer 动作。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        response, nonce, typed_data = await self._submit_exchange_action_with_account_ready_retry(
            wallet_address=wallet.wallet_address,
            action_type="setReferrer",
            request_factory=lambda: self._build_set_referrer_request(
                privy_wallet_id=privy_wallet_id,
                referral_code=referral_code,
            ),
        )
        return HyperliquidActionReceipt(
            payload={
                "exchange_response": response,
                "nonce": nonce,
                "typed_data": typed_data,
            }
        )

    async def approve_agent(
        self,
        wallet: HLUserWallet,
        agent_address: str,
        agent_name: str,
    ) -> HyperliquidActionReceipt:
        """执行 approveAgent 动作。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        response, nonce, typed_data = await self._submit_exchange_action_with_account_ready_retry(
            wallet_address=wallet.wallet_address,
            action_type="approveAgent",
            request_factory=lambda: self._build_approve_agent_request(
                privy_wallet_id=privy_wallet_id,
                agent_address=agent_address,
                agent_name=agent_name,
            ),
        )
        return HyperliquidActionReceipt(
            payload={
                "exchange_response": response,
                "nonce": nonce,
                "typed_data": typed_data,
            }
        )

    async def approve_builder_fee(
        self,
        wallet: HLUserWallet,
        builder_address: str,
        max_fee_rate: float,
    ) -> HyperliquidActionReceipt:
        """执行 approveBuilderFee 动作。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        max_fee_rate_str = self.percent_to_hyperliquid_fee_rate_str(max_fee_rate)
        response, nonce, typed_data = await self._submit_exchange_action_with_account_ready_retry(
            wallet_address=wallet.wallet_address,
            action_type="approveBuilderFee",
            request_factory=lambda: self._build_approve_builder_fee_request(
                privy_wallet_id=privy_wallet_id,
                builder_address=builder_address,
                max_fee_rate_str=max_fee_rate_str,
            ),
        )
        return HyperliquidActionReceipt(
            payload={
                "exchange_response": response,
                "nonce": nonce,
                "typed_data": typed_data,
                "max_fee_rate": max_fee_rate_str,
            }
        )

    async def withdraw_to_arbitrum(
        self,
        wallet: HLUserWallet,
        amount_usdc: Decimal,
        destination_address: str,
    ) -> HyperliquidActionReceipt:
        """执行 Hyperliquid -> Arbitrum 提现。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        amount_str = self._format_usdc_amount(amount_usdc)
        destination = Web3.to_checksum_address(destination_address)
        response, nonce, typed_data = await self._submit_exchange_action_with_account_ready_retry(
            wallet_address=wallet.wallet_address,
            action_type="withdraw3",
            request_factory=lambda: self._build_withdraw_request(
                privy_wallet_id=privy_wallet_id,
                amount_str=amount_str,
                destination=destination,
            ),
        )
        return HyperliquidActionReceipt(
            payload={
                "exchange_response": response,
                "nonce": nonce,
                "typed_data": typed_data,
                "amount_usdc": amount_str,
                "destination": destination,
            }
        )

    async def transfer_on_arbitrum(
        self,
        wallet: HLUserWallet,
        destination_address: str,
        asset: str,
        amount: Decimal,
        sponsor: bool,
    ) -> HyperliquidActionReceipt:
        """执行 Arbitrum 资金钱包到外部地址转账。"""
        privy_wallet_id = self._require_privy_wallet_id(wallet)
        wallet_address = Web3.to_checksum_address(wallet.wallet_address)
        destination = Web3.to_checksum_address(destination_address)
        normalized_asset = asset.strip().upper()

        if normalized_asset == "USDC":
            amount_raw = self._to_usdc_base_units(amount)
            transaction = {
                "from": wallet_address,
                "to": Web3.to_checksum_address(self._get_usdc_contract_address()),
                "data": self._build_erc20_transfer_data(
                    to_address=destination,
                    amount_raw=amount_raw,
                ),
                "value": "0x0",
            }
        elif normalized_asset == "ETH":
            amount_raw = self._to_eth_base_units(amount)
            transaction = {
                "from": wallet_address,
                "to": destination,
                "value": hex(amount_raw),
            }
        else:
            raise ValueError("当前仅支持 USDC 或 ETH 转账")

        result = await self.privy_wallet_service.send_transaction(
            wallet_id=privy_wallet_id,
            caip2=self._get_arbitrum_caip2(),
            transaction=transaction,
            sponsor=sponsor,
        )
        tx_hash = self._extract_tx_hash(result)
        transaction_id = self._extract_transaction_id(result)
        user_operation_hash = self._extract_user_operation_hash(result)
        return HyperliquidActionReceipt(
            tx_hash=tx_hash,
            transaction_id=transaction_id,
            user_operation_hash=user_operation_hash,
            payload={
                "transfer_rpc_result": result,
                "asset": normalized_asset,
                "amount": self._format_transfer_amount(normalized_asset, amount),
                "destination": destination,
                "sponsored": sponsor,
            },
        )

    async def estimate_arbitrum_transfer_fee(
        self,
        wallet_address: str,
        destination_address: str,
        asset: str,
        amount: Decimal,
    ) -> dict[str, Decimal | int]:
        """估算 Arbitrum 外部转账所需的 gas 费用。"""
        sender = Web3.to_checksum_address(wallet_address)
        destination = Web3.to_checksum_address(destination_address)
        normalized_asset = asset.strip().upper()

        if normalized_asset == "USDC":
            amount_raw = self._to_usdc_base_units(amount)
            transaction = {
                "from": sender,
                "to": Web3.to_checksum_address(self._get_usdc_contract_address()),
                "data": self._build_erc20_transfer_data(
                    to_address=destination,
                    amount_raw=amount_raw,
                ),
                "value": "0x0",
            }
        elif normalized_asset == "ETH":
            amount_raw = self._to_eth_base_units(amount)
            transaction = {
                "from": sender,
                "to": destination,
                "value": hex(amount_raw),
            }
        else:
            raise ValueError("当前仅支持 USDC 或 ETH 转账")

        async with httpx.AsyncClient(timeout=self.ARBITRUM_RPC_TIMEOUT_SECONDS) as client:
            gas_price_hex = await self._call_arbitrum_rpc(
                client,
                "eth_gasPrice",
                [],
            )
            gas_limit_hex = await self._call_arbitrum_rpc(
                client,
                "eth_estimateGas",
                [
                    {
                        "from": transaction["from"],
                        "to": transaction["to"],
                        "data": transaction.get("data"),
                        "value": transaction.get("value", "0x0"),
                    }
                ],
            )

        gas_price_wei = int(gas_price_hex, 16)
        gas_limit_wei = int(gas_limit_hex, 16)
        required_fee_wei = gas_price_wei * gas_limit_wei
        required_fee_eth = Decimal(required_fee_wei) / (Decimal(10) ** 18)
        return {
            "gas_price_wei": gas_price_wei,
            "gas_limit_wei": gas_limit_wei,
            "required_fee_wei": required_fee_wei,
            "required_fee_eth": required_fee_eth,
        }

    async def wait_for_hyperliquid_account_ready(self, wallet_address: str) -> None:
        """等待刚入金的钱包被 Hyperliquid 识别，避免后续写操作过早发起。"""
        deadline = asyncio.get_event_loop().time() + self.HYPERLIQUID_ACCOUNT_READY_TIMEOUT_SECONDS
        delay_seconds = self.HYPERLIQUID_ACCOUNT_READY_INITIAL_DELAY_SECONDS
        while True:
            try:
                await self.api_client.get_clearinghouse_state(wallet_address)
                return
            except Exception as exc:
                error_message = str(exc)
                if not self._is_account_not_ready_error(error_message):
                    raise
                if asyncio.get_event_loop().time() >= deadline:
                    raise

                logger.info(
                    "Hyperliquid 账户尚未就绪，继续等待: wallet=%s delay=%ss error=%s",
                    wallet_address,
                    delay_seconds,
                    error_message,
                )
                await asyncio.sleep(delay_seconds)
                delay_seconds = min(delay_seconds + 1, self.HYPERLIQUID_ACCOUNT_READY_MAX_DELAY_SECONDS)

    async def _submit_exchange_action_with_account_ready_retry(
        self,
        wallet_address: str,
        action_type: str,
        request_factory: Callable[[], Awaitable[tuple[dict[str, Any], int, dict[str, Any], dict[str, Any]]]],
    ) -> tuple[dict[str, Any], int, dict[str, Any]]:
        """处理账户未就绪场景，并在重试时重新生成 nonce 和签名。"""
        deadline = asyncio.get_event_loop().time() + self.HYPERLIQUID_ACCOUNT_READY_TIMEOUT_SECONDS
        attempt = 0
        while True:
            attempt += 1
            action, nonce, signature, typed_data = await request_factory()
            try:
                response = await self.api_client.post_exchange_action(
                    action=action,
                    nonce=nonce,
                    signature=signature,
                )
                return response, nonce, typed_data
            except Exception as exc:
                error_message = str(exc)
                if self._is_set_referrer_already_applied(action_type=action_type, error_message=error_message):
                    logger.info(
                        "Hyperliquid 邀请码已绑定，按幂等成功处理: action=%s attempt=%s error=%s",
                        action_type,
                        attempt,
                        error_message,
                    )
                    return {
                        "status": "ok",
                        "response": "Referrer already set",
                    }, nonce, typed_data

                account_not_ready = self._is_account_not_ready_error(error_message)
                if not account_not_ready or asyncio.get_event_loop().time() >= deadline:
                    raise

                logger.info(
                    "Hyperliquid 账户尚未就绪，等待后重试: action=%s attempt=%s error=%s",
                    action_type,
                    attempt,
                    error_message,
                )
                await self.wait_for_hyperliquid_account_ready(wallet_address)

    async def _build_set_referrer_request(
        self,
        privy_wallet_id: str,
        referral_code: str,
    ) -> tuple[dict[str, Any], int, dict[str, Any], dict[str, Any]]:
        nonce = self._get_timestamp_ms()
        action = {
            "type": "setReferrer",
            "code": referral_code,
        }
        typed_data = self._build_l1_typed_data(action=action, nonce=nonce)
        signature_hex = await self.privy_wallet_service.sign_typed_data(wallet_id=privy_wallet_id, typed_data=typed_data)
        return action, nonce, self._split_signature(signature_hex), typed_data

    async def _build_approve_agent_request(
        self,
        privy_wallet_id: str,
        agent_address: str,
        agent_name: str,
    ) -> tuple[dict[str, Any], int, dict[str, Any], dict[str, Any]]:
        nonce = self._get_timestamp_ms()
        action = {
            "type": "approveAgent",
            "agentAddress": Web3.to_checksum_address(agent_address),
            "agentName": agent_name,
            "nonce": nonce,
            "signatureChainId": hex(self._get_signature_chain_id()),
            "hyperliquidChain": self._get_hyperliquid_chain_name(),
        }
        typed_data = self._build_user_signed_typed_data(
            primary_type="HyperliquidTransaction:ApproveAgent",
            payload_types=[
                {"name": "hyperliquidChain", "type": "string"},
                {"name": "agentAddress", "type": "address"},
                {"name": "agentName", "type": "string"},
                {"name": "nonce", "type": "uint64"},
            ],
            action=action,
        )
        signature_hex = await self.privy_wallet_service.sign_typed_data(wallet_id=privy_wallet_id, typed_data=typed_data)
        return action, nonce, self._split_signature(signature_hex), typed_data

    async def _build_approve_builder_fee_request(
        self,
        privy_wallet_id: str,
        builder_address: str,
        max_fee_rate_str: str,
    ) -> tuple[dict[str, Any], int, dict[str, Any], dict[str, Any]]:
        nonce = self._get_timestamp_ms()
        action = {
            "type": "approveBuilderFee",
            "maxFeeRate": max_fee_rate_str,
            "builder": Web3.to_checksum_address(builder_address),
            "nonce": nonce,
            "signatureChainId": hex(self._get_signature_chain_id()),
            "hyperliquidChain": self._get_hyperliquid_chain_name(),
        }
        typed_data = self._build_user_signed_typed_data(
            primary_type="HyperliquidTransaction:ApproveBuilderFee",
            payload_types=[
                {"name": "hyperliquidChain", "type": "string"},
                {"name": "maxFeeRate", "type": "string"},
                {"name": "builder", "type": "address"},
                {"name": "nonce", "type": "uint64"},
            ],
            action=action,
        )
        signature_hex = await self.privy_wallet_service.sign_typed_data(wallet_id=privy_wallet_id, typed_data=typed_data)
        return action, nonce, self._split_signature(signature_hex), typed_data

    async def _build_withdraw_request(
        self,
        privy_wallet_id: str,
        amount_str: str,
        destination: str,
    ) -> tuple[dict[str, Any], int, dict[str, Any], dict[str, Any]]:
        nonce = self._get_timestamp_ms()
        action = {
            "type": "withdraw3",
            "hyperliquidChain": self._get_hyperliquid_chain_name(),
            "signatureChainId": hex(self._get_signature_chain_id()),
            "amount": amount_str,
            "destination": destination,
            "time": nonce,
        }
        typed_data = self._build_user_signed_typed_data(
            primary_type="HyperliquidTransaction:Withdraw",
            payload_types=[
                {"name": "hyperliquidChain", "type": "string"},
                {"name": "destination", "type": "string"},
                {"name": "amount", "type": "string"},
                {"name": "time", "type": "uint64"},
            ],
            action=action,
        )
        signature_hex = await self.privy_wallet_service.sign_typed_data(
            wallet_id=privy_wallet_id,
            typed_data=typed_data,
        )
        return action, nonce, self._split_signature(signature_hex), typed_data

    @staticmethod
    def _is_account_not_ready_error(error_message: str) -> bool:
        return "User or API Wallet" in error_message and "does not exist" in error_message

    @staticmethod
    def _is_set_referrer_already_applied(action_type: str, error_message: str) -> bool:
        return action_type == "setReferrer" and "Referrer already set" in error_message

    def receipt_has_bridge_usdc_transfer(
        self,
        receipt: dict[str, Any],
        wallet_address: str,
        bridge_address: str,
        amount_usdc: Decimal,
    ) -> bool:
        """确认 Bridge2 交易确实把 USDC 从资金钱包转到了 Bridge 合约。"""
        logs = receipt.get("logs") or []
        if not isinstance(logs, list):
            return False

        amount_raw = self._to_usdc_base_units(amount_usdc)
        usdc_address = Web3.to_checksum_address(self._get_usdc_contract_address()).lower()
        from_topic = self._address_to_topic(wallet_address)
        to_topic = self._address_to_topic(bridge_address)
        transfer_topic = self._normalize_topic(self.ERC20_TRANSFER_TOPIC)

        for log in logs:
            if not isinstance(log, dict):
                continue
            if str(log.get("address") or "").lower() != usdc_address:
                continue

            topics = log.get("topics") or []
            if len(topics) < 3:
                continue
            if self._normalize_topic(str(topics[0])) != transfer_topic:
                continue
            if self._normalize_topic(str(topics[1])) != from_topic:
                continue
            if self._normalize_topic(str(topics[2])) != to_topic:
                continue

            data = str(log.get("data") or "0x0")
            try:
                if int(data, 16) == amount_raw:
                    return True
            except ValueError:
                continue

        return False

    @classmethod
    def percent_to_tenths_of_bps_str(cls, fee_rate_percent: float | Decimal) -> str:
        """将百分比费率转换为 Hyperliquid 的 0.1bps 字符串。"""
        percent = Decimal(str(fee_rate_percent))
        tenths_bps = (percent * Decimal("1000")).quantize(Decimal("1"), rounding=ROUND_DOWN)
        return str(int(tenths_bps))

    @staticmethod
    def percent_to_hyperliquid_fee_rate_str(fee_rate_percent: float | Decimal) -> str:
        """将百分比费率转换为 Hyperliquid /exchange 期望的百分比字符串。"""
        percent = Decimal(str(fee_rate_percent)).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
        normalized = format(percent.normalize(), "f")
        if "." in normalized:
            normalized = normalized.rstrip("0").rstrip(".")
        return f"{normalized}%"

    @staticmethod
    def _split_signature(signature_hex: str) -> dict[str, Any]:
        raw = bytes.fromhex(signature_hex.removeprefix("0x"))
        if len(raw) != 65:
            raise ValueError("Privy 返回的签名长度无效")

        v = raw[64]
        if v in (0, 1):
            v += 27
        return {
            "r": f"0x{raw[:32].hex()}",
            "s": f"0x{raw[32:64].hex()}",
            "v": v,
        }

    def _build_l1_typed_data(self, action: dict[str, Any], nonce: int) -> dict[str, Any]:
        action_hash = self._action_hash(action=action, nonce=nonce)
        source = "b" if settings.USE_TESTNET else "a"
        return {
            "domain": {
                "chainId": 1337,
                "name": "Exchange",
                "verifyingContract": "0x0000000000000000000000000000000000000000",
                "version": "1",
            },
            "types": {
                "Agent": [
                    {"name": "source", "type": "string"},
                    {"name": "connectionId", "type": "bytes32"},
                ],
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
            },
            "primary_type": "Agent",
            "message": {
                "source": source,
                "connectionId": f"0x{action_hash.hex()}",
            },
        }

    def _build_user_signed_typed_data(
        self,
        primary_type: str,
        payload_types: list[dict[str, str]],
        action: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "domain": {
                "name": "HyperliquidSignTransaction",
                "version": "1",
                "chainId": self._get_signature_chain_id(),
                "verifyingContract": "0x0000000000000000000000000000000000000000",
            },
            "types": {
                primary_type: payload_types,
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
            },
            "primary_type": primary_type,
            "message": action,
        }

    @staticmethod
    def _extract_tx_hash(result: dict[str, Any]) -> Optional[str]:
        for key in ("data", "hash", "result", "transactionHash", "txHash"):
            value = result.get(key)
            if isinstance(value, str) and value.startswith("0x"):
                return value
            if isinstance(value, dict):
                nested = value.get("hash") or value.get("transactionHash") or value.get("txHash")
                if isinstance(nested, str) and nested.startswith("0x"):
                    return nested
        return None

    @staticmethod
    def _extract_transaction_id(result: dict[str, Any]) -> Optional[str]:
        return HyperliquidFundingActionService._extract_nested_str(result, "transaction_id")

    @staticmethod
    def _extract_user_operation_hash(result: dict[str, Any]) -> Optional[str]:
        return HyperliquidFundingActionService._extract_nested_str(result, "user_operation_hash")

    @staticmethod
    def _extract_nested_str(result: dict[str, Any], key: str) -> Optional[str]:
        value = result.get(key)
        if isinstance(value, str) and value:
            return value

        data = result.get("data")
        if isinstance(data, dict):
            nested = data.get(key)
            if isinstance(nested, str) and nested:
                return nested

        return None

    @staticmethod
    def _require_privy_wallet_id(wallet: HLUserWallet) -> str:
        privy_wallet_id = (wallet.privy_wallet_id or "").strip()
        if not privy_wallet_id:
            raise ValueError("资金钱包缺少 Privy wallet_id")
        return privy_wallet_id

    @staticmethod
    def _to_usdc_base_units(amount_usdc: Decimal) -> int:
        if amount_usdc <= 0:
            raise ValueError("入金金额必须大于 0")
        raw = (amount_usdc * Decimal("1000000")).quantize(Decimal("1"), rounding=ROUND_DOWN)
        return int(raw)

    @staticmethod
    def _to_eth_base_units(amount_eth: Decimal) -> int:
        if amount_eth <= 0:
            raise ValueError("转账金额必须大于 0")
        raw = (amount_eth * Decimal("1000000000000000000")).quantize(Decimal("1"), rounding=ROUND_DOWN)
        return int(raw)

    @staticmethod
    def _format_usdc_amount(amount_usdc: Decimal) -> str:
        if amount_usdc <= 0:
            raise ValueError("提现金额必须大于 0")
        normalized = amount_usdc.quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
        return format(normalized.normalize(), "f")

    @classmethod
    def _format_transfer_amount(cls, asset: str, amount: Decimal) -> str:
        normalized_asset = asset.strip().upper()
        if normalized_asset == "USDC":
            return cls._format_usdc_amount(amount)
        if normalized_asset == "ETH":
            if amount <= 0:
                raise ValueError("转账金额必须大于 0")
            normalized = amount.quantize(Decimal("0.000000000000000001"), rounding=ROUND_DOWN)
            return format(normalized.normalize(), "f")
        raise ValueError("当前仅支持 USDC 或 ETH 转账")

    async def _call_arbitrum_rpc(self, client: httpx.AsyncClient, method: str, params: list[Any]) -> str:
        provider_url = settings.ARBITRUM_SEPOLIA_RPC_URL if settings.USE_TESTNET else settings.ARBITRUM_RPC_URL
        if not provider_url:
            raise ValueError("未配置 Arbitrum RPC 地址")

        try:
            response = await client.post(
                provider_url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": params,
                },
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise ValueError(f"查询 Arbitrum 网络失败: {exc}") from exc

        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, str) and result.startswith("0x"):
            return result

        error_data = payload.get("error") if isinstance(payload, dict) else None
        error_message = error_data.get("message") if isinstance(error_data, dict) else None
        raise ValueError(error_message or "查询 Arbitrum 网络失败")

    @classmethod
    def _build_erc20_transfer_data(cls, to_address: str, amount_raw: int) -> str:
        padded_address = bytes.fromhex(Web3.to_checksum_address(to_address)[2:]).rjust(32, b"\x00")
        padded_amount = amount_raw.to_bytes(32, byteorder="big")
        return f"0x{(cls.ERC20_TRANSFER_SELECTOR + padded_address + padded_amount).hex()}"

    @classmethod
    def _build_bridge2_batched_deposit_with_permit_data(
        cls,
        user: str,
        amount_raw: int,
        deadline: int,
        signature: dict[str, Any],
    ) -> str:
        encoded = encode(
            ["(address,uint64,uint64,(uint256,uint256,uint8))[]"],
            [
                [
                    (
                        Web3.to_checksum_address(user),
                        amount_raw,
                        deadline,
                        (
                            int(str(signature["r"]), 16),
                            int(str(signature["s"]), 16),
                            int(signature["v"]),
                        ),
                    )
                ]
            ],
        )
        return f"0x{(cls.BRIDGE2_BATCHED_DEPOSIT_WITH_PERMIT_SELECTOR + encoded).hex()}"

    async def _fetch_erc20_nonce(self, owner: str) -> int:
        provider_url = settings.ARBITRUM_SEPOLIA_RPC_URL if settings.USE_TESTNET else settings.ARBITRUM_RPC_URL
        if not provider_url:
            raise ValueError("未配置 Arbitrum RPC 地址")

        contract_address = self._get_usdc_contract_address()
        call_data = self._build_address_call_data(self.ERC20_NONCES_SELECTOR, owner)

        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(
                    provider_url,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "eth_call",
                        "params": [
                            {
                                "to": Web3.to_checksum_address(contract_address),
                                "data": call_data,
                            },
                            "latest",
                        ],
                    },
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise ValueError(f"查询 USDC permit nonce 失败: {exc}") from exc

        result = response.json().get("result")
        if not isinstance(result, str) or not result.startswith("0x"):
            raise ValueError("查询 USDC permit nonce 返回异常")
        return int(result, 16)

    @staticmethod
    def _build_address_call_data(selector: bytes, address: str) -> str:
        padded_address = bytes.fromhex(Web3.to_checksum_address(address)[2:]).rjust(32, b"\x00")
        return f"0x{(selector + padded_address).hex()}"

    @classmethod
    def _address_to_topic(cls, address: str) -> str:
        checksum = Web3.to_checksum_address(address)
        return "0x" + checksum[2:].lower().rjust(64, "0")

    @staticmethod
    def _normalize_topic(topic: str) -> str:
        normalized = topic.lower()
        return normalized if normalized.startswith("0x") else f"0x{normalized}"

    def _build_usdc_permit_typed_data(
        self,
        owner: str,
        spender: str,
        value: int,
        nonce: int,
        deadline: int,
    ) -> dict[str, Any]:
        return {
            "domain": {
                "name": self.USDC_PERMIT_NAME,
                "version": self.USDC_PERMIT_VERSION,
                "chainId": self._get_signature_chain_id(),
                "verifyingContract": self._get_usdc_contract_address(),
            },
            "types": {
                "Permit": [
                    {"name": "owner", "type": "address"},
                    {"name": "spender", "type": "address"},
                    {"name": "value", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                ],
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
            },
            "primary_type": "Permit",
            "message": {
                "owner": Web3.to_checksum_address(owner),
                "spender": Web3.to_checksum_address(spender),
                "value": value,
                "nonce": nonce,
                "deadline": deadline,
            },
        }

    def _action_hash(self, action: dict[str, Any], nonce: int) -> bytes:
        data = self._pack_msgpack(action)
        data += nonce.to_bytes(8, byteorder="big", signed=False)
        data += b"\x00"
        return Web3.keccak(data)

    def _get_arbitrum_caip2(self) -> str:
        return self.ARBITRUM_SEPOLIA_CAIP2 if settings.USE_TESTNET else self.ARBITRUM_MAINNET_CAIP2

    def _get_signature_chain_id(self) -> int:
        return self.ARBITRUM_SEPOLIA_SIGNATURE_CHAIN_ID if settings.USE_TESTNET else self.ARBITRUM_MAINNET_SIGNATURE_CHAIN_ID

    def _get_hyperliquid_chain_name(self) -> str:
        return "Testnet" if settings.USE_TESTNET else "Mainnet"

    def _get_usdc_contract_address(self) -> str:
        return settings.USDC_SEPOLIA_ADDRESS if settings.USE_TESTNET else settings.USDC_CONTRACT_ADDRESS

    @staticmethod
    def _get_timestamp_ms() -> int:
        return int(time.time() * 1000)

    @staticmethod
    def _get_timestamp_seconds() -> int:
        return int(time.time())

    def _pack_msgpack(self, value: Any) -> bytes:
        return msgpack.packb(value, use_bin_type=True)
