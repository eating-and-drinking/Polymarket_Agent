import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import HLUserWallet, HLWalletAuthStatus
from app.services.hyperliquid.funding.action_service import HyperliquidFundingActionService
from app.services.hyperliquid.funding.activation_steps import WalletActivationStepService
from app.services.hyperliquid.funding.agent_key_service import AgentKeyService
from app.services.hyperliquid.funding.agent_lifecycle_service import AgentLifecycleService


class AgentRotationScriptService:
    """检测并轮换临近过期/已过期 Agent 的脚本服务。"""

    def __init__(self) -> None:
        self.agent_key_service = AgentKeyService()
        self.action_service: HyperliquidFundingActionService | None = None

    async def run(
        self,
        wallet_address: str | None = None,
        dry_run: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        processed = 0
        rotated = 0
        would_rotate = 0
        skipped = 0
        failed = 0

        async with AsyncSessionLocal() as db:
            wallets = await self._load_wallets(db=db, wallet_address=wallet_address)

            for wallet in wallets:
                processed += 1
                lifecycle_status = AgentLifecycleService.get_status(wallet)
                row = {
                    "wallet_address": wallet.wallet_address,
                    "agent_address": wallet.agent_address,
                    "agent_valid_until": wallet.agent_valid_until.isoformat() if wallet.agent_valid_until else None,
                    "status": lifecycle_status.status,
                    "needs_rotation": lifecycle_status.needs_rotation,
                }

                should_rotate = force or lifecycle_status.needs_rotation
                if not should_rotate:
                    row["result"] = "skipped"
                    row["reason"] = "agent_still_valid"
                    results.append(row)
                    skipped += 1
                    continue

                if dry_run:
                    row["result"] = "would_rotate"
                    results.append(row)
                    would_rotate += 1
                    continue

                try:
                    await self._rotate_wallet_agent(db=db, wallet=wallet)
                    await db.commit()
                    await db.refresh(wallet)
                    row["result"] = "rotated"
                    row["new_agent_address"] = wallet.agent_address
                    row["new_agent_valid_until"] = wallet.agent_valid_until.isoformat() if wallet.agent_valid_until else None
                    rotated += 1
                except Exception as exc:
                    await db.rollback()
                    row["result"] = "failed"
                    row["error"] = str(exc)
                    failed += 1

                results.append(row)

        return {
            "processed": processed,
            "rotated": rotated,
            "would_rotate": would_rotate,
            "failed": failed,
            **({"skipped": skipped} if skipped else {}),
            **({"items": results} if results else {}),
        }

    async def _load_wallets(self, db, wallet_address: str | None) -> list[HLUserWallet]:
        stmt = (
            select(HLUserWallet)
            .options(selectinload(HLUserWallet.auth_status))
            .join(HLWalletAuthStatus, HLWalletAuthStatus.wallet_id == HLUserWallet.id)
            .where(
                HLUserWallet.is_active.is_(True),
                HLWalletAuthStatus.session_signer_authorized.is_(True),
                HLWalletAuthStatus.agent_done.is_(True),
            )
            .order_by(HLUserWallet.id.asc())
        )
        if wallet_address:
            stmt = stmt.where(HLUserWallet.wallet_address == wallet_address.lower())
        else:
            rotate_before = datetime.now(timezone.utc) + timedelta(days=AgentLifecycleService.ROTATE_BEFORE_DAYS)
            stmt = stmt.where(
                or_(
                    HLUserWallet.agent_valid_until.is_(None),
                    HLUserWallet.agent_valid_until <= rotate_before,
                )
            )

        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def _rotate_wallet_agent(self, db, wallet: HLUserWallet) -> None:
        if not (wallet.privy_wallet_id or "").strip():
            raise ValueError("资金钱包缺少 Privy wallet_id")
        if self.action_service is None:
            self.action_service = HyperliquidFundingActionService()

        agent_bundle = self.agent_key_service.generate_bundle()
        agent_valid_until = WalletActivationStepService._build_agent_valid_until()
        agent_name = WalletActivationStepService._build_agent_name(agent_valid_until)

        await self.action_service.approve_agent(
            wallet=wallet,
            agent_address=agent_bundle.agent_address,
            agent_name=agent_name,
        )

        wallet.agent_address = agent_bundle.agent_address
        wallet.agent_private_key_encrypted = agent_bundle.private_key_encrypted
        wallet.agent_valid_until = agent_valid_until

        if wallet.auth_status:
            wallet.auth_status.agent_done = True
            if wallet.auth_status.error_step == "agent":
                wallet.auth_status.error_step = None
                wallet.auth_status.error_message = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="检测并轮换即将过期的 Hyperliquid Agent 钱包")
    parser.add_argument("--wallet-address", default="", help="可选，仅处理指定资金钱包地址")
    parser.add_argument("--dry-run", action="store_true", help="仅检测，不真正执行轮换")
    parser.add_argument("--force", action="store_true", help="忽略有效期状态，强制轮换")
    return parser.parse_args()


async def async_main() -> None:
    args = parse_args()
    service = AgentRotationScriptService()
    result = await service.run(
        wallet_address=args.wallet_address.strip() or None,
        dry_run=bool(args.dry_run),
        force=bool(args.force),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(async_main())
