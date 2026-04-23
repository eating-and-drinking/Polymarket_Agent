import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))) )

from app.services.hyperliquid.funding.worker_service import WalletActivationWorkerService


class TestBuilderFeeReconcileSelection:
    @pytest.mark.asyncio
    async def test_load_wallets_for_builder_fee_reconcile_skips_recently_checked_wallets(self):
        service = WalletActivationWorkerService()
        service._builder_fee_reconcile_cursor = 123

        mock_rows = [MagicMock(id=5, wallet_address="0xwallet")]
        mock_result = MagicMock()
        mock_result.all.return_value = mock_rows

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        rows = await service._load_wallets_for_builder_fee_reconcile(mock_db, limit=3)

        assert rows == [{"wallet_id": 5, "wallet_address": "0xwallet"}]

        statement = mock_db.execute.await_args.args[0]
        compiled = str(statement.compile(compile_kwargs={"literal_binds": True}))
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)

        assert "hl_wallet_auth_status.builder_fee_checked_at" in compiled
        assert "IS NULL" in compiled
        assert cutoff.strftime("%Y-%m-%d") in compiled
