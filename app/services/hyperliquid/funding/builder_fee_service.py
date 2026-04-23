from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional

from app.core.config import settings
from app.services.hyperliquid.api.hyperliquid_api_client import HyperliquidAPIClient, get_hyperliquid_client
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService


@dataclass
class BuilderFeeApprovalStatus:
    """Builder Fee 当前审批状态。"""

    builder_address: str
    configured_fee_rate: Decimal
    approved_fee_rate: Optional[Decimal]
    approved_builders: list[str]
    builder_approved: bool
    fee_rate_sufficient: bool

    @property
    def is_active(self) -> bool:
        return self.builder_approved and self.fee_rate_sufficient


class BuilderFeeService:
    """查询并校验 Builder Fee 的远端状态。

    这个服务只负责真实远端查询，不做本地缓存。
    高频下单链路只读本地库，远端 Builder Fee 对账交给后台 Worker。
    """

    def __init__(self, api_client: Optional[HyperliquidAPIClient] = None):
        self.api_client = api_client or get_hyperliquid_client(use_testnet=settings.USE_TESTNET)

    async def get_builder_fee_status(self, user_address: str) -> BuilderFeeApprovalStatus:
        """读取用户对当前 Builder 的远端审批状态。"""
        builder_address = settings.HYPERLIQUID_BUILDER_ADDRESS.strip().lower()
        configured_fee_rate = Decimal(str(settings.HYPERLIQUID_BUILDER_FEE_RATE))
        configured_fee_rate_tenths_bps = Decimal(
            HyperliquidFundingActionService.percent_to_tenths_of_bps_str(configured_fee_rate)
        )
        if not builder_address:
            raise ValueError("未配置 HYPERLIQUID_BUILDER_ADDRESS")

        approved_builders_raw = await self.api_client.get_approved_builders(user_address)
        approved_builders = self._normalize_builder_addresses(approved_builders_raw)
        builder_approved = builder_address in approved_builders

        approved_fee_rate = None
        approved_fee_rate_tenths_bps = None
        if builder_approved:
            approved_fee_rate = self._parse_fee_rate_percent(
                await self.api_client.get_max_builder_fee(user=user_address, builder=builder_address)
            )
            approved_fee_rate_tenths_bps = (
                Decimal(HyperliquidFundingActionService.percent_to_tenths_of_bps_str(approved_fee_rate))
                if approved_fee_rate is not None
                else None
            )

        fee_rate_sufficient = (
            approved_fee_rate_tenths_bps is not None
            and approved_fee_rate_tenths_bps >= configured_fee_rate_tenths_bps
        )

        return BuilderFeeApprovalStatus(
            builder_address=builder_address,
            configured_fee_rate=configured_fee_rate,
            approved_fee_rate=approved_fee_rate,
            approved_builders=approved_builders,
            builder_approved=builder_approved,
            fee_rate_sufficient=fee_rate_sufficient,
        )

    @staticmethod
    def _parse_fee_rate_percent(value: Optional[str]) -> Optional[Decimal]:
        if value in {None, "", "null"}:
            return None
        try:
            tenths_bps = Decimal(str(value))
            return tenths_bps / Decimal("1000")
        except (InvalidOperation, TypeError, ValueError):
            return None

    @staticmethod
    def _normalize_builder_addresses(items) -> list[str]:
        builders: list[str] = []
        for item in items or []:
            if isinstance(item, str):
                address = item.strip().lower()
            elif isinstance(item, dict):
                address = str(item.get("builder") or item.get("builderAddress") or item.get("address") or "").strip().lower()
            else:
                address = ""

            if address:
                builders.append(address)
        return builders
