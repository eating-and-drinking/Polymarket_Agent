from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from app.models.hyperliquid_models import HLWalletActivationJob
from app.services.hyperliquid.funding.activation_service import WalletActivationService
from app.services.hyperliquid.funding.agent_key_service import AgentKeyBundle, AgentKeyService
from app.services.hyperliquid.funding.agent_lifecycle_service import AgentLifecycleService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


@dataclass
class ActivationStepResult:
    """单个激活步骤的执行结果。"""

    tx_hash: Optional[str] = None
    payload: Optional[dict[str, Any]] = None
    agent_bundle: Optional[AgentKeyBundle] = None


StepHandler = Callable[[HLWalletActivationJob], Awaitable[ActivationStepResult | None]]


class WalletActivationExecutor:
    """资金钱包激活执行器。

    这个执行器只负责两件事：
    1. 按当前任务进度顺序调用对应的步骤处理器。
    2. 根据步骤执行结果统一回写任务状态、授权状态和事件日志。

    真实链上动作本身不放在这里，避免把流程编排和链上调用混在一起。
    """

    def __init__(
        self,
        activation_service: WalletActivationService,
        agent_key_service: Optional[AgentKeyService] = None,
    ):
        self.activation_service = activation_service
        self.agent_key_service = agent_key_service or AgentKeyService()

    async def run_job(
        self,
        job: HLWalletActivationJob,
        step_handlers: dict[str, StepHandler],
    ) -> HLWalletActivationJob:
        """按当前步骤依次推进激活任务，直到完成或失败。"""
        current_job = await self.activation_service.mark_job_running(job)

        while current_job.current_step:
            step = current_job.current_step
            handler = step_handlers.get(step)
            if not handler:
                raise ValueError(f"未找到步骤处理器: {step}")

            try:
                agent_bundle = None
                if step == "agent" and self._should_rotate_agent(current_job):
                    agent_bundle = self.agent_key_service.generate_bundle()
                    current_job.wallet.agent_address = agent_bundle.agent_address
                    current_job.wallet.agent_private_key_encrypted = agent_bundle.private_key_encrypted

                result = await handler(current_job)
                result = result or ActivationStepResult()
                if agent_bundle and not result.agent_bundle:
                    result.agent_bundle = agent_bundle

                # deposit 完成后除了记录入金结果，还要生成并落库 Agent Key。
                if step == "deposit":
                    agent_bundle = result.agent_bundle or self.agent_key_service.generate_bundle()
                    current_job = await self.activation_service.complete_deposit_step(
                        job=current_job,
                        tx_hash=result.tx_hash,
                        agent_bundle=agent_bundle,
                        payload=result.payload,
                    )
                else:
                    current_job = await self.activation_service.mark_step_completed(
                        job=current_job,
                        step=step,
                        tx_hash=result.tx_hash,
                        payload=result.payload,
                        agent_bundle=result.agent_bundle,
                    )
            except Exception as exc:
                logger.exception("资金钱包激活步骤执行失败: job_id=%s step=%s", current_job.id, step)
                current_job = await self.activation_service.mark_job_failed(
                    job=current_job,
                    step=step,
                    error_message=str(exc),
                    payload={
                        "step": step,
                        "error_type": type(exc).__name__,
                        "error_message": str(exc),
                    },
                )
                return current_job

        return current_job

    @staticmethod
    def _should_rotate_agent(job: HLWalletActivationJob) -> bool:
        wallet = job.wallet
        if not wallet:
            return False
        lifecycle_status = AgentLifecycleService.get_status(wallet)
        return lifecycle_status.needs_rotation
