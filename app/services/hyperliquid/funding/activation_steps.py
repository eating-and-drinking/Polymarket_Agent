from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from app.core.config import settings
from app.models.hyperliquid_models import HLUserWallet, HLWalletActivationJob
from app.services.hyperliquid.funding.action_service import (
    HyperliquidActionReceipt,
    HyperliquidFundingActionService,
)
from app.services.hyperliquid.funding.activation_executor import ActivationStepResult


class WalletActivationStepService:
    """资金钱包激活步骤服务。"""

    MAX_AGENT_VALID_DAYS = 178

    def __init__(self, action_service: Optional[HyperliquidFundingActionService] = None):
        self.action_service = action_service or HyperliquidFundingActionService()

    def build_step_handlers(self) -> dict:
        """构建激活执行器所需的步骤处理器映射。"""
        return {
            "deposit": self.run_deposit_step,
            "referral": self.run_referral_step,
            "agent": self.run_agent_step,
            "builder_fee": self.run_builder_fee_step,
        }

    async def run_deposit_step(self, job: HLWalletActivationJob) -> ActivationStepResult:
        """执行入金步骤。
        这里当前只负责通过 USDC transfer 到 Hyperliquid Bridge2 完成入金。
        """
        wallet = self._require_wallet(job)
        amount_usdc = self._require_amount(job.amount_usdc)
        bridge_address = settings.HYPERLIQUID_BRIDGE_ADDRESS.strip()
        if not bridge_address:
            raise ValueError("未配置 HYPERLIQUID_BRIDGE_ADDRESS")

        bridge_receipt = await self.action_service.bridge_usdc(
            wallet=wallet,
            amount_usdc=amount_usdc,
            bridge_address=bridge_address,
        )
        bridge_tx_hash = bridge_receipt.tx_hash
        privy_transaction = None
        if not bridge_tx_hash and bridge_receipt.transaction_id:
            privy_transaction = await self.action_service.wait_for_privy_transaction_hash(
                bridge_receipt.transaction_id,
            )
            bridge_tx_hash = privy_transaction.get("transaction_hash")

        if not bridge_tx_hash:
            raise ValueError("Bridge2 入金交易未返回交易哈希")

        receipt = await self.action_service.wait_for_bridge_transaction_receipt(bridge_tx_hash)
        if receipt.get("status") != 1:
            raise ValueError("Bridge2 入金交易执行失败")
        if not self.action_service.receipt_has_bridge_usdc_transfer(
            receipt=receipt,
            wallet_address=wallet.wallet_address,
            bridge_address=bridge_address,
            amount_usdc=amount_usdc,
        ):
            raise ValueError("Bridge2 入金交易未检测到 USDC 转出事件")

        payload = self._merge_payloads(
            {
                "bridge_address": bridge_address,
                "bridge_tx_hash": bridge_tx_hash,
                "bridge_privy_transaction": privy_transaction,
                "bridge_receipt": receipt,
            },
            bridge_receipt,
        )
        return ActivationStepResult(tx_hash=bridge_tx_hash, payload=payload)

    async def run_referral_step(self, job: HLWalletActivationJob) -> ActivationStepResult:
        """执行邀请码绑定步骤"""
        wallet = self._require_wallet(job)
        referral_code = settings.HYPERLIQUID_REFERRAL_CODE.strip()
        if not referral_code:
            raise ValueError("未配置 HYPERLIQUID_REFERRAL_CODE")

        receipt = await self.action_service.set_referrer(wallet=wallet, referral_code=referral_code)
        payload = self._merge_payloads({"referral_code": referral_code}, receipt)
        return ActivationStepResult(tx_hash=receipt.tx_hash, payload=payload)

    async def run_agent_step(self, job: HLWalletActivationJob) -> ActivationStepResult:
        """执行Agent 授权步骤"""
        wallet = self._require_wallet(job)
        agent_address = (wallet.agent_address or "").strip()
        if not agent_address:
            raise ValueError("资金钱包缺少 Agent 地址")

        agent_valid_until = self._build_agent_valid_until()
        agent_name = self._build_agent_name(agent_valid_until)

        receipt = await self.action_service.approve_agent(
            wallet=wallet,
            agent_address=agent_address,
            agent_name=agent_name,
        )
        payload = self._merge_payloads(
            {
                "agent_address": agent_address,
                "agent_name": agent_name,
                "agent_valid_until": agent_valid_until.isoformat(),
            },
            receipt,
        )
        return ActivationStepResult(tx_hash=receipt.tx_hash, payload=payload)

    async def run_builder_fee_step(self, job: HLWalletActivationJob) -> ActivationStepResult:
        """执行 Builder Fee 授权步骤"""
        wallet = self._require_wallet(job)
        builder_address = settings.HYPERLIQUID_BUILDER_ADDRESS.strip()
        if not builder_address:
            raise ValueError("未配置 HYPERLIQUID_BUILDER_ADDRESS")

        receipt = await self.action_service.approve_builder_fee(
            wallet=wallet,
            builder_address=builder_address,
            max_fee_rate=settings.HYPERLIQUID_BUILDER_FEE_RATE,
        )
        payload = self._merge_payloads(
            {
                "builder_address": builder_address,
                "max_fee_rate": settings.HYPERLIQUID_BUILDER_FEE_RATE,
            },
            receipt,
        )
        return ActivationStepResult(tx_hash=receipt.tx_hash, payload=payload)

    @staticmethod
    def _merge_payloads(
        base_payload: Optional[dict],
        *receipts: Optional[HyperliquidActionReceipt],
    ) -> dict:
        payload = dict(base_payload or {})
        for receipt in receipts:
            if receipt and receipt.payload:
                payload.update(receipt.payload)
        return payload

    @staticmethod
    def _require_wallet(job: HLWalletActivationJob) -> HLUserWallet:
        wallet = job.wallet
        if not wallet:
            raise ValueError("激活任务缺少资金钱包")
        return wallet

    @staticmethod
    def _require_amount(amount_usdc: Optional[Decimal]) -> Decimal:
        if amount_usdc is None:
            raise ValueError("激活任务缺少金额")
        return amount_usdc

    @classmethod
    def _build_agent_valid_until(cls) -> datetime:
        return datetime.now(timezone.utc) + timedelta(days=cls.MAX_AGENT_VALID_DAYS)

    @classmethod
    def _build_agent_name(cls, valid_until: datetime) -> str:
        valid_until_ms = int(valid_until.timestamp() * 1000)
        return f"Bot valid_until {valid_until_ms}"
