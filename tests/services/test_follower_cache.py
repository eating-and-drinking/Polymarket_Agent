"""Follower Redis 缓存及通知 单元测试

覆盖:
- T1: register_funding_wallet 调用 notify_wallet_event
- T2: delete_binance_kol_account 调用 notify_kol_change
- T3: kol_notification.py 中 Redis 数据集写入 (hset/hdel/sadd/srem)
- T4: follower_cache.py rebuild_follower_cache 全量重建
"""

import json
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, ".")

from app.services.shared.kol_notification import (
    FOLLOWER_KOL_ACCOUNTS_KEY,
    FOLLOWER_USER_WALLETS_KEY,
    notify_kol_change_async,
    notify_wallet_event_async,
)
from app.services.shared.follower_cache import rebuild_follower_cache


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_mock_redis():
    """构建标准 Redis mock，含 pubsub 和 pipeline 支持"""
    mock = AsyncMock()
    mock.hset = AsyncMock()
    mock.hdel = AsyncMock()
    mock.sadd = AsyncMock()
    mock.srem = AsyncMock()
    mock.publish = AsyncMock()

    mock_pipe = MagicMock()
    mock_pipe.delete = MagicMock(return_value=mock_pipe)
    mock_pipe.hset = MagicMock(return_value=mock_pipe)
    mock_pipe.sadd = MagicMock(return_value=mock_pipe)
    mock_pipe.execute = AsyncMock(return_value=[])
    mock.pipeline = MagicMock(return_value=mock_pipe)

    return mock, mock_pipe


def _make_hl_wallet(wallet_id=1, address="0xabc123", is_active=True):
    """构建模拟 HLWallet"""
    wallet = MagicMock()
    wallet.id = wallet_id
    wallet.address = address
    wallet.is_active = is_active
    return wallet


def _make_bn_account(account_id=10, api_key="enc_key", api_secret="enc_secret",
                     is_active=True, is_testnet=False):
    """构建模拟 BinanceKolAccount"""
    account = MagicMock()
    account.id = account_id
    account.api_key = api_key
    account.api_secret = api_secret
    account.is_active = is_active
    account.is_testnet = is_testnet
    return account


def _make_user_wallet_row(address="0xUserWallet1"):
    """构建模拟 HLUserWallet 行 (select 返回的 row tuple)"""
    return (address,)


def _mock_db_session():
    """创建标准 mock async session + context manager"""
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock()
    mock_db.commit = AsyncMock()
    return mock_db


def _patch_session(mock_db):
    """返回 patch 对象，使 AsyncSessionLocal 返回 mock_db"""
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_db)
    cm.__aexit__ = AsyncMock(return_value=False)

    patcher = patch(
        "app.services.shared.kol_notification.AsyncSessionLocal",
        return_value=cm,
    )
    return patcher


def _patch_session_for_cache(mock_db):
    """返回 patch 对象，使 follower_cache 的 AsyncSessionLocal 返回 mock_db"""
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_db)
    cm.__aexit__ = AsyncMock(return_value=False)

    patcher = patch(
        "app.services.shared.follower_cache.AsyncSessionLocal",
        return_value=cm,
    )
    return patcher


# ===========================================================================
# T3: notify_kol_change_async Redis 数据集写入
# ===========================================================================

