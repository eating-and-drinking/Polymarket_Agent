from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hyperliquid_models import HLWalletActivationJob
from app.services.hyperliquid.funding.activation_executor import WalletActivationExecutor
from app.services.hyperliquid.funding.activation_service import WalletActivationService
from app.services.hyperliquid.funding.activation_steps import WalletActivationStepService
from app.services.hyperliquid.funding.agent_key_service import AgentKeyService
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService


class WalletActivationWorkflowService:
    """资金钱包激活工作流服务。

    这一层负责把任务状态管理、步骤处理器和执行器串起来，
    对外只暴露统一的 ``run_job`` 入口。
    当前不建议把它并入 job runner，
    因为两者职责不同：workflow 负责“怎么执行”，runner 负责“何时执行”。
    """

    def __init__(
        self,
        db: AsyncSession,
        action_service: Optional[HyperliquidFundingActionService] = None,
        agent_key_service: Optional[AgentKeyService] = None,
    ):
        self.activation_service = WalletActivationService(db)
        self.step_service = WalletActivationStepService(action_service=action_service)
        self.executor = WalletActivationExecutor(
            activation_service=self.activation_service,
            agent_key_service=agent_key_service,
        )

    async def run_job(self, job: HLWalletActivationJob) -> HLWalletActivationJob:
        """按当前 ``current_step`` 继续执行单个激活任务。"""
        return await self.executor.run_job(
            job=job,
            step_handlers=self.step_service.build_step_handlers(),
        )
