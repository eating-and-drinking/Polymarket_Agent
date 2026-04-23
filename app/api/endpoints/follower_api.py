"""
Follower 服务 API

专门为 Follower 监控系统提供接口，使用 API Key 认证
"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import distinct, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_db
from app.models.hyperliquid_models import BinanceKolAccount, HLCopyConfig, HLWallet, HLUserWallet
from app.utils.encryption import encryption_service
from app.utils.logger import setup_logger

logger = setup_logger(__name__)
router = APIRouter()


async def verify_follower_api_key(
    x_follower_key: str = Header(..., alias="X-Follower-Key", description="Follower API Key"),
):
    """验证 Follower API Key"""
    if x_follower_key != settings.FOLLOWER_API_KEY:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的 Follower API Key")
    return True


class FollowerKolAccountResponse(BaseModel):
    """Follower 使用的 KOL 账户响应（包含完整密钥）"""

    id: int
    platform: str
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    kol_address: Optional[str] = None
    is_active: bool
    is_testnet: bool = False  # 是否测试网

    class Config:
        from_attributes = True


class WalletItem(BaseModel):
    """钱包项"""
    wallet_address: str
    created_at: datetime

    class Config:
        from_attributes = True


class WalletListResponse(BaseModel):
    """钱包列表响应"""
    wallets: List[WalletItem]


@router.get("/kol/accounts", response_model=List[FollowerKolAccountResponse])
async def get_kol_accounts_for_follower(
    platform: Optional[str] = None,
    is_active: Optional[bool] = None,
    _: bool = Depends(verify_follower_api_key),
    db: AsyncSession = Depends(get_async_db),
) -> List[FollowerKolAccountResponse]:
    """获取所有 KOL 账户（供 Follower 服务使用）

    只返回有有效跟单配置的 KOL：
    - Hyperliquid: HLWallet 有 HLCopyConfig 且状态 != PAUSED
    - Binance: BinanceKolAccount 有 HLCopyConfig 且状态 != PAUSED
    """
    from app.models.hyperliquid_models import CopyStatus

    result = []

    # 1. Hyperliquid KOL - 只返回有活跃跟单配置的钱包
    if platform is None or platform == "hyperliquid":
        # 查询有活跃跟单配置的 wallet_id
        active_config_query = select(distinct(HLCopyConfig.wallet_id)).where(
            HLCopyConfig.source_platform == "hyperliquid", HLCopyConfig.status == CopyStatus.ACTIVE.value
        )
        if is_active is not None:
            active_config_query = active_config_query.join(HLWallet, HLCopyConfig.wallet_id == HLWallet.id).where(
                HLWallet.is_active == is_active
            )

        config_result = await db.execute(active_config_query)
        active_wallet_ids = config_result.scalars().all()

        if active_wallet_ids:
            wallet_query = select(HLWallet).where(HLWallet.id.in_(active_wallet_ids))
            wallet_result = await db.execute(wallet_query)
            wallets = wallet_result.scalars().all()

            for wallet in wallets:
                result.append(
                    FollowerKolAccountResponse(
                        id=wallet.id,  # type: ignore
                        platform="hyperliquid",
                        api_key=None,
                        api_secret=None,
                        kol_address=wallet.address,  # type: ignore
                        is_active=wallet.is_active,  # type: ignore
                        is_testnet=False,
                    )
                )

    # 2. Binance KOL - 只返回有活跃跟单配置的小号
    if platform is None or platform == "binance":
        # 查询有活跃跟单配置的 kol_account_id
        active_config_query = select(distinct(HLCopyConfig.kol_account_id)).where(
            HLCopyConfig.source_platform == "binance",
            HLCopyConfig.status == CopyStatus.ACTIVE.value,
            HLCopyConfig.kol_account_id.isnot(None),
        )
        config_result = await db.execute(active_config_query)
        active_kol_ids = config_result.scalars().all()

        if active_kol_ids:
            account_query = select(BinanceKolAccount).where(BinanceKolAccount.id.in_(active_kol_ids))
            if is_active is not None:
                account_query = account_query.where(BinanceKolAccount.is_active == is_active)

            account_result = await db.execute(account_query)
            accounts = account_result.scalars().all()

            for acc in accounts:
                decrypted_api_key = None
                decrypted_api_secret = None

                if acc.api_key:  # type: ignore
                    try:
                        decrypted_api_key = encryption_service.decrypt(acc.api_key)  # type: ignore# type: ignore
                    except Exception as e:
                        logger.warning(f"解密 api_key 失败: {e}")

                if acc.api_secret:  # type: ignore
                    try:
                        decrypted_api_secret = encryption_service.decrypt(acc.api_secret)  # type: ignore
                    except Exception as e:
                        logger.warning(f"解密 api_secret 失败: {e}")

                result.append(
                    FollowerKolAccountResponse(
                        id=acc.id,  # type: ignore
                        platform="binance",
                        api_key=decrypted_api_key,
                        api_secret=decrypted_api_secret,
                        kol_address=None,
                        is_active=acc.is_active,  # type: ignore
                        is_testnet=acc.is_testnet,  # type: ignore
                    )
                )

    logger.info(f"Follower 获取 KOL 账户: {len(result)} 个")
    return result


@router.get("/wallets", response_model=WalletListResponse)
async def get_monitored_wallets(
    _: bool = Depends(verify_follower_api_key),
    db: AsyncSession = Depends(get_async_db),
):
    """获取所有用户注册的钱包地址（供 Follower 项目使用）

    Follower 项目通过此接口获取需要监控的钱包地址列表。
    """
    result = await db.execute(
        select(HLUserWallet).where(HLUserWallet.is_active == True)
    )
    wallets = result.scalars().all()

    return WalletListResponse(wallets=[
        WalletItem(wallet_address=w.wallet_address, created_at=w.created_at)
        for w in wallets
    ])


@router.post("/kol/publish")
async def publish_kol_event(
    event: dict, _: bool = Depends(verify_follower_api_key), db: AsyncSession = Depends(get_async_db)
):
    """接收 Follower 发布的事件（备用接口）"""
    event_type = event.get("type")
    logger.info(f"收到 Follower 事件: {event_type}")

    return {"status": "ok"}