class TestNotifyKolChangeRedisDataset:
    """测试 notify_kol_change_async 写入 Redis 数据集"""

    @pytest.mark.asyncio
    async def test_kol_add_hsets_to_redis(self):
        """有活跃配置时应调 hset 写入 kol_accounts Hash"""
        mock_redis, _ = _make_mock_redis()
        mock_db = _mock_db_session()
        hl_wallet = _make_hl_wallet(wallet_id=42, address="0xKOL_ADDR")

        with _patch_session(mock_db), \
             patch("app.services.shared.kol_notification.redis_client", mock_redis), \
             patch("app.services.shared.kol_notification._has_active_config",
                   new_callable=AsyncMock, return_value=True), \
             patch("app.services.shared.kol_notification._get_kol_account",
                   new_callable=AsyncMock, return_value=hl_wallet):

            result = await notify_kol_change_async(42, "hyperliquid")

        assert result == "kol:add"

        # 验证 hset 调用使用 RedisClient 包装器的 mapping 形式
        mock_redis.hset.assert_called_once()
        call_args = mock_redis.hset.call_args
        assert call_args[0][0] == FOLLOWER_KOL_ACCOUNTS_KEY
        mapping = call_args[1]["mapping"]
        assert mapping.keys() == {"42"}

        # 验证 JSON value 不包含 "type" 字段
        stored_value = json.loads(mapping["42"])
        assert "type" not in stored_value
        assert stored_value["id"] == 42
        assert stored_value["platform"] == "hyperliquid"
        assert stored_value["kol_address"] == "0xKOL_ADDR"

    @pytest.mark.asyncio
    async def test_kol_remove_hdels_from_redis(self):
        """无活跃配置时应调 hdel 从 kol_accounts Hash 删除"""
        mock_redis, _ = _make_mock_redis()
        mock_db = _mock_db_session()

        with _patch_session(mock_db), \
             patch("app.services.shared.kol_notification.redis_client", mock_redis), \
             patch("app.services.shared.kol_notification._has_active_config",
                   new_callable=AsyncMock, return_value=False):

            result = await notify_kol_change_async(99, "hyperliquid")

        assert result == "kol:remove"
        mock_redis.hdel.assert_called_once_with(FOLLOWER_KOL_ACCOUNTS_KEY, "99")

    @pytest.mark.asyncio
    async def test_kol_add_binance_includes_decrypted_keys(self):
        """Binance KOL add 应解密 api_key/api_secret 并写入 hset"""
        mock_redis, _ = _make_mock_redis()
        mock_db = _mock_db_session()
        bn_account = _make_bn_account(account_id=10)

        with _patch_session(mock_db), \
             patch("app.services.shared.kol_notification.redis_client", mock_redis), \
             patch("app.services.shared.kol_notification._has_active_config",
                   new_callable=AsyncMock, return_value=True), \
             patch("app.services.shared.kol_notification._get_kol_account",
                   new_callable=AsyncMock, return_value=bn_account), \
             patch("app.services.shared.kol_notification.encryption_service") as mock_enc:

            mock_enc.decrypt.side_effect = lambda x: f"decrypted_{x}"
            result = await notify_kol_change_async(10, "binance")

        assert result == "kol:add"
        mapping = mock_redis.hset.call_args[1]["mapping"]
        stored_value = json.loads(mapping["10"])
        assert stored_value["api_key"] == "decrypted_enc_key"
        assert stored_value["api_secret"] == "decrypted_enc_secret"


# ===========================================================================
# T3: notify_wallet_event_async Redis 数据集写入
# ===========================================================================

class TestNotifyWalletEventRedisDataset:
    """测试 notify_wallet_event_async 写入 Redis 数据集"""

    @pytest.mark.asyncio
    async def test_wallet_add_sadds_to_redis(self):
        """wallet:add 应调 sadd 写入 user_wallets Set"""
        mock_redis, _ = _make_mock_redis()

        with patch("app.services.shared.kol_notification.redis_client", mock_redis):
            result = await notify_wallet_event_async("0xABC", "wallet:add")

        assert result == "wallet:add"
        mock_redis.sadd.assert_called_once_with(FOLLOWER_USER_WALLETS_KEY, "0xabc")

    @pytest.mark.asyncio
    async def test_wallet_remove_srems_from_redis(self):
        """wallet:remove 应调 srem 从 user_wallets Set 删除"""
        mock_redis, _ = _make_mock_redis()

        with patch("app.services.shared.kol_notification.redis_client", mock_redis):
            result = await notify_wallet_event_async("0xABC", "wallet:remove")

        assert result == "wallet:remove"
        mock_redis.srem.assert_called_once_with(FOLLOWER_USER_WALLETS_KEY, "0xabc")

    @pytest.mark.asyncio
    async def test_wallet_address_normalized_to_lowercase(self):
        """钱包地址在 Redis 和 pubsub 中均应小写"""
        mock_redis, _ = _make_mock_redis()

        with patch("app.services.shared.kol_notification.redis_client", mock_redis):
            await notify_wallet_event_async("0xABCDEF", "wallet:add")

        # sadd 中的地址应为小写
        mock_redis.sadd.assert_called_once_with(FOLLOWER_USER_WALLETS_KEY, "0xabcdef")

        # publish 中的消息也应包含小写地址
        publish_call = mock_redis.publish.call_args
        msg = publish_call[0][1]
        assert msg["wallet_address"] == "0xabcdef"


