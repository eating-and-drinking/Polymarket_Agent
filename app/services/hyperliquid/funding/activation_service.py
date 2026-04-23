from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.hyperliquid_models import (
    HLFundingTrade,
    HLUserWallet,
    HLWalletActivationEvent,
    HLWalletActivationJob,
    HLWalletAuthStatus,
)
from app.services.hyperliquid.api.hyperliquid_api_client import HyperliquidAPIClient, get_hyperliquid_client
from app.services.hyperliquid.funding.agent_key_service import AgentKeyBundle
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class WalletActivationService:
    """资金钱包激活任务服务。"""

    STEP_ORDER = ("deposit", "referral", "agent", "builder_fee")
    ACTIVE_JOB_STATUSES = {"pending", "running"}
    STEP_ACTION_TYPE_MAP = {
        "deposit": "bridge_usdc",
        "referral": "set_referrer",
        "agent": "approve_agent",
        "builder_fee": "approve_builder_fee",
    }

    def __init__(
        self,
        db: AsyncSession,
        api_client: Optional[HyperliquidAPIClient] = None,
    ):
        self.db = db
        self.api_client = api_client or get_hyperliquid_client()

    async def create_or_get_activation_job(
        self,
        user_id: int,
        wallet: HLUserWallet,
        amount_usdc: Optional[Decimal] = None,
        start_step: Optional[str] = None,
        skip_deposit_if_account_ready: bool = False,
    ) -> HLWalletActivationJob:
        """创建激活任务，若已有进行中的任务则直接复用。"""
        auth_status = wallet.auth_status
        if not auth_status:
            raise ValueError("资金钱包缺少授权状态记录")
        if not auth_status.session_signer_authorized:
            raise ValueError("资金钱包尚未完成 Session Signer 授权")
        if auth_status.all_authorized and not self._allows_deposit_only_retry(start_step):
            raise ValueError("资金钱包已完成激活")

        existing_job = await self.get_active_job_for_wallet(wallet.id)
        if existing_job:
            existing_job_id = existing_job.id
            if auth_status.activation_status != existing_job.status or auth_status.last_job_id != existing_job.id:
                auth_status.activation_status = existing_job.status
                auth_status.last_job_id = existing_job.id
                await self.db.commit()
            return await self.get_job_by_id(user_id=user_id, job_id=existing_job_id) or existing_job

        if skip_deposit_if_account_ready:
            await self._mark_deposit_ready_from_existing_hyperliquid_account(wallet, auth_status)

        next_step = self._resolve_start_step(auth_status=auth_status, start_step=start_step)

        now = datetime.now(timezone.utc)
        job = HLWalletActivationJob(
            wallet_id=wallet.id,
            user_id=user_id,
            amount_usdc=amount_usdc,
            start_step=next_step,
            current_step=next_step,
            status="pending",
            started_at=now,
        )
        self.db.add(job)
        try:
            await self.db.flush()
        except IntegrityError:
            await self.db.rollback()
            existing_job = await self.get_active_job_for_wallet(wallet.id)
            if existing_job:
                existing_job_id = existing_job.id
                if auth_status.activation_status != existing_job.status or auth_status.last_job_id != existing_job.id:
                    auth_status.activation_status = existing_job.status
                    auth_status.last_job_id = existing_job.id
                    await self.db.commit()
                return await self.get_job_by_id(user_id=user_id, job_id=existing_job_id) or existing_job
            raise

        event = HLWalletActivationEvent(
            job_id=job.id,
            step=next_step,
            level="info",
            message="激活任务已创建，等待执行",
            payload={
                "wallet_address": wallet.wallet_address,
                "start_step": next_step,
                "amount_usdc": str(amount_usdc) if amount_usdc is not None else None,
                "skip_deposit_if_account_ready": skip_deposit_if_account_ready,
            },
        )
        self.db.add(event)

        auth_status.activation_status = "pending"
        auth_status.error_step = None
        auth_status.error_message = None
        auth_status.last_job_id = job.id

        job_id = job.id
        await self.db.commit()
        return await self.get_job_by_id(user_id=user_id, job_id=job_id)

    async def get_job_by_id(
        self,
        user_id: int,
        job_id: int,
        include_events: bool = True,
    ) -> Optional[HLWalletActivationJob]:
        """按用户和任务 ID 查询激活任务。"""
        return await self._get_job(job_id=job_id, user_id=user_id, include_events=include_events)

    async def get_job_for_worker(self, job_id: int, include_events: bool = True) -> Optional[HLWalletActivationJob]:
        """供后台执行器按任务 ID 读取激活任务。"""
        return await self._get_job(job_id=job_id, include_events=include_events)

    async def get_active_job_for_wallet(self, wallet_id: int) -> Optional[HLWalletActivationJob]:
        """查询钱包当前进行中的激活任务。"""
        result = await self.db.execute(
            select(HLWalletActivationJob)
            .options(
                selectinload(HLWalletActivationJob.wallet).selectinload(HLUserWallet.auth_status),
            )
            .where(
                HLWalletActivationJob.wallet_id == wallet_id,
                HLWalletActivationJob.status.in_(self.ACTIVE_JOB_STATUSES),
            )
            .order_by(HLWalletActivationJob.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_recoverable_job_ids(self, limit: int = 100) -> list[int]:
        """查询启动后需要恢复执行的激活任务 ID。"""
        result = await self.db.execute(
            select(HLWalletActivationJob.id)
            .where(HLWalletActivationJob.status.in_(self.ACTIVE_JOB_STATUSES))
            .order_by(HLWalletActivationJob.id.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def append_job_event(
        self,
        job_id: int,
        step: str,
        message: str,
        level: str = "info",
        payload: Optional[dict[str, Any]] = None,
    ) -> HLWalletActivationEvent:
        """为激活任务追加事件记录。"""
        event = HLWalletActivationEvent(
            job_id=job_id,
            step=step,
            level=level,
            message=message,
            payload=payload,
        )
        self.db.add(event)
        await self.db.flush()
        return event

    async def mark_job_running(self, job: HLWalletActivationJob) -> HLWalletActivationJob:
        """将任务标记为执行中"""
        wallet = job.wallet
        auth_status = wallet.auth_status if wallet else None
        if not wallet or not auth_status:
            raise ValueError("激活任务缺少资金钱包或授权状态")

        if job.status == "running":
            return job

        job_id = job.id
        job.status = "running"
        auth_status.activation_status = "running"

        await self.append_job_event(
            job_id=job.id,
            step=job.current_step or "unknown",
            message="激活任务开始执行",
            level="info",
            payload={
                "wallet_address": wallet.wallet_address,
                "current_step": job.current_step,
            },
        )
        await self.db.commit()
        return await self.get_job_for_worker(job_id) or job

    async def mark_step_completed(
        self,
        job: HLWalletActivationJob,
        step: str,
        tx_hash: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
        agent_bundle: Optional[AgentKeyBundle] = None,
    ) -> HLWalletActivationJob:
        """标记激活步骤已完成，并推进到下一步。"""
        wallet = job.wallet
        auth_status = wallet.auth_status if wallet else None
        if not wallet or not auth_status:
            raise ValueError("激活任务缺少资金钱包或授权状态")

        job_id = job.id

        if step == "deposit":
            auth_status.deposit_done = True
            job.deposit_tx_hash = tx_hash
        elif step == "referral":
            auth_status.referral_done = True
            job.referral_tx_hash = tx_hash
        elif step == "agent":
            auth_status.agent_done = True
            job.agent_tx_hash = tx_hash
            if agent_bundle:
                wallet.agent_address = agent_bundle.agent_address
                wallet.agent_private_key_encrypted = agent_bundle.private_key_encrypted
            wallet.agent_valid_until = self._extract_agent_valid_until(payload)
        elif step == "builder_fee":
            auth_status.builder_fee_done = True
            auth_status.all_authorized = True
            job.builder_fee_tx_hash = tx_hash
        else:
            raise ValueError("不支持的激活步骤")

        auth_status.error_step = None
        auth_status.error_message = None
        job.error_code = None
        job.error_message = None

        try:
            next_step = self._get_next_step(auth_status)
            job.current_step = next_step
            job.status = "running"
            auth_status.activation_status = "running"
        except ValueError:
            job.current_step = None
            job.status = "completed"
            job.finished_at = datetime.now(timezone.utc)
            auth_status.activation_status = "completed"

        await self.append_job_event(
            job_id=job.id,
            step=step,
            message=f"{step} 步骤已完成",
            level="info",
            payload=payload,
        )

        wallet_address = wallet.wallet_address

        await self.db.commit()

        # 写入 HLFundingTrade（幂等保护）
        action_type = self.STEP_ACTION_TYPE_MAP.get(step)
        if action_type and tx_hash:
            await self._write_funding_trade(
                job=job,
                wallet_address=wallet_address,
                action_type=action_type,
                tx_hash=tx_hash,
                payload=payload,
            )

        return await self.get_job_for_worker(job_id) or job

    async def complete_deposit_step(
        self,
        job: HLWalletActivationJob,
        tx_hash: Optional[str],
        agent_bundle: AgentKeyBundle,
        payload: Optional[dict[str, Any]] = None,
    ) -> HLWalletActivationJob:
        """完成入金后的落库动作，并推进到下一步。
        这里不只记录 deposit 结果，还会把 Agent Key 一并落到钱包记录中，
        因为 approveAgent 依赖前面先生成好的 agent_address。
        """
        wallet = job.wallet
        if not wallet:
            raise ValueError("激活任务缺少资金钱包或授权状态")

        wallet.agent_address = agent_bundle.agent_address
        wallet.agent_private_key_encrypted = agent_bundle.private_key_encrypted
        wallet.agent_valid_until = None

        merged_payload = {
            "agent_address": agent_bundle.agent_address,
            **(payload or {}),
        }
        return await self.mark_step_completed(
            job=job,
            step="deposit",
            tx_hash=tx_hash,
            payload=merged_payload,
        )

    async def mark_job_failed(
        self,
        job: HLWalletActivationJob,
        step: str,
        error_message: str,
        error_code: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
        disable_session_signer: bool = False,
    ) -> HLWalletActivationJob:
        """标记激活任务失败。"""
        wallet = job.wallet
        auth_status = wallet.auth_status if wallet else None
        if not wallet or not auth_status:
            raise ValueError("激活任务缺少资金钱包或授权状态")

        job_id = job.id
        now = datetime.now(timezone.utc)
        job.status = "failed"
        job.error_code = error_code
        job.error_message = error_message
        job.finished_at = now
        auth_status.activation_status = "failed"
        auth_status.error_step = step
        auth_status.error_message = error_message
        auth_status.all_authorized = False

        if disable_session_signer:
            auth_status.session_signer_authorized = False

        await self.append_job_event(
            job_id=job.id,
            step=step,
            message=error_message,
            level="error",
            payload=payload,
        )

        await self.db.commit()
        return await self.get_job_for_worker(job_id) or job

    def _resolve_start_step(
        self,
        auth_status: HLWalletAuthStatus,
        start_step: Optional[str] = None,
    ) -> str:
        """推导激活任务的起始步骤。"""
        if auth_status.all_authorized:
            normalized_step = (start_step or "").strip().lower()
            if normalized_step == "deposit":
                return "deposit"
            raise ValueError("资金钱包已完成激活")

        expected_step = self._get_next_step(auth_status)
        if not start_step:
            return expected_step

        normalized_step = start_step.strip().lower()
        if normalized_step not in self.STEP_ORDER:
            raise ValueError("start_step 不合法")
        if normalized_step != expected_step:
            raise ValueError(f"当前激活进度不允许从 {normalized_step} 开始，应从 {expected_step} 开始")
        return normalized_step

    def _get_next_step(self, auth_status: HLWalletAuthStatus) -> str:
        if not auth_status.deposit_done:
            return "deposit"
        if not auth_status.referral_done:
            return "referral"
        if not auth_status.agent_done:
            return "agent"
        if not auth_status.builder_fee_done:
            return "builder_fee"
        raise ValueError("资金钱包已完成激活")

    @staticmethod
    def _allows_deposit_only_retry(start_step: Optional[str]) -> bool:
        return (start_step or "").strip().lower() == "deposit"

    async def _mark_deposit_ready_from_existing_hyperliquid_account(
        self,
        wallet: HLUserWallet,
        auth_status: HLWalletAuthStatus,
    ) -> None:
        """已存在 Hyperliquid 账户时，允许补齐本地 deposit_done 状态后继续激活。"""
        if auth_status.deposit_done:
            return

        try:
            await self.api_client.get_clearinghouse_state(wallet.wallet_address)
        except Exception as exc:
            logger.info(
                "资金钱包远端账户未就绪，保持 deposit 步骤: wallet=%s error=%s",
                wallet.wallet_address,
                exc,
            )
            return

        auth_status.deposit_done = True
        auth_status.error_step = None
        auth_status.error_message = None
        logger.info(
            "检测到资金钱包已存在 Hyperliquid 账户，跳过 deposit 步骤: wallet=%s",
            wallet.wallet_address,
        )

    async def _get_job(
        self,
        job_id: int,
        user_id: Optional[int] = None,
        include_events: bool = True,
    ) -> Optional[HLWalletActivationJob]:
        """按条件加载激活任务及其关联对象。"""
        options = [
            selectinload(HLWalletActivationJob.wallet).selectinload(HLUserWallet.auth_status),
        ]
        if include_events:
            options.append(selectinload(HLWalletActivationJob.events))

        stmt = select(HLWalletActivationJob).options(*options).where(HLWalletActivationJob.id == job_id).limit(1)
        if user_id is not None:
            stmt = stmt.where(HLWalletActivationJob.user_id == user_id)

        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    def _extract_agent_valid_until(payload: Optional[dict[str, Any]]) -> Optional[datetime]:
        if not payload:
            return None

        raw_value = payload.get("agent_valid_until")
        if not raw_value:
            return None

        if isinstance(raw_value, datetime):
            return raw_value

        if isinstance(raw_value, str):
            return datetime.fromisoformat(raw_value.replace("Z", "+00:00"))

        raise ValueError("agent_valid_until 格式不合法")

    async def _write_funding_trade(
        self,
        job: HLWalletActivationJob,
        wallet_address: str,
        action_type: str,
        tx_hash: str,
        payload: Optional[dict[str, Any]],
    ):
        """写入资金钱包链上操作记录。"""
        existing = await self.db.scalar(
            select(HLFundingTrade.id).where(HLFundingTrade.tx_hash == tx_hash)
        )
        if existing:
            logger.warning(f"HLFundingTrade 已存在，跳过: tx_hash={tx_hash[:10]}...")
            return

        trade = HLFundingTrade(
            wallet_id=job.wallet_id,
            user_id=job.user_id,
            wallet_address=wallet_address,
            action_type=action_type,
            amount=payload.get("bridge_amount_usdc") if action_type == "bridge_usdc" and payload else None,
            tx_hash=tx_hash,
            nonce=str(payload.get("nonce")) if payload and payload.get("nonce") else None,
            status="confirmed",
            raw_payload=payload,
        )
        self.db.add(trade)
        await self.db.commit()
