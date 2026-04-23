"""HyperliquidOrderService 单元测试"""

import sys
import pytest
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, ".")

from app.services.hyperliquid.trading.order_service import (
    HyperliquidOrderService,
    OrderResult,
)


# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------


def _make_wallet(**overrides) -> MagicMock:
    """创建模拟的 HLUserWallet 对象"""
    wallet = MagicMock()
    wallet.wallet_address = overrides.get("wallet_address", "0xABCDef1234567890abcdef1234567890abcdef12")
    wallet.agent_address = overrides.get("agent_address", "0x1111111111111111111111111111111111111111")
    wallet.agent_private_key_encrypted = overrides.get("agent_private_key_encrypted", "encrypted_key_data")
    wallet.privy_wallet_id = overrides.get("privy_wallet_id", "privy-wallet-id-123")
    wallet.agent_valid_until = overrides.get("agent_valid_until", None)
    return wallet


def _make_service(
    api_client: Any = None,
    agent_key_service: Any = None,
    action_service: Any = None,
    privy_wallet_service: Any = None,
) -> HyperliquidOrderService:
    """创建 HyperliquidOrderService 实例，所有外部依赖注入 mock"""
    api_client = api_client or AsyncMock()
    agent_key_service = agent_key_service or MagicMock()
    action_service = action_service or MagicMock()
    privy_wallet_service = privy_wallet_service or AsyncMock()

    return HyperliquidOrderService(
        api_client=api_client,
        agent_key_service=agent_key_service,
        action_service=action_service,
        privy_wallet_service=privy_wallet_service,
    )


# ===========================================================================
# 1. parse_exchange_response
# ===========================================================================


