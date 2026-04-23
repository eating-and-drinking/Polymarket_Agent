from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.hyperliquid_models import HLFundingTrade, HLUserWallet, HLWalletAuthStatus, HLWalletTransferLog
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class FundingWalletService:
    """资金钱包基础服务。"""

    MAX_WALLETS_PER_USER = 10
    SPONSORED_TRANSFER_DAILY_LIMIT = 5
    SPONSORED_TRANSFER_TIMEZONE = ZoneInfo("UTC")
    SPONSORED_TRANSFER_LOCK_NAMESPACE = 710_000

    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _normalize_chain_type(chain_type: Optional[str]) -> str:
        normalized_chain_type = (chain_type or "").strip().lower()
        if normalized_chain_type in {"", "arbitrum"}:
            return "ethereum"
        return normalized_chain_type

    async def register_wallet(
        self,
        user_id: int,
        wallet_address: str,
        chain_type: str,
        privy_wallet_id: Optional[str] = None,
    ) -> HLUserWallet:
        """登记资金钱包并初始化授权状态。"""
        normalized_address = wallet_address.lower()
        normalized_chain_type = self._normalize_chain_type(chain_type)

        existing_wallet = await self._get_wallet_by_address(normalized_address)
        if existing_wallet:
            existing_wallet_id = existing_wallet.id
            if existing_wallet.user_id != user_id:
                logger.warning("资金钱包已被其他用户绑定: user_id=%s wallet=%s", user_id, normalized_address)
                raise ValueError("该钱包地址已被其他用户绑定")

            existing_wallet.chain_type = normalized_chain_type
            if privy_wallet_id:
                existing_wallet.privy_wallet_id = privy_wallet_id

            await self._ensure_auth_status(existing_wallet)
            await self._commit_or_raise_wallet_error()
            return await self._load_wallet_with_auth_status(existing_wallet_id)

        wallet_count = await self._count_user_wallets(user_id)
        if wallet_count >= self.MAX_WALLETS_PER_USER:
            raise ValueError("钱包数量已达上限")

        wallet = HLUserWallet(
            user_id=user_id,
            wallet_address=normalized_address,
            privy_wallet_id=privy_wallet_id,
            chain_type=normalized_chain_type,
            is_active=True,
        )
        self.db.add(wallet)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            await self.db.rollback()
            existing_wallet = await self._get_wallet_by_address(normalized_address)
            if existing_wallet and existing_wallet.user_id == user_id:
                await self._ensure_auth_status(existing_wallet)
                await self._commit_or_raise_wallet_error()
                return await self._load_wallet_with_auth_status(existing_wallet.id)
            error_text = str(exc.orig or exc)
            if "uix_hl_user_wallets_wallet_address" in error_text or "uix_hl_user_wallets_user_wallet" in error_text:
                raise ValueError("该钱包地址已被登记") from exc
            if "uix_hl_user_wallets_privy_wallet_id" in error_text:
                raise ValueError("该 Privy 钱包已绑定到其他资金钱包") from exc
            raise
        wallet_id = wallet.id

        await self._ensure_auth_status(wallet)

        await self._commit_or_raise_wallet_error()
        return await self._load_wallet_with_auth_status(wallet_id)

    async def list_wallets(self, user_id: int) -> list[HLUserWallet]:
        """查询用户资金钱包列表。"""
        result = await self.db.execute(
            select(HLUserWallet)
            .options(selectinload(HLUserWallet.auth_status))
            .where(HLUserWallet.user_id == user_id)
            .order_by(HLUserWallet.id.asc())
        )
        wallets = list(result.scalars().all())
        normalized = False
        for wallet in wallets:
          next_chain_type = self._normalize_chain_type(wallet.chain_type)
          if wallet.chain_type != next_chain_type:
              wallet.chain_type = next_chain_type
              normalized = True
        if normalized:
            await self.db.commit()
        return wallets

    async def get_wallet_by_address(self, user_id: int, wallet_address: str) -> Optional[HLUserWallet]:
        """按地址查询用户资金钱包。"""
        result = await self.db.execute(
            select(HLUserWallet)
            .options(selectinload(HLUserWallet.auth_status))
            .where(HLUserWallet.user_id == user_id, HLUserWallet.wallet_address == wallet_address.lower())
        )
        wallet = result.scalar_one_or_none()
        if wallet:
            next_chain_type = self._normalize_chain_type(wallet.chain_type)
            if wallet.chain_type != next_chain_type:
                wallet.chain_type = next_chain_type
                await self.db.commit()
        return wallet

    async def set_active_wallet(self, user_id: int, wallet_address: str) -> HLUserWallet:
        """切换当前活跃钱包，确保同一用户只有一个 is_active=True 的钱包。"""
        wallet = await self.get_wallet_by_address(user_id, wallet_address)
        if not wallet:
            raise ValueError("未找到资金钱包")

        auth_status = wallet.auth_status
        if not auth_status or not auth_status.all_authorized:
            raise ValueError("该钱包尚未完成激活，无法设为活跃钱包")

        # 将当前用户的所有其他钱包设为非活跃
        all_wallets_result = await self.db.execute(
            select(HLUserWallet).where(HLUserWallet.user_id == user_id)
        )
        for w in all_wallets_result.scalars().all():
            w.is_active = (w.id == wallet.id)

        await self.db.commit()
        return await self._load_wallet_with_auth_status(wallet.id)

    async def get_wallet_limit_status(self, user_id: int) -> dict:
        """查询用户资金钱包数量限制状态。"""
        wallet_count = await self._count_user_wallets(user_id)
        return {
            "wallet_count": wallet_count,
            "wallet_limit": self.MAX_WALLETS_PER_USER,
            "can_create_more": wallet_count < self.MAX_WALLETS_PER_USER,
        }

    async def update_wallet_balance(
        self,
        user_id: int,
        wallet_address: str,
        eth_balance: Decimal,
        usdc_balance: Decimal,
    ) -> HLUserWallet:
        """更新钱包余额（ETH 和 USDC）。"""
        wallet = await self.get_wallet_by_address(user_id, wallet_address)
        if not wallet:
            raise ValueError("未找到资金钱包")

        wallet_id = wallet.id
        wallet.eth_balance = eth_balance
        wallet.usdc_balance = usdc_balance
        await self.db.commit()
        return await self._load_wallet_with_auth_status(wallet_id)

    async def get_trade_history_page(
        self,
        wallet_id: int,
        page: int,
        page_size: int,
    ) -> tuple[int, int, list[HLFundingTrade]]:
        """分页查询本地资金钱包链上操作记录。"""
        count_result = await self.db.execute(
            select(func.count(HLFundingTrade.id)).where(HLFundingTrade.wallet_id == wallet_id)
        )
        total = count_result.scalar() or 0

        total_pages = (total + page_size - 1) // page_size if total > 0 else 1
        offset = (page - 1) * page_size

        result = await self.db.execute(
            select(HLFundingTrade)
            .where(HLFundingTrade.wallet_id == wallet_id)
            .order_by(HLFundingTrade.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
        trades = result.scalars().all()
        return total, total_pages, list(trades)

    async def get_daily_sponsored_transfer_status(
        self,
        user_id: int,
        now: Optional[datetime] = None,
    ) -> dict:
        """查询用户在业务日内已使用的 sponsor 转账次数，仅统计外部转账日志。"""
        window_start, window_end = self._get_business_day_window(now=now)
        result = await self.db.execute(
            select(func.count(HLWalletTransferLog.id)).where(
                HLWalletTransferLog.user_id == user_id,
                HLWalletTransferLog.sponsored.is_(True),
                HLWalletTransferLog.created_at >= window_start,
                HLWalletTransferLog.created_at < window_end,
            )
        )
        sponsored_count = int(result.scalar() or 0)
        remaining = max(0, self.SPONSORED_TRANSFER_DAILY_LIMIT - sponsored_count)
        return {
            "sponsored_count": sponsored_count,
            "sponsored_limit": self.SPONSORED_TRANSFER_DAILY_LIMIT,
            "remaining": remaining,
            "can_sponsor": remaining > 0,
        }

    async def record_external_transfer(
        self,
        wallet: HLUserWallet,
        destination_address: str,
        asset: str,
        amount: Decimal,
        sponsored: bool,
        tx_hash: Optional[str] = None,
        privy_transaction_id: Optional[str] = None,
        user_operation_hash: Optional[str] = None,
        status: str = "submitted",
    ) -> HLWalletTransferLog:
        """记录资金钱包外部转账日志。"""
        transfer_log = HLWalletTransferLog(
            wallet_id=wallet.id,
            user_id=wallet.user_id,
            wallet_address=wallet.wallet_address,
            destination_address=destination_address.lower(),
            asset=asset.upper(),
            amount=amount,
            sponsored=sponsored,
            status=status,
            tx_hash=tx_hash,
            privy_transaction_id=privy_transaction_id,
            user_operation_hash=user_operation_hash,
        )
        self.db.add(transfer_log)
        await self.db.commit()
        await self.db.refresh(transfer_log)
        return transfer_log

    async def create_external_transfer_reservation(
        self,
        wallet: HLUserWallet,
        destination_address: str,
        asset: str,
        amount: Decimal,
        sponsored: bool,
    ) -> HLWalletTransferLog:
        """创建外部转账预占记录，用于提前占用 sponsor 配额。"""
        transfer_log = HLWalletTransferLog(
            wallet_id=wallet.id,
            user_id=wallet.user_id,
            wallet_address=wallet.wallet_address,
            destination_address=destination_address.lower(),
            asset=asset.upper(),
            amount=amount,
            sponsored=sponsored,
            status="processing",
        )
        self.db.add(transfer_log)
        await self.db.commit()
        await self.db.refresh(transfer_log)
        return transfer_log

    async def finalize_external_transfer(
        self,
        transfer_log: HLWalletTransferLog,
        tx_hash: Optional[str] = None,
        privy_transaction_id: Optional[str] = None,
        user_operation_hash: Optional[str] = None,
        status: str = "submitted",
    ) -> HLWalletTransferLog:
        """把预占中的外部转账记录更新为最终状态。"""
        transfer_log.tx_hash = tx_hash
        transfer_log.privy_transaction_id = privy_transaction_id
        transfer_log.user_operation_hash = user_operation_hash
        transfer_log.status = status
        await self.db.commit()
        await self.db.refresh(transfer_log)
        return transfer_log

    async def release_external_transfer_reservation(self, transfer_log: HLWalletTransferLog) -> None:
        """释放失败的 sponsor 预占记录，归还 sponsor 配额。"""
        await self.db.delete(transfer_log)
        await self.db.commit()

    @classmethod
    def build_sponsored_transfer_lock_key(cls, user_id: int) -> int:
        """为单个用户的 sponsor 转账配额生成事务锁 key。"""
        return cls.SPONSORED_TRANSFER_LOCK_NAMESPACE * 1_000_000 + int(user_id)

    async def update_session_signer_authorization(
        self,
        user_id: int,
        wallet_address: str,
        authorized: bool,
    ) -> HLWalletAuthStatus:
        """更新 Session Signer 授权状态。"""
        wallet = await self.get_wallet_by_address(user_id, wallet_address)
        if not wallet:
            raise ValueError("未找到资金钱包")

        auth_status = wallet.auth_status or await self._ensure_auth_status(wallet)
        auth_status.wallet_address = wallet.wallet_address
        auth_status.session_signer_authorized = authorized

        # Session Signer 失效后，跟单激活总开关也必须同步关闭。
        if not authorized:
            auth_status.all_authorized = False
            if auth_status.activation_status == "completed":
                auth_status.activation_status = "idle"

        await self.db.commit()
        await self.db.refresh(auth_status)
        return auth_status

    async def invalidate_builder_fee_authorization(
        self,
        user_id: int,
        wallet_address: str,
        error_message: str = "Builder Fee 授权已失效，请重新授权",
    ) -> HLWalletAuthStatus:
        """将 builder fee 授权状态打回未完成。"""
        wallet = await self.get_wallet_by_address(user_id, wallet_address)
        if not wallet:
            raise ValueError("未找到资金钱包")

        auth_status = wallet.auth_status or await self._ensure_auth_status(wallet)
        auth_status.wallet_address = wallet.wallet_address
        auth_status.builder_fee_done = False
        auth_status.all_authorized = False
        auth_status.activation_status = "idle"
        auth_status.error_step = "builder_fee"
        auth_status.error_message = error_message

        await self.db.commit()
        await self.db.refresh(auth_status)
        return auth_status

    async def _get_wallet_by_address(self, wallet_address: str) -> Optional[HLUserWallet]:
        result = await self.db.execute(
            select(HLUserWallet).where(HLUserWallet.wallet_address == wallet_address).limit(1)
        )
        return result.scalar_one_or_none()

    async def _count_user_wallets(self, user_id: int) -> int:
        result = await self.db.execute(select(func.count(HLUserWallet.id)).where(HLUserWallet.user_id == user_id))
        return int(result.scalar() or 0)

    async def _commit_or_raise_wallet_error(self) -> None:
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            error_text = str(exc.orig or exc)
            if "uix_hl_user_wallets_privy_wallet_id" in error_text:
                raise ValueError("该 Privy 钱包已绑定到其他资金钱包") from exc
            if "uix_hl_user_wallets_wallet_address" in error_text or "uix_hl_user_wallets_user_wallet" in error_text:
                raise ValueError("该钱包地址已被登记") from exc
            raise

    async def _ensure_auth_status(self, wallet: HLUserWallet) -> HLWalletAuthStatus:
        """确保钱包存在授权状态记录。"""
        result = await self.db.execute(
            select(HLWalletAuthStatus).where(HLWalletAuthStatus.wallet_id == wallet.id).limit(1)
        )
        auth_status = result.scalar_one_or_none()
        if auth_status:
            auth_status.wallet_address = wallet.wallet_address
            return auth_status

        auth_status = HLWalletAuthStatus(
            wallet_id=wallet.id,
            wallet_address=wallet.wallet_address,
            activation_status="idle",
        )
        self.db.add(auth_status)
        await self.db.flush()
        return auth_status

    async def _load_wallet_with_auth_status(self, wallet_id: int) -> HLUserWallet:
        """重新加载钱包及授权状态，避免异步懒加载触发 MissingGreenlet。"""
        result = await self.db.execute(
            select(HLUserWallet)
            .options(selectinload(HLUserWallet.auth_status))
            .where(HLUserWallet.id == wallet_id)
            .execution_options(populate_existing=True)
        )
        wallet = result.scalar_one_or_none()
        if not wallet:
            raise ValueError("未找到资金钱包")
        return wallet

    @classmethod
    def _get_business_day_window(cls, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
        current = now.astimezone(cls.SPONSORED_TRANSFER_TIMEZONE) if now else datetime.now(cls.SPONSORED_TRANSFER_TIMEZONE)
        start_local = current.replace(hour=0, minute=0, second=0, microsecond=0)
        end_local = start_local + timedelta(days=1)
        return start_local.astimezone(ZoneInfo("UTC")), end_local.astimezone(ZoneInfo("UTC"))
