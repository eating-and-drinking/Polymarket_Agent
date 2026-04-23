"""
测试 hyperliquid_funding_wallets.py API 端点

覆盖:
1. Pydantic 模型验证 (FundingWalletResponse.total_trades, StrategyStats, TradeHistory)
2. HLFundingTrade ORM 模型字段
3. _write_funding_trade 幂等保护逻辑
4. STEP_ACTION_TYPE_MAP 映射
"""

import os
import sys
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, AsyncMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.models.hyperliquid_models import (
    HLFundingTrade,
    HLTrade,
    HLUserWallet,
    HLWalletActivationJob,
)
from app.api.endpoints.hyperliquid_funding_wallets import (
    FundingWalletResponse,
    FundingWalletStrategyStatsResponse,
    FundingWalletTradeHistoryItem,
    FundingWalletTradeHistoryResponse,
)


# =====================================================================
# 1. 测试 Pydantic 模型验证
# =====================================================================


class TestFundingWalletResponseSchema:
    """FundingWalletResponse.total_trades 字段验证"""

    def test_total_trades_field_exists(self):
        """total_trades 字段存在且默认为 None"""
        from app.api.endpoints.hyperliquid_funding_wallets import FundingWalletAuthStatusResponse

        resp = FundingWalletResponse(
            id=1,
            wallet_address="0xabc123",
            privy_wallet_id=None,
            chain_type="ethereum",
            eth_balance="0.05",
            usdc_balance="1000.00",
            is_active=True,
            agent_address=None,
            agent_valid_until=None,
            created_at="2025-01-01T00:00:00Z",
            updated_at=None,
            auth_status=FundingWalletAuthStatusResponse(
                status="activated",
                is_authorized=True,
                is_activated=True,
            ),
        )
        assert resp.total_trades is None

    def test_total_trades_field_with_value(self):
        """total_trades 字段可以设置具体数值"""
        from app.api.endpoints.hyperliquid_funding_wallets import FundingWalletAuthStatusResponse

        resp = FundingWalletResponse(
            id=1,
            wallet_address="0xabc123",
            privy_wallet_id=None,
            chain_type="ethereum",
            eth_balance="0.05",
            usdc_balance="1000.00",
            is_active=True,
            agent_address=None,
            agent_valid_until=None,
            created_at="2025-01-01T00:00:00Z",
            updated_at=None,
            auth_status=FundingWalletAuthStatusResponse(
                status="activated",
                is_authorized=True,
                is_activated=True,
            ),
            total_trades=47,
        )
        assert resp.total_trades == 47


class TestFundingWalletStrategyStatsResponse:
    """FundingWalletStrategyStatsResponse 验证"""

    def test_strategy_stats_response_valid(self):
        """完整响应字段验证"""
        resp = FundingWalletStrategyStatsResponse(
            wallet_address="0xabc123",
            period="180d",
            win_rate=65.5,
            total_fills=1234,
            winning_fills=808,
            period_start="2025-10-13T00:00:00Z",
            period_end="2026-04-09T00:00:00Z",
        )
        assert resp.wallet_address == "0xabc123"
        assert resp.period == "180d"
        assert resp.win_rate == 65.5
        assert resp.total_fills == 1234
        assert resp.winning_fills == 808

    def test_strategy_stats_response_zero_fills(self):
        """无成交记录时返回 0"""
        resp = FundingWalletStrategyStatsResponse(
            wallet_address="0xabc123",
            period="180d",
            win_rate=0.0,
            total_fills=0,
            winning_fills=0,
            period_start="2025-10-13T00:00:00Z",
            period_end="2026-04-09T00:00:00Z",
        )
        assert resp.total_fills == 0
        assert resp.winning_fills == 0
        assert resp.win_rate == 0.0


