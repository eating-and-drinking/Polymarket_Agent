"""币安用户数据监控服务单元测试"""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from app.services.binance.monitor_service import (
    UserConnectionState,
    BinanceEventType,
    BinanceMonitorError,
    ConnectionError,
    ListenKeyExpiredError,
    UserConnection,
    BinanceUserMonitor,
    get_binance_monitor,
)
from app.core.config import settings
from app.services.binance.monitor_errors import (
    BinanceMonitorErrorType,
    BinanceMonitorErrorCategory,
    get_error_category,
    should_stop_monitoring,
    parse_binance_error_code,
    get_user_message,
    parse_exception_error,
    BinanceErrorCode,
)


class TestUserConnectionState:
    """测试连接状态枚举"""

    def test_all_states_exist(self):
        """验证所有状态都存在"""
        assert UserConnectionState.DISCONNECTED.value == "disconnected"
        assert UserConnectionState.CONNECTING.value == "connecting"
        assert UserConnectionState.CONNECTED.value == "connected"
        assert UserConnectionState.RECONNECTING.value == "reconnecting"
        assert UserConnectionState.ERROR.value == "error"

    def test_state_count(self):
        """验证状态数量"""
        assert len(UserConnectionState) == 5


class TestBinanceEventType:
    """测试事件类型枚举"""

    def test_order_trade_update(self):
        assert BinanceEventType.ORDER_TRADE_UPDATE.value == "ORDER_TRADE_UPDATE"

    def test_account_update(self):
        assert BinanceEventType.ACCOUNT_UPDATE.value == "ACCOUNT_UPDATE"

    def test_listen_key_expired(self):
        assert BinanceEventType.LISTEN_KEY_EXPIRED.value == "listenKeyExpired"

    def test_margin_call(self):
        assert BinanceEventType.MARGIN_CALL.value == "MARGIN_CALL"

    def test_strategy_update(self):
        assert BinanceEventType.STRATEGY_UPDATE.value == "STRATEGY_UPDATE"

    def test_grid_update(self):
        assert BinanceEventType.GRID_UPDATE.value == "GRID_UPDATE"

    def test_algo_order_update(self):
        assert BinanceEventType.ALGO_ORDER_UPDATE.value == "ALGO_ORDER_UPDATE"


class TestExceptions:
    """测试异常类"""

    def test_binance_monitor_error(self):
        with pytest.raises(BinanceMonitorError):
            raise BinanceMonitorError("测试错误")

    def test_connection_error(self):
        with pytest.raises(ConnectionError):
            raise ConnectionError("连接失败")

    def test_listen_key_expired_error(self):
        with pytest.raises(ListenKeyExpiredError):
            raise ListenKeyExpiredError("listenKey已过期")


