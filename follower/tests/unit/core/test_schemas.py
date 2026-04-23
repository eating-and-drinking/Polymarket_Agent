"""Schemas 模块测试"""

import pytest
from pydantic import ValidationError


class TestKolAccount:
    """KolAccount 模型测试"""

    def test_kol_account_hyperliquid(self):
        """测试 Hyperliquid KOL 账号"""
        from backend.follower.schemas.kol import KolAccount

        account = KolAccount(id=1, platform="hyperliquid", kol_address="0x1234567890abcdef", is_active=True)

        assert account.id == 1
        assert account.platform == "hyperliquid"
        assert account.kol_address == "0x1234567890abcdef"
        assert account.api_key is None
        assert account.api_secret is None
        assert account.is_active is True

    def test_kol_account_binance(self):
        """测试 Binance KOL 账号"""
        from backend.follower.schemas.kol import KolAccount

        account = KolAccount(
            id=2, platform="binance", api_key="test_api_key", api_secret="test_api_secret", is_active=True
        )

        assert account.id == 2
        assert account.platform == "binance"
        assert account.kol_address is None
        assert account.api_key == "test_api_key"
        assert account.api_secret == "test_api_secret"

    def test_kol_account_defaults(self):
        """测试默认值"""
        from backend.follower.schemas.kol import KolAccount

        account = KolAccount(id=3, platform="hyperliquid", kol_address="0xabcdef")

        assert account.is_active is True
        assert account.api_key is None
        assert account.api_secret is None

    def test_kol_account_missing_required(self):
        """测试缺少必填字段"""
        from backend.follower.schemas.kol import KolAccount

        with pytest.raises(ValidationError):
            KolAccount(platform="hyperliquid")  # type: ignore

        with pytest.raises(ValidationError):
            KolAccount(id=1)  # type: ignore


class TestKolTradeEvent:
    """KolTradeEvent 模型测试"""

    def test_kol_trade_event_hyperliquid(self):
        """测试 Hyperliquid 交易事件"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x1234567890abcdef",
            coin="BTC",
            side="B",
            sz="0.5",
            px="50000.0",
            value="25000.0",
            tid=123456,
            hash="0xabcdef123456",
            time=1711545600000,
        )

        assert event.type == "kol_trade"
        assert event.platform == "hyperliquid"
        assert event.kol_id == 1
        assert event.wallet == "0x1234567890abcdef"
        assert event.coin == "BTC"
        assert event.side == "B"
        assert event.sz == "0.5"
        assert event.px == "50000.0"
        assert event.value == "25000.0"
        assert event.tid == 123456

    def test_kol_trade_event_binance(self):
        """测试 Binance 交易事件"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="binance",
            kol_id=2,
            wallet="",
            coin="ETH",
            side="A",
            sz="1.0",
            px="3000.0",
            value="3000.0",
            tid=789,
            hash="bn_789",
            time=1711545600000,
        )

        assert event.platform == "binance"
        assert event.side == "A"

    def test_kol_trade_event_defaults(self):
        """测试默认值"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x123",
            coin="BTC",
            side="B",
            sz="1.0",
            px="50000.0",
            value="50000.0",
            tid=1,
            hash="hash",
            time=1234567890,
        )

        assert event.type == "kol_trade"
        assert event.kol_id == 1

    def test_kol_trade_event_sell_side(self):
        """测试卖出方向"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x123",
            coin="BTC",
            side="A",
            sz="0.1",
            px="50000.0",
            value="5000.0",
            tid=1,
            hash="hash",
            time=1234567890,
        )

        assert event.side == "A"

    def test_kol_trade_event_serialization(self):
        """测试序列化"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x123",
            coin="BTC",
            side="B",
            sz="1.0",
            px="50000.0",
            value="50000.0",
            tid=1,
            hash="hash",
            time=1234567890,
        )

        # 序列化为 dict
        data = event.model_dump()
        assert data["kol_id"] == 1
        assert data["coin"] == "BTC"

        # 反序列化
        from backend.follower.schemas.kol import KolTradeEvent

        event2 = KolTradeEvent(**data)
        assert event2.kol_id == event.kol_id
        assert event2.coin == event.coin

    def test_kol_trade_event_json(self):
        """测试 JSON 序列化"""
        from backend.follower.schemas.kol import KolTradeEvent

        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x123",
            coin="BTC",
            side="B",
            sz="1.0",
            px="50000.0",
            value="50000.0",
            tid=1,
            hash="hash",
            time=1234567890,
        )

        json_str = event.model_dump_json()
        assert "BTC" in json_str
        assert "kol_trade" in json_str
