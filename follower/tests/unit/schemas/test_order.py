"""schemas/order.py 模块测试"""

from backend.follower.schemas.order import OrderUpdateEvent, UserFillEvent, map_hl_side


class TestMapHlSide:
    """map_hl_side 函数测试"""

    def test_b_maps_to_buy(self):
        assert map_hl_side("B") == "Buy"

    def test_a_maps_to_sell(self):
        assert map_hl_side("A") == "Sell"

    def test_unknown_maps_to_sell(self):
        """非 'B' 的值都映射为 Sell"""
        assert map_hl_side("X") == "Sell"
        assert map_hl_side("") == "Sell"


class TestOrderUpdateEvent:
    """OrderUpdateEvent 模型测试"""

    def test_create_event(self):
        event = OrderUpdateEvent(
            wallet="0xabc123",
            oid=12345,
            coin="ETH",
            side="Buy",
            limit_px="3000.5",
            sz="0.5",
            orig_sz="1.0",
            status="open",
            status_timestamp=1711545600000,
        )
        assert event.type == "order_update"
        assert event.wallet == "0xabc123"
        assert event.oid == 12345
        assert event.coin == "ETH"

    def test_default_type(self):
        event = OrderUpdateEvent(
            wallet="0x1",
            oid=1,
            coin="BTC",
            side="Sell",
            limit_px="50000",
            sz="0",
            orig_sz="0.1",
            status="filled",
            status_timestamp=0,
        )
        assert event.type == "order_update"

    def test_model_dump(self):
        event = OrderUpdateEvent(
            wallet="0xabc",
            oid=99,
            coin="BTC",
            side="Buy",
            limit_px="50000",
            sz="0.1",
            orig_sz="0.5",
            status="canceled",
            status_timestamp=1000,
        )
        d = event.model_dump()
        assert d["oid"] == 99
        assert d["status"] == "canceled"
        assert d["type"] == "order_update"


class TestUserFillEvent:
    """UserFillEvent 模型测试"""

    def test_create_event(self):
        event = UserFillEvent(
            wallet="0xdef456",
            tid=100,
            oid=12345,
            coin="ETH",
            px="3000.5",
            sz="0.5",
            side="Buy",
            time=1711545600000,
            dir="Open Long",
            closed_pnl="0",
            hash="0xhash123",
            fee="0.5",
        )
        assert event.type == "user_fill"
        assert event.wallet == "0xdef456"
        assert event.tid == 100
        assert event.dir == "Open Long"

    def test_model_dump(self):
        event = UserFillEvent(
            wallet="0x1",
            tid=1,
            oid=2,
            coin="BTC",
            px="50000",
            sz="0.1",
            side="Sell",
            time=1000,
            dir="Close Long",
            closed_pnl="100.5",
            hash="0xh",
            fee="0.01",
        )
        d = event.model_dump()
        assert d["type"] == "user_fill"
        assert d["closed_pnl"] == "100.5"
        assert d["fee"] == "0.01"