class TestUserConnection:
    """测试 UserConnection 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.callback_count = 0
        self.last_event = None

        def mock_callback(event):
            self.callback_count += 1
            self.last_event = event

        self.mock_callback = mock_callback
        self.user_id = "test_user_001"
        self.api_key = "test_api_key_12345"

    def test_initial_state(self):
        """测试初始状态"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        assert conn.user_id == self.user_id
        assert conn.api_key == self.api_key
        assert conn.state == UserConnectionState.DISCONNECTED
        assert conn.listen_key is None
        assert conn.websocket is None
        assert conn.is_connected is False
        assert conn._running is False

    def test_default_values(self):
        """测试默认值"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        assert conn.last_pong_time == 0
        assert conn.reconnect_index == 0
        assert conn.stats["events_received"] == 0
        assert conn.stats["reconnect_count"] == 0
        assert conn.stats["error_count"] == 0


    def test_ws_url_from_settings(self):
        """测试 WebSocket URL 从 settings 读取"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        # 测试生产网配置
        if not settings.BINANCE_MONITOR_TESTNET:
            assert conn.ws_url == settings.BINANCE_MONITOR_WS_URL
        assert conn.rest_url == settings.BINANCE_MONITOR_REST_URL

    def test_reconnect_delays_from_settings(self):
        """测试重连延迟配置从 settings 读取"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        expected_delays = [int(d) for d in settings.BINANCE_MONITOR_RECONNECT_DELAYS.split(",")]
        assert conn.reconnect_delays == expected_delays

    def test_heartbeat_config_from_settings(self):
        """测试心跳配置从 settings 读取"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        assert conn.heartbeat_interval == settings.BINANCE_MONITOR_HEARTBEAT_INTERVAL
        assert conn.pong_timeout == settings.BINANCE_MONITOR_PONG_TIMEOUT
        assert conn.listen_key_validity == settings.BINANCE_MONITOR_LISTENKEY_VALIDITY

    @pytest.mark.asyncio
    async def test_stop_when_not_running(self):
        """测试停止未运行的连接"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        # 不应该抛出异常
        await conn.stop()

        assert conn.state == UserConnectionState.DISCONNECTED
        assert conn._running is False

    @pytest.mark.asyncio
    async def test_handle_message_order_trade_update(self):
        """测试处理订单更新事件"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )
        conn._running = True
        conn.state = UserConnectionState.CONNECTED

        event = {
            "e": "ORDER_TRADE_UPDATE",
            "E": 1736996475556,
            "s": "BTCUSDT",
            "c": "test_order_123",
            "i": 123456789,
            "S": "BUY",
            "o": {
                "s": "BTCUSDT",
                "i": 123456789,
                "S": "BUY",
                "o": "LIMIT",
                "x": "TRADE",
                "X": "FILLED",
                "q": "1.0000",
                "p": "50000.00",
                "ap": "50000.00",
                "l": "1.0000",
                "L": "50000.00",
                "T": 1736996475556
            },
            "x": "TRADE",
            "X": "FILLED",
            "q": "1.0000",
            "p": "50000.00"
        }

        await conn._handle_message(event)

        assert self.callback_count == 1
        assert self.last_event["_user_id"] == self.user_id
        assert self.last_event["e"] == "ORDER_TRADE_UPDATE"
        assert self.last_event["s"] == "BTCUSDT"

    @pytest.mark.asyncio
    async def test_handle_message_account_update(self):
        """测试处理账户更新事件"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )
        conn._running = True
        conn.state = UserConnectionState.CONNECTED

        event = {
            "e": "ACCOUNT_UPDATE",
            "E": 1736996475556,
            "a": {
                "m": "DEPOSIT",
                "B": [{"a": "USDT", "wb": "10000"}],
                "P": []
            }
        }

        await conn._handle_message(event)

        assert self.callback_count == 1
        assert self.last_event["e"] == "ACCOUNT_UPDATE"

    @pytest.mark.asyncio
    async def test_handle_message_ping(self):
        """测试处理 ping 事件"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )
        conn._running = True
        conn.state = UserConnectionState.CONNECTED
        conn.websocket = AsyncMock()
        conn.last_pong_time = 0

        event = {"e": "ping", "E": 1736996475556}

        await conn._handle_message(event)

        assert conn.last_pong_time > 0
        assert self.callback_count == 0  # ping 不应该触发回调

    @pytest.mark.asyncio
    async def test_handle_message_listen_key_expired(self):
        """测试处理 listenKey 过期事件"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )
        conn._running = True
        conn.state = UserConnectionState.CONNECTED
        conn.listen_key = "test_listen_key_12345"

        event = {
            "e": "listenKeyExpired",
            "E": 1736996475556,
            "listenKey": "test_listen_key_12345"
        }

        with pytest.raises(ListenKeyExpiredError):
            await conn._handle_message(event)

        assert conn.listen_key is None

    def test_event_callback_invocation(self):
        """测试事件回调调用"""
        callback_events = []

        def track_callback(event):
            callback_events.append(event)

        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=track_callback
        )

        test_event = {"e": "TEST_EVENT", "data": "test"}
        conn.event_callback(test_event)

        assert len(callback_events) == 1
        assert callback_events[0]["e"] == "TEST_EVENT"


class TestBinanceUserMonitor:
    """测试 BinanceUserMonitor 类"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.monitor = BinanceUserMonitor()

    def test_initial_state(self):
        """测试初始状态"""
        assert self.monitor._running is False
        assert len(self.monitor._connections) == 0
        assert len(self.monitor._callbacks) == 0
        assert self.monitor._queue is None

    def test_add_callback(self):
        """测试添加回调"""
        def callback1(event):
            pass

        def callback2(event):
            pass

        self.monitor.add_callback(callback1)
        self.monitor.add_callback(callback2)

        assert len(self.monitor._callbacks) == 2
        assert callback1 in self.monitor._callbacks
        assert callback2 in self.monitor._callbacks

    def test_add_duplicate_callback(self):
        """测试添加重复回调"""
        def callback(event):
            pass

        self.monitor.add_callback(callback)
        self.monitor.add_callback(callback)

        assert len(self.monitor._callbacks) == 1

    def test_remove_callback(self):
        """测试移除回调"""
        def callback(event):
            pass

        self.monitor.add_callback(callback)
        self.monitor.remove_callback(callback)

        assert len(self.monitor._callbacks) == 0

    def test_remove_nonexistent_callback(self):
        """测试移除不存在的回调"""
        def callback(event):
            pass

        # 不应该抛出异常
        self.monitor.remove_callback(callback)

        assert len(self.monitor._callbacks) == 0

    def test_get_all_stats_initial(self):
        """测试初始统计信息"""
        stats = self.monitor.get_all_stats()

        assert stats["running"] is False
        assert stats["user_count"] == 0
        assert stats["callback_count"] == 0
        assert stats["queue_size"] == 0
        assert len(stats["users"]) == 0

    @pytest.mark.asyncio
    async def test_add_user(self):
        """测试添加用户"""
        with patch('app.services.binance.monitor_service.UserConnection') as MockConnection:
            mock_conn = AsyncMock()
            MockConnection.return_value = mock_conn

            # 设置运行状态
            self.monitor._running = True

            await self.monitor.add_user("user_001", "api_key_123")

            assert "user_001" in self.monitor._connections
            mock_conn.start.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_duplicate_user(self):
        """测试添加重复用户"""
        with patch('app.services.binance.monitor_service.UserConnection') as MockConnection:
            mock_conn = AsyncMock()
            MockConnection.return_value = mock_conn

            self.monitor._running = True

            # 第一次添加
            await self.monitor.add_user("user_001", "api_key_123")
            # 第二次添加（同用户）
            await self.monitor.add_user("user_001", "api_key_456")

            # 应该先移除再添加，所以 start 被调用 2 次
            assert MockConnection.call_count == 2

    @pytest.mark.asyncio
    async def test_remove_user(self):
        """测试移除用户"""
        with patch('app.services.binance.monitor_service.UserConnection') as MockConnection:
            mock_conn = AsyncMock()
            MockConnection.return_value = mock_conn

            self.monitor._running = True

            await self.monitor.add_user("user_001", "api_key_123")
            await self.monitor.remove_user("user_001")

            assert "user_001" not in self.monitor._connections
            mock_conn.stop.assert_called_once()

    @pytest.mark.asyncio
    async def test_remove_nonexistent_user(self):
        """测试移除不存在的用户"""
        # 不应该抛出异常
        await self.monitor.remove_user("nonexistent_user")

    @pytest.mark.asyncio
    async def test_close(self):
        """测试关闭服务"""
        with patch('app.services.binance.monitor_service.UserConnection') as MockConnection:
            mock_conn = AsyncMock()
            MockConnection.return_value = mock_conn

            self.monitor._running = True

            await self.monitor.add_user("user_001", "api_key_123")
            await self.monitor.close()

            assert self.monitor._running is False
            assert len(self.monitor._connections) == 0
            mock_conn.stop.assert_called()