# ===========================================================================
# T4: rebuild_follower_cache 全量重建
# ===========================================================================

class TestRebuildFollowerCache:
    """测试 rebuild_follower_cache 从 DB 全量重建 Redis 缓存"""

    @pytest.mark.asyncio
    async def test_rebuilds_kol_accounts_and_wallets(self):
        """HL wallet + BN account + user wallets 全量重建"""
        mock_redis, mock_pipe = _make_mock_redis()
        mock_db = _mock_db_session()

        hl_wallet = _make_hl_wallet(wallet_id=1, address="0xHL1")
        bn_account = _make_bn_account(account_id=10)

        # 模拟 DB 查询结果 (按 execute 调用顺序)
        # 1. HL CopyConfig wallet_ids
        hl_config_result = MagicMock()
        hl_config_result.scalars.return_value.all.return_value = [1]

        # 2. HLWallet 查询
        hl_wallet_result = MagicMock()
        hl_wallet_result.scalars.return_value.all.return_value = [hl_wallet]

        # 3. BN CopyConfig kol_account_ids
        bn_config_result = MagicMock()
        bn_config_result.scalars.return_value.all.return_value = [10]

        # 4. BinanceKolAccount 查询
        bn_account_result = MagicMock()
        bn_account_result.scalars.return_value.all.return_value = [bn_account]

        # 5. HLUserWallet 查询
        user_wallet_result = MagicMock()
        user_wallet_result.all.return_value = [
            _make_user_wallet_row("0xUserWallet1"),
            _make_user_wallet_row("0xUserWallet2"),
        ]

        mock_db.execute = AsyncMock(side_effect=[
            hl_config_result,
            hl_wallet_result,
            bn_config_result,
            bn_account_result,
            user_wallet_result,
        ])

        with _patch_session_for_cache(mock_db), \
             patch("app.services.shared.follower_cache.redis_client", mock_redis), \
             patch("app.services.shared.follower_cache.encryption_service") as mock_enc:

            mock_enc.decrypt.side_effect = lambda x: f"dec_{x}"
            await rebuild_follower_cache()

        # 验证 pipeline 调用: 两次 pipeline (kol + wallets)
        assert mock_redis.pipeline.call_count == 2

        # 第一次 pipeline: KOL 账户
        first_pipe = mock_redis.pipeline.return_value
        first_pipe.delete.assert_any_call(FOLLOWER_KOL_ACCOUNTS_KEY)
        first_pipe.hset.assert_called()

        # 验证 hset mapping 包含 HL 和 BN 数据
        hset_calls = first_pipe.hset.call_args_list
        # 只有一次 hset 调用 (mapping 形式)
        assert len(hset_calls) == 1
        mapping = hset_calls[0][1]["mapping"]
        assert "1" in mapping
        assert "10" in mapping

        hl_data = json.loads(mapping["1"])
        assert hl_data["platform"] == "hyperliquid"
        assert hl_data["kol_address"] == "0xHL1"

        bn_data = json.loads(mapping["10"])
        assert bn_data["platform"] == "binance"
        assert bn_data["api_key"] == "dec_enc_key"

        # 第二次 pipeline: 用户钱包
        first_pipe.delete.assert_any_call(FOLLOWER_USER_WALLETS_KEY)
        first_pipe.sadd.assert_called_once_with(
            FOLLOWER_USER_WALLETS_KEY, "0xuserwallet1", "0xuserwallet2"
        )

        # execute 调用两次
        assert first_pipe.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_empty_db_clears_redis(self):
        """DB 无数据时应只 delete key，不 hset/sadd"""
        mock_redis, mock_pipe = _make_mock_redis()
        mock_db = _mock_db_session()

        # 所有查询返回空
        hl_config_result = MagicMock()
        hl_config_result.scalars.return_value.all.return_value = []

        bn_config_result = MagicMock()
        bn_config_result.scalars.return_value.all.return_value = []

        user_wallet_result = MagicMock()
        user_wallet_result.all.return_value = []

        mock_db.execute = AsyncMock(side_effect=[
            hl_config_result,
            bn_config_result,
            user_wallet_result,
        ])

        with _patch_session_for_cache(mock_db), \
             patch("app.services.shared.follower_cache.redis_client", mock_redis):

            await rebuild_follower_cache()

        pipe = mock_redis.pipeline.return_value

        # 验证 delete 被调用
        pipe.delete.assert_any_call(FOLLOWER_KOL_ACCOUNTS_KEY)
        pipe.delete.assert_any_call(FOLLOWER_USER_WALLETS_KEY)

        # 验证 hset/sadd 未被调用
        pipe.hset.assert_not_called()
        pipe.sadd.assert_not_called()

        # execute 仍然调用两次
        assert pipe.execute.call_count == 2


