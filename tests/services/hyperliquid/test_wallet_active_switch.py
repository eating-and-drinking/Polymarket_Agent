"""
测试 FundingWalletService.set_active_wallet — 切换活跃钱包

覆盖:
1. 正常切换：目标钱包设为活跃，其余设为非活跃
2. 目标钱包不存在 -> ValueError
3. 目标钱包未激活 -> ValueError
4. 多钱包场景下只有一个活跃
"""

import os
import sys

import pytest
from unittest.mock import MagicMock, AsyncMock, patch, PropertyMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.hyperliquid.funding.wallet_service import FundingWalletService


def _make_mock_wallet(wallet_id: int, user_id: int = 1, wallet_address: str = "0xabc",
                       is_active: bool = True, all_authorized: bool = True):
    auth_status = MagicMock()
    auth_status.all_authorized = all_authorized

    wallet = MagicMock()
    wallet.id = wallet_id
    wallet.user_id = user_id
    wallet.wallet_address = wallet_address
    wallet.is_active = is_active
    wallet.chain_type = "ethereum"
    wallet.auth_status = auth_status
    return wallet


class TestSetActiveWallet:
    """测试切换活跃钱包"""

    @pytest.mark.asyncio
    async def test_switch_active_wallet_success(self):
        """正常切换：目标钱包设为活跃，其余设为非活跃"""
        target_wallet = _make_mock_wallet(wallet_id=2, wallet_address="0xtarget", all_authorized=True)
        other_wallet = _make_mock_wallet(wallet_id=1, wallet_address="0xother", is_active=True)

        mock_db = AsyncMock()

        # get_wallet_by_address 返回目标钱包
        get_result = MagicMock()
        get_result.scalar_one_or_none = MagicMock(return_value=target_wallet)

        # list all wallets
        all_wallets_result = MagicMock()
        all_wallets_scalars = MagicMock()
        all_wallets_scalars.all = MagicMock(return_value=[other_wallet, target_wallet])
        all_wallets_result.scalars = MagicMock(return_value=all_wallets_scalars)

        # load_wallet_with_auth_status 返回目标钱包
        load_result = MagicMock()
        load_result.scalar_one_or_none = MagicMock(return_value=target_wallet)

        mock_db.execute = AsyncMock(side_effect=[get_result, all_wallets_result, load_result])
        mock_db.commit = AsyncMock()

        service = FundingWalletService(mock_db)
        result = await service.set_active_wallet(user_id=1, wallet_address="0xtarget")

        assert result is target_wallet
        # 验证 other_wallet 被设为非活跃
        assert other_wallet.is_active is False
        # 验证 target_wallet 被设为活跃
        assert target_wallet.is_active is True
        mock_db.commit.assert_called()

    @pytest.mark.asyncio
    async def test_switch_to_nonexistent_wallet_raises(self):
        """目标钱包不存在 -> ValueError"""
        mock_db = AsyncMock()
        get_result = MagicMock()
        get_result.scalar_one_or_none = MagicMock(return_value=None)
        mock_db.execute = AsyncMock(return_value=get_result)

        service = FundingWalletService(mock_db)
        with pytest.raises(ValueError, match="未找到资金钱包"):
            await service.set_active_wallet(user_id=1, wallet_address="0xnonexistent")

    @pytest.mark.asyncio
    async def test_switch_to_unactivated_wallet_raises(self):
        """目标钱包未激活 -> ValueError"""
        wallet = _make_mock_wallet(wallet_id=1, wallet_address="0xunactivated", all_authorized=False)

        mock_db = AsyncMock()
        get_result = MagicMock()
        get_result.scalar_one_or_none = MagicMock(return_value=wallet)
        mock_db.execute = AsyncMock(return_value=get_result)

        service = FundingWalletService(mock_db)
        with pytest.raises(ValueError, match="尚未完成激活"):
            await service.set_active_wallet(user_id=1, wallet_address="0xunactivated")

    @pytest.mark.asyncio
    async def test_multiple_wallets_only_one_active(self):
        """多钱包场景：切换后只有目标钱包为活跃"""
        wallet_a = _make_mock_wallet(wallet_id=1, wallet_address="0xa", is_active=True)
        wallet_b = _make_mock_wallet(wallet_id=2, wallet_address="0xb", is_active=True)
        wallet_c = _make_mock_wallet(wallet_id=3, wallet_address="0xc", is_active=False, all_authorized=True)

        mock_db = AsyncMock()

        get_result = MagicMock()
        get_result.scalar_one_or_none = MagicMock(return_value=wallet_c)

        all_wallets_result = MagicMock()
        all_wallets_scalars = MagicMock()
        all_wallets_scalars.all = MagicMock(return_value=[wallet_a, wallet_b, wallet_c])
        all_wallets_result.scalars = MagicMock(return_value=all_wallets_scalars)

        load_result = MagicMock()
        load_result.scalar_one_or_none = MagicMock(return_value=wallet_c)

        mock_db.execute = AsyncMock(side_effect=[get_result, all_wallets_result, load_result])
        mock_db.commit = AsyncMock()

        service = FundingWalletService(mock_db)
        result = await service.set_active_wallet(user_id=1, wallet_address="0xc")

        assert wallet_a.is_active is False
        assert wallet_b.is_active is False
        assert wallet_c.is_active is True