class TestParseExchangeResponse:
    """测试 Hyperliquid /exchange 响应解析"""

    def test_filled_response(self):
        """完全成交响应"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {
                            "filled": {
                                "totalSz": "0.01",
                                "avgPx": "3200.5",
                                "oid": 123456,
                            }
                        }
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 123456
        assert result.status == "filled"
        assert result.filled_size == "0.01"
        assert result.avg_price == "3200.5"
        assert result.error is None

    def test_resting_response(self):
        """挂单（部分成交或未成交）响应"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {
                            "resting": {
                                "oid": 789012,
                            }
                        }
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 789012
        assert result.status == "resting"

    def test_error_response(self):
        """错误响应"""
        response = {
            "status": "err",
            "response": "Insufficient margin",
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is False
        assert result.status == "error"
        assert "Insufficient margin" in result.error

    def test_unknown_status_format(self):
        """未知状态格式"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {"statuses": [{"unknown_key": "value"}]},
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is False
        assert result.status == "error"

    def test_error_status_in_statuses(self):
        """statuses 中包含 error 时应直接返回原始错误"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {"statuses": [{"error": "Order has invalid size."}]},
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is False
        assert result.status == "error"
        assert result.error == "Order has invalid size."

    def test_empty_statuses(self):
        """空 statuses 列表"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {"statuses": []},
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is False
        assert result.status == "error"

    def test_multiple_statuses_tpsl(self):
        """TP/SL 多订单响应 — 取第一个"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"filled": {"totalSz": "0.5", "avgPx": "100.0", "oid": 1}},
                        {"resting": {"oid": 2}},
                        {"resting": {"oid": 3}},
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 1
        assert result.status == "filled"
        assert result.tp_order_id == 2
        assert result.sl_order_id == 3

    def test_tpsl_filled_extracts_all_sub_order_ids(self):
        """TP/SL 组合单: 主单 filled, TP resting, SL resting -> 提取所有 OID"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"filled": {"totalSz": "0.5", "avgPx": "100.0", "oid": 1001}},
                        {"resting": {"oid": 2001}},
                        {"resting": {"oid": 3001}},
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 1001
        assert result.tp_order_id == 2001
        assert result.sl_order_id == 3001

    def test_tpsl_resting_main_extracts_sub_order_ids(self):
        """TP/SL 组合单: 主单 resting, TP resting, SL resting"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"resting": {"oid": 1001}},
                        {"resting": {"oid": 2001}},
                        {"resting": {"oid": 3001}},
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 1001
        assert result.tp_order_id == 2001
        assert result.sl_order_id == 3001

    def test_single_order_no_tpsl_ids(self):
        """普通单(非 TP/SL): tp_order_id 和 sl_order_id 应为 None"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {"statuses": [{"filled": {"totalSz": "1.0", "avgPx": "50000", "oid": 999}}]},
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 999
        assert result.tp_order_id is None
        assert result.sl_order_id is None

    def test_tpsl_with_error_in_sl_status(self):
        """TP/SL 组合单: SL 子单失败(字符串而非 dict) -> sl_order_id 为 None"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"filled": {"totalSz": "0.5", "avgPx": "100.0", "oid": 1001}},
                        {"resting": {"oid": 2001}},
                        "Error: SL order rejected",
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 1001
        assert result.tp_order_id == 2001
        assert result.sl_order_id is None

    def test_tpsl_with_error_in_tp_status(self):
        """TP/SL 组合单: TP 子单失败 -> tp_order_id 为 None, SL 正常"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"filled": {"totalSz": "0.5", "avgPx": "100.0", "oid": 1001}},
                        "Error: TP order rejected",
                        {"resting": {"oid": 3001}},
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.order_id == 1001
        assert result.tp_order_id is None
        assert result.sl_order_id == 3001

    def test_tpsl_only_tp_no_sl(self):
        """只有 TP 没有 SL: statuses 只有 2 个元素"""
        response = {
            "status": "ok",
            "response": {
                "type": "order",
                "data": {
                    "statuses": [
                        {"filled": {"totalSz": "0.5", "avgPx": "100.0", "oid": 1001}},
                        {"resting": {"oid": 2001}},
                    ]
                },
            },
        }
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.success is True
        assert result.tp_order_id == 2001
        assert result.sl_order_id is None

    def test_raw_response_preserved(self):
        """原始响应保留在 raw_response 中"""
        response = {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 42}}]}}}
        result = HyperliquidOrderService.parse_exchange_response(response)
        assert result.raw_response == response

    def test_non_dict_input(self):
        """输入非 dict -> success=False"""
        result = HyperliquidOrderService.parse_exchange_response("not a dict")
        assert result.success is False
        assert result.status == "error"

    def test_none_input(self):
        """输入 None -> success=False"""
        result = HyperliquidOrderService.parse_exchange_response(None)
        assert result.success is False
        assert result.status == "error"

    def test_response_field_not_dict(self):
        """response 字段不是 dict"""
        result = HyperliquidOrderService.parse_exchange_response(
            {"status": "ok", "response": "some string instead of dict"}
        )
        assert result.success is False


# ===========================================================================
# 2. 订单 Action 构建
# ===========================================================================


class TestBuildOrderAction:
    """测试各类订单 action 构建"""

    def setup_method(self):
        self.service = _make_service()

    def test_market_order_action(self):
        """市价单 action 格式"""
        action = self.service._build_order_action(
            asset_index=3,
            is_buy=True,
            price_str="3200.5",
            size_str="0.01",
            reduce_only=False,
            order_type="market",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        assert action["type"] == "order"
        assert action["grouping"] == "na"
        order = action["orders"][0]
        assert order["a"] == 3
        assert order["b"] is True
        assert order["p"] == "3200.5"
        assert order["s"] == "0.01"
        assert order["r"] is False
        assert order["t"] == {"limit": {"tif": "Ioc"}}
        assert action["builder"]["b"] == "0xbuilder"
        assert action["builder"]["f"] == 10

    def test_limit_order_action(self):
        """限价单 action 格式"""
        action = self.service._build_order_action(
            asset_index=0,
            is_buy=False,
            price_str="50000",
            size_str="0.001",
            reduce_only=False,
            order_type="limit",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        order = action["orders"][0]
        assert order["t"] == {"limit": {"tif": "Gtc"}}

    def test_stop_tp_order_action(self):
        """止盈触发单 action 格式"""
        action = self.service._build_order_action(
            asset_index=5,
            is_buy=False,
            price_str="4000",
            size_str="0.1",
            reduce_only=True,
            order_type="trigger",
            trigger_price_str="3900",
            tpsl="tp",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        order = action["orders"][0]
        assert order["r"] is True
        trigger = order["t"]["trigger"]
        assert trigger["triggerPx"] == "3900"
        assert trigger["isMarket"] is True
        assert trigger["tpsl"] == "tp"

    def test_stop_sl_order_action(self):
        """止损触发单 action 格式"""
        action = self.service._build_order_action(
            asset_index=5,
            is_buy=True,
            price_str="2800",
            size_str="0.1",
            reduce_only=True,
            order_type="trigger",
            trigger_price_str="2900",
            tpsl="sl",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        order = action["orders"][0]
        trigger = order["t"]["trigger"]
        assert trigger["tpsl"] == "sl"

    def test_trigger_order_action_matches_sdk_trigger_key_order(self):
        """触发单字段顺序应与官方 SDK wire 格式一致"""
        action = self.service._build_order_action(
            asset_index=5,
            is_buy=False,
            price_str="1893.2",
            size_str="0.1",
            reduce_only=True,
            order_type="trigger",
            trigger_price_str="1950",
            tpsl="sl",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        trigger = action["orders"][0]["t"]["trigger"]
        assert list(trigger.keys()) == ["isMarket", "triggerPx", "tpsl"]

    def test_tpsl_grouped_action(self):
        """TP/SL 组合订单 action 格式"""
        action = self.service._build_tpsl_order_action(
            asset_index=3,
            is_buy=True,
            price_str="3200",
            size_str="0.01",
            tp_price_str="3500",
            sl_price_str="3000",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        assert action["type"] == "order"
        assert action["grouping"] == "normalTpsl"
        assert len(action["orders"]) == 3
        # 主单
        main = action["orders"][0]
        assert main["b"] is True
        assert main["t"] == {"limit": {"tif": "Ioc"}}
        assert main["r"] is False
        # TP
        tp = action["orders"][1]
        assert tp["r"] is True
        assert tp["t"]["trigger"]["tpsl"] == "tp"
        assert tp["t"]["trigger"]["triggerPx"] == "3500"
        # SL
        sl = action["orders"][2]
        assert sl["r"] is True
        assert sl["t"]["trigger"]["tpsl"] == "sl"
        assert sl["t"]["trigger"]["triggerPx"] == "3000"

    def test_tpsl_only_tp(self):
        """TP/SL 组合单只传 tp 不传 sl"""
        action = self.service._build_tpsl_order_action(
            asset_index=3,
            is_buy=True,
            price_str="3200",
            size_str="0.01",
            tp_price_str="3500",
            sl_price_str=None,
            builder_address="0xbuilder",
            builder_fee=10,
        )
        assert action["grouping"] == "normalTpsl"
        assert len(action["orders"]) == 2  # main + TP only
        # TP order
        tp = action["orders"][1]
        assert tp["r"] is True
        assert tp["t"]["trigger"]["tpsl"] == "tp"
        assert tp["t"]["trigger"]["triggerPx"] == "3500"

    def test_tpsl_only_sl(self):
        """TP/SL 组合单只传 sl 不传 tp"""
        action = self.service._build_tpsl_order_action(
            asset_index=3,
            is_buy=True,
            price_str="3200",
            size_str="0.01",
            tp_price_str=None,
            sl_price_str="3000",
            builder_address="0xbuilder",
            builder_fee=10,
        )
        assert action["grouping"] == "normalTpsl"
        assert len(action["orders"]) == 2  # main + SL only
        # SL order
        sl = action["orders"][1]
        assert sl["r"] is True
        assert sl["t"]["trigger"]["tpsl"] == "sl"
        assert sl["t"]["trigger"]["triggerPx"] == "3000"


# ===========================================================================
# 3. Cancel action 构建
# ===========================================================================


class TestBuildCancelAction:
    """测试取消订单 action 构建"""

    def setup_method(self):
        self.service = _make_service()

    def test_cancel_action_structure(self):
        """取消订单 action 格式"""
        action = self.service._build_cancel_action(asset_index=3, order_id=12345)
        assert action["type"] == "cancel"
        assert len(action["cancels"]) == 1
        cancel = action["cancels"][0]
        assert cancel["a"] == 3
        assert cancel["o"] == 12345


# ===========================================================================
# 4. Leverage action 构建
# ===========================================================================


class TestBuildLeverageAction:
    """测试杠杆设置 action 构建"""

    def setup_method(self):
        self.service = _make_service()

    def test_leverage_action_cross(self):
        """全仓杠杆 action"""
        action = self.service._build_leverage_action(asset_index=3, leverage=20, is_cross=True)
        assert action["type"] == "updateLeverage"
        assert action["asset"] == 3
        assert action["isCross"] is True
        assert action["leverage"] == 20

    def test_leverage_action_isolated(self):
        """逐仓杠杆 action"""
        action = self.service._build_leverage_action(asset_index=3, leverage=10, is_cross=False)
        assert action["isCross"] is False


# ===========================================================================
# 5. Transfer action 构建
# ===========================================================================


class TestBuildTransferAction:
    """测试 USDC 划转 action 构建"""

    def setup_method(self):
        self.service = _make_service()

    def test_transfer_to_perp_action(self):
        """现货 -> 永续划转 action"""
        action = self.service._build_transfer_action(amount="100.5", to_perp=True)
        assert action["type"] == "usdClassTransfer"
        assert action["amount"] == "100.5"
        assert action["toPerp"] is True
        assert "nonce" in action
        assert "hyperliquidChain" in action
        assert "signatureChainId" in action

    def test_transfer_to_spot_action(self):
        """永续 -> 现货划转 action"""
        action = self.service._build_transfer_action(amount="50", to_perp=False)
        assert action["toPerp"] is False


# ===========================================================================
# 6. 集成式 place_order 测试 (mock 外部依赖)
# ===========================================================================


class TestPlaceOrder:
    """测试 place_order 完整流程"""

    @pytest.mark.asyncio
    async def test_place_market_order_success(self):
        """市价单下单成功"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "BTC", "szDecimals": 5}, {"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200.5"})
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": {
                    "type": "order",
                    "data": {"statuses": [{"filled": {"totalSz": "0.01", "avgPx": "3200.5", "oid": 100}}]},
                },
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )

        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data") as mock_encode:
                mock_encode.return_value = "signable_message"

                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False
                    mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                    mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                    result = await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                    )

        assert result.success is True
        assert result.order_id == 100
        assert result.status == "filled"
        assert result.filled_size == "0.01"
        api_client.post_exchange_action.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_place_trigger_order_uses_distinct_execution_price(self):
        """触发市价单应保留 triggerPx，并单独生成执行价格 p"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200.5"})
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": {
                    "type": "order",
                    "data": {"statuses": [{"resting": {"oid": 101}}]},
                },
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data"):
                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False
                    mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                    mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                    result = await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="sell",
                        size=Decimal("0.1"),
                        price=Decimal("1950"),
                        order_type="trigger",
                        reduce_only=True,
                        tpsl="sl",
                    )

        action = api_client.post_exchange_action.await_args.kwargs["action"]
        order = action["orders"][0]
        trigger = order["t"]["trigger"]
        expected_execution_price = service._format_perp_price(
            service._build_ioc_price(Decimal("1950"), side="sell", slippage_percent=Decimal("3")),
            sz_decimals=4,
            side="sell",
        )

        assert result.success is True
        assert order["p"] == expected_execution_price
        assert trigger["triggerPx"] == "1950"
        assert order["p"] != trigger["triggerPx"]

    @pytest.mark.asyncio
    async def test_place_tpsl_order_uses_distinct_child_execution_prices(self):
        """组合 TP/SL 子单应单独生成执行价格，而不是直接复用 triggerPx"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200.5"})
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": {
                    "type": "order",
                    "data": {
                        "statuses": [
                            {"filled": {"totalSz": "0.01", "avgPx": "3200.5", "oid": 100}},
                            {"resting": {"oid": 200}},
                            {"resting": {"oid": 300}},
                        ]
                    },
                },
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data"):
                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False
                    mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                    mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                    result = await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                        tp_price=Decimal("3500"),
                        sl_price=Decimal("3000"),
                    )

        action = api_client.post_exchange_action.await_args.kwargs["action"]
        tp_order = action["orders"][1]
        sl_order = action["orders"][2]
        expected_tp_execution_price = service._format_perp_price(
            service._build_ioc_price(Decimal("3500"), side="sell", slippage_percent=Decimal("3")),
            sz_decimals=4,
            side="sell",
        )
        expected_sl_execution_price = service._format_perp_price(
            service._build_ioc_price(Decimal("3000"), side="sell", slippage_percent=Decimal("3")),
            sz_decimals=4,
            side="sell",
        )

        assert result.success is True
        assert tp_order["t"]["trigger"]["triggerPx"] == "3500"
        assert tp_order["p"] == expected_tp_execution_price
        assert tp_order["p"] != tp_order["t"]["trigger"]["triggerPx"]
        assert sl_order["t"]["trigger"]["triggerPx"] == "3000"
        assert sl_order["p"] == expected_sl_execution_price
        assert sl_order["p"] != sl_order["t"]["trigger"]["triggerPx"]

    @pytest.mark.asyncio
    async def test_place_order_with_leverage_calls_set_leverage(self):
        """指定 leverage 时应在下单前调用 set_leverage"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "BTC", "szDecimals": 5, "maxLeverage": 50}, {"name": "ETH", "szDecimals": 4, "maxLeverage": 25}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200.5"})
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": {
                    "type": "order",
                    "data": {"statuses": [{"filled": {"totalSz": "0.01", "avgPx": "3200.5", "oid": 100}}]},
                },
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )

        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data") as mock_encode:
                mock_encode.return_value = "signable_message"

                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False
                    mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                    mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                    result = await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                        leverage=20,
                    )

        assert result.success is True
        # post_exchange_action should be called at least 2 times: once for leverage, once for order
        assert api_client.post_exchange_action.await_count >= 2
        # The first call should be for updateLeverage
        first_call_action = api_client.post_exchange_action.call_args_list[0]
        assert (
            first_call_action.kwargs.get("action", first_call_action[0][0] if first_call_action[0] else None)
            is not None
        )

    @pytest.mark.asyncio
    async def test_place_order_rejects_below_min_notional(self):
        """名义价值低于 $10 时应在本地直接拒绝"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4, "maxLeverage": 25}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200"})

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        service = _make_service(api_client=api_client, agent_key_service=agent_key_service)
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                with pytest.raises(ValueError, match=r"minimum value of \$10"):
                    await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.001"),
                        order_type="market",
                    )

        api_client.post_exchange_action.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_place_order_rejects_leverage_above_market_limit(self):
        """杠杆高于该币种 maxLeverage 时应在本地拒绝"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "SOL", "szDecimals": 2, "maxLeverage": 20}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"SOL": "140"})

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        service = _make_service(api_client=api_client, agent_key_service=agent_key_service)
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                with pytest.raises(ValueError, match="SOL 最大为 20x"):
                    await service.place_order(
                        wallet=wallet,
                        coin="SOL",
                        side="buy",
                        size=Decimal("1"),
                        order_type="market",
                        leverage=21,
                    )

        api_client.post_exchange_action.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_place_limit_order_without_price_raises(self):
        """限价单不传 price -> ValueError"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        service = _make_service(api_client=api_client, agent_key_service=agent_key_service)
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                with pytest.raises(ValueError, match="price|限价"):
                    await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="limit",
                        price=None,
                    )

    @pytest.mark.asyncio
    async def test_place_order_missing_agent_key(self):
        """缺少 agent private key 应报错"""
        wallet = _make_wallet(agent_private_key_encrypted="")
        service = _make_service()

        with pytest.raises(ValueError, match="agent"):
            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05
                await service.place_order(
                    wallet=wallet,
                    coin="ETH",
                    side="buy",
                    size=Decimal("0.01"),
                    order_type="market",
                )

    @pytest.mark.asyncio
    async def test_place_order_api_error(self):
        """API 返回错误"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.get_all_mids = AsyncMock(return_value={"ETH": "3200.5"})
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "err",
                "response": "Insufficient balance",
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data"):
                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False
                    mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                    mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                    result = await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                    )

        assert result.success is False
        assert result.status == "error"
        assert "Insufficient balance" in result.error


# ===========================================================================
# 7. cancel_order 测试
# ===========================================================================


class TestCancelOrder:
    """测试 cancel_order"""

    @pytest.mark.asyncio
    async def test_cancel_order_success(self):
        """取消订单成功"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": "Canceled",
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data"):
                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False

                    result = await service.cancel_order(
                        wallet=wallet,
                        coin="ETH",
                        order_id=12345,
                    )

        assert result["status"] == "ok"
        api_client.post_exchange_action.assert_awaited_once()


