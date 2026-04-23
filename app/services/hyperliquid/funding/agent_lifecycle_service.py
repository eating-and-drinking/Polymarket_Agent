from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from app.models.hyperliquid_models import HLUserWallet


@dataclass
class AgentLifecycleStatus:
    wallet_address: str
    agent_address: Optional[str]
    agent_valid_until: Optional[datetime]
    status: str
    days_remaining: Optional[int]
    seconds_remaining: Optional[int]
    needs_rotation: bool
    can_trade: bool


class AgentLifecycleService:
    """Agent 生命周期状态服务。"""

    ROTATE_BEFORE_DAYS = 7

    @classmethod
    def get_status(cls, wallet: HLUserWallet) -> AgentLifecycleStatus:
        now = datetime.now(timezone.utc)
        agent_address = (wallet.agent_address or "").strip() or None
        agent_valid_until = wallet.agent_valid_until

        if agent_valid_until and agent_valid_until.tzinfo is None:
            agent_valid_until = agent_valid_until.replace(tzinfo=timezone.utc)

        if not agent_address or not agent_valid_until:
            return AgentLifecycleStatus(
                wallet_address=wallet.wallet_address,
                agent_address=agent_address,
                agent_valid_until=agent_valid_until,
                status="missing",
                days_remaining=None,
                seconds_remaining=None,
                needs_rotation=True,
                can_trade=False,
            )

        delta_seconds = int((agent_valid_until - now).total_seconds())
        days_remaining = max(delta_seconds, 0) // 86400

        if delta_seconds <= 0:
            return AgentLifecycleStatus(
                wallet_address=wallet.wallet_address,
                agent_address=agent_address,
                agent_valid_until=agent_valid_until,
                status="expired",
                days_remaining=0,
                seconds_remaining=0,
                needs_rotation=True,
                can_trade=False,
            )

        if days_remaining < cls.ROTATE_BEFORE_DAYS:
            return AgentLifecycleStatus(
                wallet_address=wallet.wallet_address,
                agent_address=agent_address,
                agent_valid_until=agent_valid_until,
                status="expiring_soon",
                days_remaining=days_remaining,
                seconds_remaining=delta_seconds,
                needs_rotation=True,
                can_trade=True,
            )

        return AgentLifecycleStatus(
            wallet_address=wallet.wallet_address,
            agent_address=agent_address,
            agent_valid_until=agent_valid_until,
            status="active",
            days_remaining=days_remaining,
            seconds_remaining=delta_seconds,
            needs_rotation=False,
            can_trade=True,
        )