# ===========================================================================
# T1: register_funding_wallet 调用 notify_wallet_event
# ===========================================================================

class TestRegisterFundingWalletNotification:
    """测试 register_funding_wallet 注册成功后调用 notify_wallet_event"""

    @pytest.mark.asyncio
    async def test_calls_notify_wallet_event(self):
        """注册钱包成功后应调用 notify_wallet_event"""
        mock_wallet = MagicMock()
        mock_wallet.wallet_address = "0xNewWallet"
        mock_wallet.id = 1
        mock_wallet.privy_wallet_id = "privy_123"
        mock_wallet.chain_type = "ethereum"
        mock_wallet.eth_balance = None
        mock_wallet.usdc_balance = None
        mock_wallet.is_active = True
        mock_wallet.agent_address = None
        mock_wallet.agent_valid_until = None
        mock_wallet.created_at = None
        mock_wallet.updated_at = None
        mock_wallet.auth_status = None

        mock_service_cls = MagicMock()
        mock_service_instance = AsyncMock()
        mock_service_instance.register_wallet = AsyncMock(return_value=mock_wallet)
        mock_service_cls.return_value = mock_service_instance
        mock_service_cls._normalize_chain_type = MagicMock(return_value="ethereum")

        mock_user = MagicMock()
        mock_user.id = 1

        mock_db = AsyncMock()

        with patch(
            "app.api.endpoints.hyperliquid_funding_wallets.FundingWalletService",
            mock_service_cls,
        ), patch(
            "app.api.endpoints.hyperliquid_funding_wallets.notify_wallet_event"
        ) as mock_notify:
            from app.api.endpoints.hyperliquid_funding_wallets import (
                register_funding_wallet,
                FundingWalletRegisterRequest,
            )

            request = FundingWalletRegisterRequest(
                wallet_address="0x" + "a" * 40,
                chain_type="ethereum",
            )
            await register_funding_wallet(request, mock_user, mock_db)

            mock_notify.assert_called_once_with("0xNewWallet", "wallet:add")


# ===========================================================================
# T2: delete_binance_kol_account 调用 notify_kol_change
# ===========================================================================

class TestDeleteBinanceKolNotification:
    """测试 delete_binance_kol_account 删除后调用 notify_kol_change"""

    @pytest.mark.asyncio
    async def test_calls_notify_kol_change(self):
        """删除账户后应调用 notify_kol_change"""
        mock_account = MagicMock()
        mock_account.id = 55

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_account

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.delete = AsyncMock()
        mock_db.commit = AsyncMock()

        mock_user = MagicMock()
        mock_user.id = 1

        with patch(
            "app.api.endpoints.kol_binance.verify_kol_permission",
            new_callable=AsyncMock,
        ), patch(
            "app.api.endpoints.kol_binance.notify_kol_change"
        ) as mock_notify:
            from app.api.endpoints.kol_binance import delete_binance_kol_account

            await delete_binance_kol_account(
                account_id=55, current_user=mock_user, db=mock_db
            )

            mock_notify.assert_called_once_with(55, "binance", action="delete")