class TestFundingWalletTradeHistoryResponse:
    """FundingWalletTradeHistoryItem / Response 验证"""

    def test_trade_history_item_valid(self):
        """单条历史记录字段验证"""
        item = FundingWalletTradeHistoryItem(
            id=1,
            action_type="bridge_usdc",
            amount="500.00",
            destination=None,
            tx_hash="0xabc123",
            nonce="1744567890000",
            status="confirmed",
            created_at="2026-01-10T08:00:00Z",
        )
        assert item.action_type == "bridge_usdc"
        assert item.amount == "500.00"
        assert item.status == "confirmed"

    def test_trade_history_item_withdraw(self):
        """withdraw 类型包含 destination"""
        item = FundingWalletTradeHistoryItem(
            id=2,
            action_type="withdraw",
            amount="100.00",
            destination="0xdestination123",
            tx_hash="0xdef456",
            nonce="1744567890001",
            status="pending",
            created_at="2026-01-15T10:30:00Z",
        )
        assert item.action_type == "withdraw"
        assert item.destination == "0xdestination123"
        assert item.status == "pending"

    def test_trade_history_response_pagination(self):
        """分页响应验证"""
        item = FundingWalletTradeHistoryItem(
            id=1,
            action_type="bridge_usdc",
            amount="500.00",
            destination=None,
            tx_hash="0xabc123",
            nonce=None,
            status="confirmed",
            created_at="2026-01-10T08:00:00Z",
        )
        resp = FundingWalletTradeHistoryResponse(
            wallet_address="0xabc123",
            trades=[item],
            total=25,
            page=1,
            page_size=10,
            total_pages=3,
        )
        assert resp.total == 25
        assert resp.page == 1
        assert resp.page_size == 10
        assert resp.total_pages == 3
        assert len(resp.trades) == 1


# =====================================================================
# 2. 测试 HLFundingTrade ORM 模型
# =====================================================================


class TestHLFundingTradeModel:
    """HLFundingTrade 字段验证"""

    def test_hl_funding_trade_columns(self):
        """验证所有字段存在"""
        trade = HLFundingTrade(
            wallet_id=1,
            user_id=1,
            wallet_address="0xabc123",
            action_type="bridge_usdc",
            amount="500.00",
            destination=None,
            tx_hash="0xtxhash",
            nonce="12345",
            status="confirmed",
            raw_payload={"test": "data"},
        )
        assert trade.wallet_id == 1
        assert trade.user_id == 1
        assert trade.wallet_address == "0xabc123"
        assert trade.action_type == "bridge_usdc"
        assert trade.amount == "500.00"
        assert trade.tx_hash == "0xtxhash"
        assert trade.nonce == "12345"
        assert trade.status == "confirmed"

    def test_hl_funding_trade_action_types(self):
        """验证所有 action_type 取值"""
        for action_type in ["bridge_usdc", "set_referrer", "approve_agent", "approve_builder_fee", "withdraw"]:
            trade = HLFundingTrade(
                wallet_id=1,
                user_id=1,
                wallet_address="0xabc123",
                action_type=action_type,
                status="confirmed",
            )
            assert trade.action_type == action_type

    def test_hl_funding_trade_status_values(self):
        """验证 status 取值"""
        for status in ["confirmed", "pending", "failed"]:
            trade = HLFundingTrade(
                wallet_id=1,
                user_id=1,
                wallet_address="0xabc123",
                action_type="bridge_usdc",
                status=status,
            )
            assert trade.status == status


# =====================================================================
# 3. 测试 _write_funding_trade 幂等保护
# =====================================================================


class TestWriteFundingTradeIdempotency:
    """_write_funding_trade 幂等保护逻辑"""

    @pytest.mark.asyncio
    async def test_duplicate_tx_hash_skipped(self):
        """相同 tx_hash 被识别为重复，跳过写入"""
        from app.services.hyperliquid.funding.activation_service import WalletActivationService
        from sqlalchemy import select

        # Mock db session
        mock_db = AsyncMock()
        mock_scalar = AsyncMock()
        mock_scalar.scalar_one_or_none = MagicMock(return_value=1)  # 已存在
        mock_db.scalar = mock_scalar

        # Mock job
        mock_wallet = MagicMock()
        mock_wallet.wallet_address = "0xabc123"
        mock_job = MagicMock()
        mock_job.wallet_id = 1
        mock_job.user_id = 1
        mock_job.wallet = mock_wallet

        service = WalletActivationService(mock_db)
        service.db = mock_db

        # 调用 _write_funding_trade
        await service._write_funding_trade(
            job=mock_job,
            wallet_address="0xabc123",
            action_type="bridge_usdc",
            tx_hash="0xtxhash123",
            payload={"bridge_amount_usdc": "500"},
        )

        # db.add 不应该被调用
        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_new_tx_hash_inserted(self):
        """新的 tx_hash 应正常写入"""
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        mock_db = AsyncMock()
        mock_db.scalar = AsyncMock(return_value=None)  # 不存在，返回 None
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        mock_wallet = MagicMock()
        mock_wallet.wallet_address = "0xabc123"
        mock_job = MagicMock()
        mock_job.wallet_id = 1
        mock_job.user_id = 1
        mock_job.wallet = mock_wallet

        service = WalletActivationService(mock_db)
        service.db = mock_db

        await service._write_funding_trade(
            job=mock_job,
            wallet_address="0xabc123",
            action_type="bridge_usdc",
            tx_hash="0xnewtxhash",
            payload={"bridge_amount_usdc": "500", "nonce": "12345"},
        )

        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_write_trade_uses_prefetched_wallet_address(self):
        """落库时只使用预先提取的钱包地址，避免访问过期关系对象"""
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        mock_db = AsyncMock()
        mock_db.scalar = AsyncMock(return_value=None)
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        mock_wallet = MagicMock()
        type(mock_wallet).wallet_address = property(lambda _: (_ for _ in ()).throw(AssertionError("should not read wallet")))

        mock_job = MagicMock()
        mock_job.wallet_id = 1
        mock_job.user_id = 1
        mock_job.wallet = mock_wallet

        service = WalletActivationService(mock_db)
        service.db = mock_db

        await service._write_funding_trade(
            job=mock_job,
            wallet_address="0xprefetched",
            action_type="bridge_usdc",
            tx_hash="0xprefetchedhash",
            payload={"bridge_amount_usdc": "500"},
        )

        trade = mock_db.add.call_args[0][0]
        assert trade.wallet_address == "0xprefetched"