class TestSingleton:
    """测试单例模式"""

    def test_get_binance_monitor(self):
        """测试获取单例"""
        # 注意：由于是全局单例，需要在测试中处理
        # 这里只测试函数能正常调用
        monitor = get_binance_monitor()
        assert monitor is not None
        assert isinstance(monitor, BinanceUserMonitor)


class TestEventParsing:
    """测试事件解析逻辑"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.events_received = []

        def capture_event(event):
            self.events_received.append(event)

        self.capture_event = capture_event

    def test_order_trade_event_fields(self):
        """测试订单交易事件字段"""
        event = {
            "e": "ORDER_TRADE_UPDATE",
            "E": 1736996475556,
            "T": 1736996475550,
            "s": "BTCUSDT",
            "c": "client_order_id",
            "i": 123456789,
            "S": "BUY",
            "o": "LIMIT",
            "x": "TRADE",
            "X": "FILLED",
            "q": "1.0000",
            "p": "50000.00",
            "l": "1.0000",
            "z": "1.0000",
            "L": "50000.00",
            "m": False,
            "rp": "0.00"
        }

        assert event["e"] == "ORDER_TRADE_UPDATE"
        assert event["s"] == "BTCUSDT"
        assert event["S"] == "BUY"
        assert event["x"] == "TRADE"
        assert event["m"] is False  # 挂单成交

    def test_account_update_event_fields(self):
        """测试账户更新事件字段"""
        event = {
            "e": "ACCOUNT_UPDATE",
            "E": 1736996475556,
            "T": 1736996475550,
            "a": {
                "m": "DEPOSIT",
                "B": [
                    {"a": "USDT", "wb": "10000.00", "cw": "9500.00", "bc": "500.00"}
                ],
                "P": [
                    {
                        "s": "BTCUSDT",
                        "pa": "1.0000",
                        "ep": "45000.00",
                        "bep": "45000.00",
                        "cr": "0.00",
                        "up": "5000.00",
                        "mt": "crossed",
                        "iw": "0.00",
                        "ps": "LONG"
                    }
                ]
            }
        }

        assert event["e"] == "ACCOUNT_UPDATE"
        assert event["a"]["m"] == "DEPOSIT"
        assert len(event["a"]["B"]) == 1
        assert len(event["a"]["P"]) == 1
        assert event["a"]["P"][0]["ps"] == "LONG"

    def test_listen_key_expired_event(self):
        """测试 listenKey 过期事件"""
        event = {
            "e": "listenKeyExpired",
            "E": 1736996475556,
            "listenKey": "xs0mRXdAKlIPDRFrlPcw0qI41Eh3ixNntmymGyhrhgqo7L6FuLaWArTD7RLP"
        }

        assert event["e"] == "listenKeyExpired"
        assert "listenKey" in event


class TestConnectionConfig:
    """测试连接配置"""

    def test_connection_urls_from_settings(self):
        """测试连接 URL 从 settings 读取"""
        # 测试生产网配置
        assert settings.BINANCE_MONITOR_WS_URL == "wss://fstream.binance.com/ws"
        assert settings.BINANCE_MONITOR_WS_TESTNET_URL == "wss://fstream.binancefuture.com/ws"
        assert settings.BINANCE_MONITOR_REST_URL == "https://fapi.binance.com"

    def test_request_headers(self):
        """测试请求头配置"""
        api_key = "test_api_key_12345"
        headers = {"X-MBX-APIKEY": api_key}
        assert headers["X-MBX-APIKEY"] == api_key


class TestKOLAccountManagement:
    """测试 KOL 账户管理功能"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.monitor = BinanceUserMonitor()

    def test_initial_kol_account_ids(self):
        """测试初始 KOL 账户 ID 集合为空"""
        assert len(self.monitor._kol_account_ids) == 0

    def test_get_kol_account_ids_empty(self):
        """测试获取空的 KOL 账户 ID 列表"""
        ids = self.monitor.get_kol_account_ids()
        assert len(ids) == 0

    def test_get_kol_account_ids_after_add(self):
        """测试添加后获取 KOL 账户 ID"""
        # 直接操作内部状态模拟添加
        self.monitor._kol_account_ids.add(1)
        self.monitor._kol_account_ids.add(2)

        ids = self.monitor.get_kol_account_ids()
        assert len(ids) == 2
        assert 1 in ids
        assert 2 in ids

    def test_get_kol_account_ids_returns_copy(self):
        """测试返回的是副本，修改不影响原集合"""
        self.monitor._kol_account_ids.add(1)
        ids = self.monitor.get_kol_account_ids()
        ids.add(999)  # 修改副本

        # 原集合不应受影响
        assert 999 not in self.monitor._kol_account_ids

    def test_stats_includes_kol_count(self):
        """测试统计信息包含 KOL 账户数量"""
        self.monitor._kol_account_ids.add(1)
        self.monitor._kol_account_ids.add(2)

        stats = self.monitor.get_all_stats()
        assert "kol_account_count" in stats
        assert stats["kol_account_count"] == 2

    @pytest.mark.asyncio
    async def test_add_kol_account_nonexistent(self):
        """测试添加不存在的 KOL 账户"""
        with patch('app.services.binance.monitor_service.AsyncSessionLocal') as MockSession:
            mock_session = AsyncMock()
            MockSession.return_value.__aenter__.return_value = mock_session
            mock_session.execute.return_value.scalar_one_or_none = MagicMock(return_value=None)

            # 不应该抛出异常
            await self.monitor.add_kol_account(999)

            # 验证未添加任何连接
            assert 999 not in self.monitor._kol_account_ids

    @pytest.mark.asyncio
    async def test_add_kol_account_inactive(self):
        """测试添加未激活的 KOL 账户"""
        mock_kol = MagicMock()
        mock_kol.id = 1
        mock_kol.is_active = False
        mock_kol.name = "Test Account"

        with patch('app.services.binance.monitor_service.AsyncSessionLocal') as MockSession:
            mock_session = AsyncMock()
            MockSession.return_value.__aenter__.return_value = mock_session
            mock_session.execute.return_value.scalar_one_or_none = MagicMock(return_value=mock_kol)

            await self.monitor.add_kol_account(1)

            assert 1 not in self.monitor._kol_account_ids

    @pytest.mark.asyncio
    async def test_add_kol_account_already_added(self):
        """测试添加已在监控中的 KOL 账户"""
        self.monitor._kol_account_ids.add(1)

        with patch('app.services.binance.monitor_service.AsyncSessionLocal') as MockSession:
            mock_session = AsyncMock()
            MockSession.return_value.__aenter__.return_value = mock_session

            # 不应抛出异常
            await self.monitor.add_kol_account(1)

    @pytest.mark.asyncio
    async def test_remove_kol_account_not_in_monitor(self):
        """测试移除不在监控中的 KOL 账户"""
        # 不应该抛出异常
        await self.monitor.remove_kol_account(999)

    @pytest.mark.asyncio
    async def test_load_kol_accounts_empty(self):
        """测试加载空的 KOL 账户列表"""
        with patch('app.services.binance.monitor_service.AsyncSessionLocal') as MockSession:
            mock_session = AsyncMock()
            MockSession.return_value.__aenter__.return_value = mock_session
            mock_session.execute.return_value.scalars.return_value.all = MagicMock(return_value=[])

            await self.monitor.load_kol_accounts_from_db()

            assert len(self.monitor._kol_account_ids) == 0

    @pytest.mark.asyncio
    async def test_load_kol_accounts_with_accounts(self):
        """测试加载 KOL 账户列表"""
        mock_kol = MagicMock()
        mock_kol.id = 1
        mock_kol.is_active = True
        mock_kol.is_testnet = False
        mock_kol.name = "Test KOL"
        mock_kol.api_key = "encrypted_key"
        mock_kol.account_type = "futures"

        # 创建 mock 的 execute 结果链
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_kol]

        with patch('app.services.binance.monitor_service.AsyncSessionLocal') as MockSession:
            mock_session = AsyncMock()
            MockSession.return_value.__aenter__.return_value = mock_session
            mock_session.execute.return_value = mock_result

            with patch('app.services.binance.monitor_service.encryption_service') as mock_enc:
                mock_enc.decrypt_if_needed.return_value = "decrypted_key"

                with patch.object(self.monitor, 'add_user', new_callable=AsyncMock) as mock_add_user:
                    await self.monitor.load_kol_accounts_from_db()

                    # 验证加密服务被调用
                    mock_enc.decrypt_if_needed.assert_called_once_with("encrypted_key")

                    # 验证 add_user 被调用（包含 kol_account_id、is_testnet 和 account_type）
                    mock_add_user.assert_called_once_with("kol_1", "decrypted_key", kol_account_id=1, is_testnet=False, account_type="futures")

                    # 验证 KOL 账户 ID 被添加
                    assert 1 in self.monitor._kol_account_ids