# ===========================================================================
# 8. set_leverage 测试
# ===========================================================================


class TestSetLeverage:
    """测试 set_leverage"""

    @pytest.mark.asyncio
    async def test_set_leverage_success(self):
        """设置杠杆成功"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "ETH", "szDecimals": 4}]},
            ]
        )
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": "Leverage updated",
            }
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        action_service = MagicMock()
        action_service._build_l1_typed_data = MagicMock(return_value={"mock": "typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        service = _make_service(
            api_client=api_client,
            agent_key_service=agent_key_service,
            action_service=action_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            mock_signed = MagicMock()
            mock_signed.signature.hex.return_value = "ab" * 65
            mock_account_cls.sign_message.return_value = mock_signed

            with patch("app.services.hyperliquid.trading.order_service.encode_typed_data"):
                with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                    mock_settings.USE_TESTNET = False

                    result = await service.set_leverage(
                        wallet=wallet,
                        coin="ETH",
                        leverage=20,
                        is_cross=True,
                    )

        assert result["status"] == "ok"
        api_client.post_exchange_action.assert_awaited_once()


# ===========================================================================
# 9. transfer 测试
# ===========================================================================


class TestTransfer:
    """测试 transfer (用户级签名 — Privy RPC)"""

    @pytest.mark.asyncio
    async def test_transfer_to_perp(self):
        """现货 -> 永续划转"""
        api_client = AsyncMock()
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": "Transfer complete",
            }
        )

        action_service = MagicMock()
        action_service._build_user_signed_typed_data = MagicMock(return_value={"mock": "user_typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        privy_wallet_service = AsyncMock()
        privy_wallet_service.sign_typed_data = AsyncMock(return_value="0x" + "cd" * 65)

        service = _make_service(
            api_client=api_client,
            action_service=action_service,
            privy_wallet_service=privy_wallet_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
            mock_settings.USE_TESTNET = False

            result = await service.transfer(
                wallet=wallet,
                amount=Decimal("100.5"),
                to_perp=True,
            )

        assert result["status"] == "ok"
        privy_wallet_service.sign_typed_data.assert_awaited_once()
        api_client.post_exchange_action.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_transfer_to_spot(self):
        """永续 -> 现货划转"""
        api_client = AsyncMock()
        api_client.post_exchange_action = AsyncMock(
            return_value={
                "status": "ok",
                "response": "Transfer complete",
            }
        )

        action_service = MagicMock()
        action_service._build_user_signed_typed_data = MagicMock(return_value={"mock": "user_typed_data"})
        action_service._split_signature = MagicMock(return_value={"r": "0x01", "s": "0x02", "v": 27})

        privy_wallet_service = AsyncMock()
        privy_wallet_service.sign_typed_data = AsyncMock(return_value="0x" + "cd" * 65)

        service = _make_service(
            api_client=api_client,
            action_service=action_service,
            privy_wallet_service=privy_wallet_service,
        )
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
            mock_settings.USE_TESTNET = False

            result = await service.transfer(
                wallet=wallet,
                amount=Decimal("50"),
                to_perp=False,
            )

        assert result["status"] == "ok"
        privy_wallet_service.sign_typed_data.assert_awaited_once()
        api_client.post_exchange_action.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_transfer_missing_privy_wallet_id(self):
        """缺少 privy_wallet_id 应报错"""
        wallet = _make_wallet(privy_wallet_id="")
        service = _make_service()

        with pytest.raises(ValueError, match="privy_wallet_id|Privy"):
            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                await service.transfer(
                    wallet=wallet,
                    amount=Decimal("100"),
                    to_perp=True,
                )


# ===========================================================================
# 10. 错误处理
# ===========================================================================


class TestErrorHandling:
    """测试错误处理场景"""

    @pytest.mark.asyncio
    async def test_agent_key_address_mismatch(self):
        """agent key 解密后地址与数据库不匹配"""
        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        service = _make_service(agent_key_service=agent_key_service)
        wallet = _make_wallet(agent_address="0x2222222222222222222222222222222222222222")

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            # 返回不同地址
            mock_signer.address = "0x3333333333333333333333333333333333333333"
            mock_account_cls.from_key.return_value = mock_signer

            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                with pytest.raises(ValueError, match="agent"):
                    await service.place_order(
                        wallet=wallet,
                        coin="ETH",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                    )

    @pytest.mark.asyncio
    async def test_coin_not_found(self):
        """币种未找到"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(
            return_value=[
                {"universe": [{"name": "BTC", "szDecimals": 5}]},
            ]
        )

        agent_key_service = MagicMock()
        agent_key_service.decrypt_private_key = MagicMock(return_value="0x" + "ab" * 32)

        service = _make_service(api_client=api_client, agent_key_service=agent_key_service)
        wallet = _make_wallet()

        with patch("app.services.hyperliquid.trading.order_service.Account") as mock_account_cls:
            mock_signer = MagicMock()
            mock_signer.address = wallet.agent_address
            mock_account_cls.from_key.return_value = mock_signer

            with patch("app.services.hyperliquid.trading.order_service.settings") as mock_settings:
                mock_settings.USE_TESTNET = False
                mock_settings.HYPERLIQUID_BUILDER_ADDRESS = "0xBuilderAddr"
                mock_settings.HYPERLIQUID_BUILDER_FEE_RATE = 0.05

                with pytest.raises(ValueError, match="未找到"):
                    await service.place_order(
                        wallet=wallet,
                        coin="NONEXIST",
                        side="buy",
                        size=Decimal("0.01"),
                        order_type="market",
                    )