# =====================================================================
# 4. 测试 STEP_ACTION_TYPE_MAP 映射
# =====================================================================


class TestFundingWalletTradeHistoryQueries:
    """trade-history 本地查询回归测试"""

    @pytest.mark.asyncio
    async def test_get_trade_history_page_queries_local_rows_by_wallet_id(self):
        from app.services.hyperliquid.funding.wallet_service import FundingWalletService

        service = FundingWalletService(AsyncMock())
        trade = MagicMock(
            id=1,
            action_type="withdraw",
            amount="12.5",
            destination="0xdst",
            tx_hash="0xtx",
            nonce="123",
            status="confirmed",
            created_at=datetime(2026, 4, 14, tzinfo=timezone.utc),
        )

        count_result = MagicMock()
        count_result.scalar.return_value = 1
        rows_result = MagicMock()
        rows_result.scalars.return_value.all.return_value = [trade]

        service.db.execute = AsyncMock(side_effect=[count_result, rows_result])

        total, total_pages, trades = await service.get_trade_history_page(
            wallet_id=9,
            page=1,
            page_size=10,
        )

        assert total == 1
        assert total_pages == 1
        assert trades == [trade]
        assert service.db.execute.await_count == 2

    @pytest.mark.asyncio
    async def test_get_trade_history_page_returns_empty_page_when_no_local_rows(self):
        from app.services.hyperliquid.funding.wallet_service import FundingWalletService

        service = FundingWalletService(AsyncMock())

        count_result = MagicMock()
        count_result.scalar.return_value = 0
        rows_result = MagicMock()
        rows_result.scalars.return_value.all.return_value = []

        service.db.execute = AsyncMock(side_effect=[count_result, rows_result])

        total, total_pages, trades = await service.get_trade_history_page(
            wallet_id=9,
            page=1,
            page_size=10,
        )

        assert total == 0
        assert total_pages == 1
        assert trades == []

    @pytest.mark.asyncio
    async def test_trade_history_uses_wallet_address_only(self, monkeypatch):
        from app.api.endpoints.hyperliquid_funding_wallets import get_funding_wallet_trade_history

        wallet = MagicMock(id=9, wallet_address="0xwallet")
        trade = MagicMock(
            id=1,
            action_type="withdraw",
            amount="12.5",
            destination="0xdst",
            tx_hash="0xtx",
            nonce="123",
            status="confirmed",
            created_at=datetime(2026, 4, 14, tzinfo=timezone.utc),
        )

        service = MagicMock()
        service.get_wallet_by_address = AsyncMock(return_value=wallet)
        service.get_trade_history_page = AsyncMock(return_value=(1, 1, [trade]))
        monkeypatch.setattr(
            "app.api.endpoints.hyperliquid_funding_wallets.FundingWalletService",
            lambda db: service,
        )

        response = await get_funding_wallet_trade_history(
            wallet_address="0xwallet",
            page=1,
            page_size=10,
            current_user=MagicMock(id=77),
            db=AsyncMock(),
        )

        assert response.wallet_address == "0xwallet"
        assert response.total == 1
        assert response.trades[0].action_type == "withdraw"
        service.get_wallet_by_address.assert_awaited_once_with(77, "0xwallet")
        service.get_trade_history_page.assert_awaited_once_with(wallet_id=9, page=1, page_size=10)

    @pytest.mark.asyncio
    async def test_trade_history_returns_404_for_unknown_wallet_address(self, monkeypatch):
        from app.api.endpoints.hyperliquid_funding_wallets import get_funding_wallet_trade_history

        service = MagicMock()
        service.get_wallet_by_address = AsyncMock(return_value=None)
        monkeypatch.setattr(
            "app.api.endpoints.hyperliquid_funding_wallets.FundingWalletService",
            lambda db: service,
        )

        with pytest.raises(Exception) as exc_info:
            await get_funding_wallet_trade_history(
                wallet_address="0xmissing",
                page=1,
                page_size=10,
                current_user=MagicMock(id=77),
                db=AsyncMock(),
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "未找到资金钱包"

    def test_trade_history_response_schema_stays_wallet_address_only(self):
        item = FundingWalletTradeHistoryItem(
            id=1,
            action_type="bridge_usdc",
            amount="500.00",
            destination=None,
            tx_hash="0xabc123",
            nonce=None,
            status="confirmed",
            created_at="2026-01-10T08:00:00Z",
        )

        resp = FundingWalletTradeHistoryResponse(
            wallet_address="0xabc123",
            trades=[item],
            total=25,
            page=1,
            page_size=10,
            total_pages=3,
        )

        assert resp.wallet_address == "0xabc123"
        assert not hasattr(resp, "privy_wallet_id")


class TestStepActionTypeMap:
    """步骤名到 action_type 的映射验证"""

    def test_step_action_type_map_complete(self):
        """所有步骤都有对应的 action_type"""
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        assert WalletActivationService.STEP_ACTION_TYPE_MAP == {
            "deposit": "bridge_usdc",
            "referral": "set_referrer",
            "agent": "approve_agent",
            "builder_fee": "approve_builder_fee",
        }

    def test_action_type_mapping_for_all_steps(self):
        """每个步骤映射到正确的 action_type"""
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        assert WalletActivationService.STEP_ACTION_TYPE_MAP["deposit"] == "bridge_usdc"
        assert WalletActivationService.STEP_ACTION_TYPE_MAP["referral"] == "set_referrer"
        assert WalletActivationService.STEP_ACTION_TYPE_MAP["agent"] == "approve_agent"
        assert WalletActivationService.STEP_ACTION_TYPE_MAP["builder_fee"] == "approve_builder_fee"


class TestActivationImportExistingHyperliquidAccount:
    """已存在 Hyperliquid 账户时的补激活逻辑"""

    @pytest.mark.asyncio
    async def test_mark_deposit_ready_from_existing_hyperliquid_account(self):
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        mock_db = AsyncMock()
        mock_api_client = AsyncMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(return_value={"assetPositions": []})

        wallet = MagicMock()
        wallet.wallet_address = "0xabc123"

        auth_status = MagicMock()
        auth_status.deposit_done = False
        auth_status.error_step = "deposit"
        auth_status.error_message = "old error"

        service = WalletActivationService(mock_db, api_client=mock_api_client)

        await service._mark_deposit_ready_from_existing_hyperliquid_account(wallet, auth_status)

        assert auth_status.deposit_done is True
        assert auth_status.error_step is None
        assert auth_status.error_message is None
        mock_api_client.get_clearinghouse_state.assert_awaited_once_with("0xabc123")

    @pytest.mark.asyncio
    async def test_mark_deposit_ready_keeps_original_state_when_remote_account_missing(self):
        from app.services.hyperliquid.funding.activation_service import WalletActivationService

        mock_db = AsyncMock()
        mock_api_client = AsyncMock()
        mock_api_client.get_clearinghouse_state = AsyncMock(
            side_effect=Exception("User or API Wallet 0xabc123 does not exist")
        )

        wallet = MagicMock()
        wallet.wallet_address = "0xabc123"

        auth_status = MagicMock()
        auth_status.deposit_done = False
        auth_status.error_step = "deposit"
        auth_status.error_message = "still pending"

        service = WalletActivationService(mock_db, api_client=mock_api_client)

        await service._mark_deposit_ready_from_existing_hyperliquid_account(wallet, auth_status)

        assert auth_status.deposit_done is False
        assert auth_status.error_step == "deposit"
        assert auth_status.error_message == "still pending"
