from typing import Optional, Union

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.hyperliquid_models import HLCopyConfig, HLUserWallet
from app.services.hyperliquid.funding.agent_lifecycle_service import AgentLifecycleService


class CopyTradeAccessService:
    """跟单资金钱包门禁服务。"""

    def __init__(self, db: Union[Session, AsyncSession]):
        self.db = db

    async def _query_wallet(self, *filters) -> Optional[HLUserWallet]:
        """统一查询钱包，兼容 sync/async Session。"""
        if isinstance(self.db, AsyncSession):
            result = await self.db.execute(
                select(HLUserWallet)
                .options(selectinload(HLUserWallet.auth_status))
                .where(*filters)
            )
            return result.scalar_one_or_none()
        else:
            return (
                self.db.query(HLUserWallet)
                .options(joinedload(HLUserWallet.auth_status))
                .filter(*filters)
                .first()
            )

    async def assert_wallet_ready_for_binding(self, user_id: int, wallet_id: int) -> HLUserWallet:
        """创建 Hyperliquid Agent 跟单配置前，校验用户显式选择的钱包。"""
        wallet = await self._query_wallet(
            HLUserWallet.id == wallet_id,
            HLUserWallet.user_id == user_id,
            HLUserWallet.is_active.is_(True),
        )
        if not wallet:
            raise ValueError("指定的资金钱包不存在或已停用")

        await self._assert_wallet_ready(wallet)
        return wallet

    async def assert_config_runtime_ready(self, config: HLCopyConfig) -> Optional[HLUserWallet]:
        """运行时校验跟单配置绑定的钱包仍然可用"""
        if not getattr(config, "activation_required_snapshot", False):
            return None

        funding_wallet_id = getattr(config, "funding_wallet_id", None)
        if not funding_wallet_id:
            raise ValueError("跟单配置缺少资金钱包绑定，请重新创建")

        wallet = await self._query_wallet(
            HLUserWallet.id == funding_wallet_id,
            HLUserWallet.user_id == config.user_id,
            HLUserWallet.is_active.is_(True),
        )
        if not wallet:
            raise ValueError("跟单绑定的资金钱包不存在或已停用，请重新激活")

        expected_agent_address = getattr(config, "agent_address_snapshot", None)
        if expected_agent_address and wallet.agent_address != expected_agent_address:
            raise ValueError("资金钱包 Agent 地址已变化，请重新创建跟单配置")

        await self._assert_wallet_ready(wallet)
        return wallet

    async def _assert_wallet_ready(self, wallet: HLUserWallet) -> None:
        auth_status = wallet.auth_status
        if not auth_status:
            raise ValueError("资金钱包缺少授权状态记录")
        if not auth_status.all_authorized:
            raise ValueError("资金钱包尚未完成激活")
        if not wallet.agent_address:
            raise ValueError("资金钱包缺少 Agent 地址，请重新激活")
        lifecycle_status = AgentLifecycleService.get_status(wallet)
        if not lifecycle_status.can_trade:
            raise ValueError("资金钱包 Agent 已过期，请重新激活")