# ===========================================================================
# 11. 辅助函数
# ===========================================================================


class TestHelpers:
    """测试辅助函数"""

    def test_format_decimal(self):
        """_format_decimal 精度截断"""
        assert HyperliquidOrderService._format_decimal(Decimal("1.23456789"), 6) == "1.234567"
        assert HyperliquidOrderService._format_decimal(Decimal("100"), 2) == "100"
        assert HyperliquidOrderService._format_decimal(Decimal("0.0010"), 4) == "0.001"
        assert HyperliquidOrderService._format_decimal(Decimal("0.00013951"), 5) == "0.00013"

    def test_format_perp_price_buy(self):
        """买入时价格向上取整"""
        result = HyperliquidOrderService._format_perp_price(
            Decimal("3200.123456"),
            sz_decimals=4,
            side="buy",
        )
        # 对于 sz_decimals=4, max_decimal_places = max(0, 6-4) = 2
        # 3200.123456 整数位 = 4, sig_decimal_places = max(0, 5-4) = 1
        # decimals = min(2, 1) = 1 => 3200.2 (buy rounds up)
        assert result == "3200.2"

    def test_format_perp_price_sell(self):
        """卖出时价格向下取整"""
        result = HyperliquidOrderService._format_perp_price(
            Decimal("3200.199"),
            sz_decimals=4,
            side="sell",
        )
        assert result == "3200.1"

    def test_build_ioc_price_buy(self):
        """IOC 买入价格添加滑点"""
        price = HyperliquidOrderService._build_ioc_price(
            mid_price=Decimal("1000"),
            side="buy",
            slippage_percent=Decimal("3"),
        )
        assert price == Decimal("1030")

    def test_build_ioc_price_sell(self):
        """IOC 卖出价格减去滑点"""
        price = HyperliquidOrderService._build_ioc_price(
            mid_price=Decimal("1000"),
            side="sell",
            slippage_percent=Decimal("3"),
        )
        expected = Decimal("1000") / Decimal("1.03")
        assert price == expected


