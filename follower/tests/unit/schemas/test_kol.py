"""Kol Schema 测试"""

from backend.follower.schemas.kol import KolAccount, KolTradeEvent


class TestKolAccount:
    """KolAccount 测试"""

    def test_create_hyperliquid_account(self):
        """测试创建 Hyperliquid 账户"""
        account = KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0x1234567890abcdef",
            is_active=True,
        )

        assert account.id == 1
        assert account.platform == "hyperliquid"
        assert account.kol_address == "0x1234567890abcdef"
        assert account.api_key is None
        assert account.api_secret is None
        assert account.is_active is True

    def test_create_binance_account(self):
        """测试创建 Binance 账户"""
        account = KolAccount(
            id=2,
            platform="binance",
            api_key="test_api_key",
            api_secret="test_api_secret",
            is_active=True,
        )

        assert account.id == 2
        assert account.platform == "binance"
        assert account.kol_address is None
        assert account.api_key == "test_api_key"
        assert account.api_secret == "test_api_secret"

    def test_create_inactive_account(self):
        """测试创建非活跃账户"""
        account = KolAccount(
            id=3,
            platform="hyperliquid",
            kol_address="0xabcdef",
            is_active=False,
        )

        assert account.is_active is False

    def test_default_values(self):
        """测试默认值"""
        account = KolAccount(id=1, platform="hyperliquid")

        assert account.api_key is None
        assert account.api_secret is None
        assert account.kol_address is None
        assert account.is_active is True

    def test_model_dump(self):
        """测试模型导出"""
        account = KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0x123",
        )

        data = account.model_dump()
        assert data["id"] == 1
        assert data["platform"] == "hyperliquid"
        assert data["kol_address"] == "0x123"

    def test_model_dump_json(self):
        """测试 JSON 导出"""
        account = KolAccount(
            id=1,
            platform="hyperliquid",
            kol_address="0x123",
        )

        json_str = account.model_dump_json()
        assert '"id":1' in json_str
        assert '"platform":"hyperliquid"' in json_str


class TestKolTradeEvent:
    """KolTradeEvent 测试"""

    def test_create_trade_event(self):
        """测试创建交易事件"""
        event = KolTradeEvent(
            platform="hyperliquid",
            kol_id=1,
            wallet="0x1234567890abcdef",
            coin="BTC",
            side="B",
            sz="0.5",
            px="50000.0",
            value="25000.0",
            tid=12345,
            hash="0xabc",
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
        assert event.tid == 12345
        assert event.hash == "0xabc"
        assert event.time == 1711545600000

    def test_sell_side(self):
        """测试卖出方向"""
        event = KolTradeEvent(
            platform="binance",
            kol_id=1,
            wallet="0x123",
            coin="ETH",
            side="A",  # Ask/Sell
            sz="1.0",
            px="3000.0",
            value="3000.0",
            tid=1,
            hash="0x1",
            time=1,
        )

        assert event.side == "A"

    def test_default_type(self):
        """测试默认类型"""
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
            hash="0x1",
            time=1,
        )

        assert event.type == "kol_trade"

    def test_model_dump(self):
        """测试模型导出"""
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
            hash="0x1",
            time=1711545600000,
        )

        data = event.model_dump()
        assert data["kol_id"] == 1
        assert data["coin"] == "BTC"
        assert data["side"] == "B"
        assert data["platform"] == "hyperliquid"

    def test_binance_source(self):
        """测试 Binance 来源"""
        event = KolTradeEvent(
            platform="binance",
            kol_id=2,
            wallet="",
            coin="ETH",
            side="B",
            sz="10.0",
            px="3000.0",
            value="30000.0",
            tid=999,
            hash="bn_999",
            time=1711545600000,
        )

        assert event.platform == "binance"
        assert event.wallet == ""  # Binance uses other identifier