class TestMonitorErrors:
    """测试错误类型定义"""

    def test_error_type_categories(self):
        """测试错误类型分类"""
        # 可恢复错误
        assert get_error_category(BinanceMonitorErrorType.WEBSOCKET_CLOSED) == BinanceMonitorErrorCategory.RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.HEARTBEAT_TIMEOUT) == BinanceMonitorErrorCategory.RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.NETWORK_ERROR) == BinanceMonitorErrorCategory.RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.SERVER_ERROR) == BinanceMonitorErrorCategory.RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.TIMEOUT) == BinanceMonitorErrorCategory.RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.UNKNOWN) == BinanceMonitorErrorCategory.RECOVERABLE

        # 临时错误
        assert get_error_category(BinanceMonitorErrorType.RATE_LIMITED) == BinanceMonitorErrorCategory.TEMPORARY
        assert get_error_category(BinanceMonitorErrorType.INSUFFICIENT_BALANCE) == BinanceMonitorErrorCategory.TEMPORARY
        assert get_error_category(BinanceMonitorErrorType.COMPLIANCE_RESTRICTION) == BinanceMonitorErrorCategory.TEMPORARY

        # 不可恢复错误
        assert get_error_category(BinanceMonitorErrorType.INVALID_API_KEY) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.UNAUTHORIZED) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.BAD_API_KEY_FMT) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.API_KEY_LOCKED) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.ACCOUNT_INACTIVE) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION) == BinanceMonitorErrorCategory.NON_RECOVERABLE
        assert get_error_category(BinanceMonitorErrorType.NO_PLACE_ORDER_PERMISSION) == BinanceMonitorErrorCategory.NON_RECOVERABLE

    def test_should_stop_monitoring(self):
        """测试是否应该停止监控"""
        # 可恢复错误不应该停止
        assert should_stop_monitoring(BinanceMonitorErrorType.WEBSOCKET_CLOSED) is False
        assert should_stop_monitoring(BinanceMonitorErrorType.NETWORK_ERROR) is False
        assert should_stop_monitoring(BinanceMonitorErrorType.TIMEOUT) is False

        # 不可恢复错误应该停止
        assert should_stop_monitoring(BinanceMonitorErrorType.INVALID_API_KEY) is True
        assert should_stop_monitoring(BinanceMonitorErrorType.UNAUTHORIZED) is True
        assert should_stop_monitoring(BinanceMonitorErrorType.BAD_API_KEY_FMT) is True
        assert should_stop_monitoring(BinanceMonitorErrorType.API_KEY_LOCKED) is True
        assert should_stop_monitoring(BinanceMonitorErrorType.ACCOUNT_INACTIVE) is True
        assert should_stop_monitoring(BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION) is True

    def test_parse_binance_error_code(self):
        """测试币安错误码解析"""
        # API Key 错误
        assert parse_binance_error_code(-2014) == BinanceMonitorErrorType.BAD_API_KEY_FMT
        assert parse_binance_error_code(-2015) == BinanceMonitorErrorType.INVALID_API_KEY
        assert parse_binance_error_code(-2017) == BinanceMonitorErrorType.API_KEY_LOCKED

        # 账户状态错误
        assert parse_binance_error_code(-2018) == BinanceMonitorErrorType.INSUFFICIENT_BALANCE
        assert parse_binance_error_code(-2023) == BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION
        assert parse_binance_error_code(-4109) == BinanceMonitorErrorType.ACCOUNT_INACTIVE

        # 权限错误
        assert parse_binance_error_code(-1002) == BinanceMonitorErrorType.UNAUTHORIZED
        assert parse_binance_error_code(-4088) == BinanceMonitorErrorType.NO_PLACE_ORDER_PERMISSION

        # 限流错误
        assert parse_binance_error_code(-1003) == BinanceMonitorErrorType.RATE_LIMITED
        assert parse_binance_error_code(-4400) == BinanceMonitorErrorType.RATE_LIMITED

        # 网络错误
        assert parse_binance_error_code(-1001) == BinanceMonitorErrorType.NETWORK_ERROR
        assert parse_binance_error_code(-1007) == BinanceMonitorErrorType.TIMEOUT

    def test_get_user_message(self):
        """测试用户友好错误消息"""
        assert "API Key" in get_user_message(BinanceMonitorErrorType.INVALID_API_KEY)
        assert "API Key" in get_user_message(BinanceMonitorErrorType.BAD_API_KEY_FMT)
        assert "锁定" in get_user_message(BinanceMonitorErrorType.API_KEY_LOCKED)
        assert "权限" in get_user_message(BinanceMonitorErrorType.UNAUTHORIZED)
        assert "余额" in get_user_message(BinanceMonitorErrorType.INSUFFICIENT_BALANCE)
        assert "归档" in get_user_message(BinanceMonitorErrorType.ACCOUNT_INACTIVE)
        assert "强平" in get_user_message(BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION)

    def test_parse_exception_error(self):
        """测试异常解析"""
        # 网络错误
        assert parse_exception_error(Exception("connection refused")) == BinanceMonitorErrorType.NETWORK_ERROR
        assert parse_exception_error(Exception("connection timeout")) == BinanceMonitorErrorType.NETWORK_ERROR

        # 超时错误
        assert parse_exception_error(Exception("timeout error")) == BinanceMonitorErrorType.TIMEOUT
        assert parse_exception_error(Exception("timed out")) == BinanceMonitorErrorType.TIMEOUT

        # WebSocket 关闭
        assert parse_exception_error(Exception("connection closed")) == BinanceMonitorErrorType.WEBSOCKET_CLOSED

        # API Key 相关
        assert parse_exception_error(Exception("invalid api key")) == BinanceMonitorErrorType.INVALID_API_KEY
        assert parse_exception_error(Exception("api key format error")) == BinanceMonitorErrorType.BAD_API_KEY_FMT
        assert parse_exception_error(Exception("api key is locked")) == BinanceMonitorErrorType.API_KEY_LOCKED

        # 权限相关
        assert parse_exception_error(Exception("permission denied")) == BinanceMonitorErrorType.UNAUTHORIZED
        assert parse_exception_error(Exception("unauthorized access")) == BinanceMonitorErrorType.UNAUTHORIZED

        # 账户状态
        assert parse_exception_error(Exception("account frozen")) == BinanceMonitorErrorType.ACCOUNT_INACTIVE
        assert parse_exception_error(Exception("account in liquidation")) == BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION
        assert parse_exception_error(Exception("account archived")) == BinanceMonitorErrorType.ACCOUNT_INACTIVE


class TestUserConnectionErrorHandling:
    """测试 UserConnection 错误处理"""

    def setup_method(self):
        """每个测试前的初始化"""
        self.events = []

        def callback(event):
            self.events.append(event)

        self.mock_callback = callback
        self.user_id = "test_user_001"
        self.api_key = "test_api_key_12345"

    def test_get_error_type(self):
        """测试错误类型解析"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        error = Exception("invalid api key")
        error_type = conn._get_error_type(error)
        assert error_type == BinanceMonitorErrorType.INVALID_API_KEY

    def test_is_non_recoverable_error(self):
        """测试不可恢复错误判断"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        # 可恢复错误
        assert conn._is_non_recoverable_error(Exception("connection closed")) is False

        # 不可恢复错误
        assert conn._is_non_recoverable_error(Exception("invalid api key")) is True

    def test_stats_includes_error_type(self):
        """测试统计信息包含错误类型"""
        conn = UserConnection(
            user_id=self.user_id,
            api_key=self.api_key,
            event_callback=self.mock_callback
        )

        stats = conn.get_stats()
        assert "last_error_type" in stats
        assert stats["last_error_type"] is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
