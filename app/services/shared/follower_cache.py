"""Follower Redis 缓存重建

Backend 启动时从 DB 全量重建 Redis 数据集，
确保 follower:kol_accounts Hash 和 follower:user_wallets Set 与数据库一致。
"""
import json
import logging

from sqlalchemy import distinct, select

from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_client
from app.models.hyperliquid_models import (
    BinanceKolAccount,
    CopyStatus,
    HLCopyConfig,
    HLUserWallet,
    HLWallet,
)
from app.services.shared.kol_notification import (
    FOLLOWER_KOL_ACCOUNTS_KEY,
    FOLLOWER_USER_WALLETS_KEY,
)
from app.utils.encryption import encryption_service

logger = logging.getLogger(__name__)


async def rebuild_follower_cache():
    """从 DB 全量重建 follower Redis 数据集

    - follower:kol_accounts  Hash (field=kol_id, value=JSON)
    - follower:user_wallets   Set  (member=wallet_address)
    """
    async with AsyncSessionLocal() as db:
        # ========== 1. 重建 KOL 账户 Hash ==========
        kol_data: dict[str, str] = {}

        # Hyperliquid KOL
        hl_config_query = select(distinct(HLCopyConfig.wallet_id)).where(
            HLCopyConfig.source_platform == "hyperliquid",
            HLCopyConfig.status == CopyStatus.ACTIVE.value,
        )
        hl_result = await db.execute(hl_config_query)
        hl_wallet_ids = hl_result.scalars().all()

        if hl_wallet_ids:
            wallet_result = await db.execute(
                select(HLWallet).where(HLWallet.id.in_(hl_wallet_ids))
            )
            for wallet in wallet_result.scalars().all():
                entry = {
                    "id": wallet.id,
                    "platform": "hyperliquid",
                    "kol_address": wallet.address,
                    "is_active": wallet.is_active,
                    "is_testnet": False,
                }
                kol_data[str(wallet.id)] = json.dumps(entry)

        # Binance KOL
        bn_config_query = select(distinct(HLCopyConfig.kol_account_id)).where(
            HLCopyConfig.source_platform == "binance",
            HLCopyConfig.status == CopyStatus.ACTIVE.value,
            HLCopyConfig.kol_account_id.isnot(None),
        )
        bn_result = await db.execute(bn_config_query)
        bn_kol_ids = bn_result.scalars().all()

        if bn_kol_ids:
            acc_result = await db.execute(
                select(BinanceKolAccount).where(BinanceKolAccount.id.in_(bn_kol_ids))
            )
            for acc in acc_result.scalars().all():
                decrypted_api_key = None
                decrypted_api_secret = None
                if acc.api_key:
                    try:
                        decrypted_api_key = encryption_service.decrypt(acc.api_key)
                    except Exception:
                        pass
                if acc.api_secret:
                    try:
                        decrypted_api_secret = encryption_service.decrypt(acc.api_secret)
                    except Exception:
                        pass
                entry = {
                    "id": acc.id,
                    "platform": "binance",
                    "api_key": decrypted_api_key,
                    "api_secret": decrypted_api_secret,
                    "is_active": acc.is_active,
                    "is_testnet": acc.is_testnet,
                }
                kol_data[str(acc.id)] = json.dumps(entry)

        # 原子替换: 先删旧 key 再写新数据
        pipe = redis_client.pipeline()
        pipe.delete(FOLLOWER_KOL_ACCOUNTS_KEY)
        if kol_data:
            pipe.hset(FOLLOWER_KOL_ACCOUNTS_KEY, mapping=kol_data)
        await pipe.execute()

        # ========== 2. 重建用户钱包 Set ==========
        wallet_result = await db.execute(
            select(HLUserWallet.wallet_address).where(HLUserWallet.is_active == True)
        )
        wallet_addresses = [row[0].lower() for row in wallet_result.all()]

        pipe = redis_client.pipeline()
        pipe.delete(FOLLOWER_USER_WALLETS_KEY)
        if wallet_addresses:
            pipe.sadd(FOLLOWER_USER_WALLETS_KEY, *wallet_addresses)
        await pipe.execute()

    logger.info(
        f"Follower Redis 缓存重建完成: "
        f"KOL={len(kol_data)}, 钱包={len(wallet_addresses)}"
    )