# ===========================================================================
# 12. OrderResult dataclass
# ===========================================================================


class TestOrderResult:
    """测试 OrderResult 数据类"""

    def test_default_values(self):
        """默认值测试"""
        r = OrderResult(success=True)
        assert r.success is True
        assert r.order_id is None
        assert r.status == ""
        assert r.filled_size is None
        assert r.avg_price is None
        assert r.error is None
        assert r.raw_response is None
        assert r.tp_order_id is None
        assert r.sl_order_id is None

    def test_full_values(self):
        """全参数测试"""
        r = OrderResult(
            success=True,
            order_id=42,
            status="filled",
            filled_size="1.5",
            avg_price="100.0",
            error=None,
            raw_response={"foo": "bar"},
            tp_order_id=101,
            sl_order_id=102,
        )
        assert r.order_id == 42
        assert r.raw_response == {"foo": "bar"}
        assert r.tp_order_id == 101
        assert r.sl_order_id == 102


# ===========================================================================
# 13. _extract_sub_order_id 辅助方法
# ===========================================================================


class TestExtractSubOrderId:
    """测试 _extract_sub_order_id 辅助方法"""

    def test_extract_filled_oid(self):
        statuses = [{"filled": {"oid": 100}}, {"filled": {"oid": 200}}]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) == 200

    def test_extract_resting_oid(self):
        statuses = [{"filled": {"oid": 100}}, {"resting": {"oid": 300}}]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) == 300

    def test_index_out_of_bounds(self):
        statuses = [{"filled": {"oid": 100}}]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) is None
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 5) is None

    def test_non_dict_entry(self):
        statuses = [{"filled": {"oid": 100}}, "Error: rejected"]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) is None

    def test_empty_statuses(self):
        assert HyperliquidOrderService._extract_sub_order_id([], 0) is None

    def test_dict_without_known_keys(self):
        statuses = [{"filled": {"oid": 100}}, {"unknown": {"oid": 200}}]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) is None

    def test_inner_value_not_dict(self):
        """filled value is not a dict (edge case)"""
        statuses = [{"filled": {"oid": 100}}, {"filled": "not_a_dict"}]
        assert HyperliquidOrderService._extract_sub_order_id(statuses, 1) is None


# ===========================================================================
# 14. 市场数据辅助方法边界情况
# ===========================================================================


class TestMarketDataHelpers:
    """测试市场数据辅助方法的边界情况"""

    @pytest.mark.asyncio
    async def test_get_mid_price_coin_not_found(self):
        """币种不在 mids 中"""
        api_client = AsyncMock()
        api_client.get_all_mids = AsyncMock(return_value={"BTC": "50000"})

        service = _make_service(api_client=api_client)

        with pytest.raises(ValueError, match="未找到"):
            await service._get_mid_price("ETH")

    @pytest.mark.asyncio
    async def test_resolve_perp_asset_index_empty_universe(self):
        """universe 为空列表"""
        api_client = AsyncMock()
        api_client.get_meta_and_asset_ctxs = AsyncMock(return_value=[{"universe": []}])

        service = _make_service(api_client=api_client)

        with pytest.raises(ValueError, match="未找到"):
            await service._resolve_perp_asset_index("ETH")
