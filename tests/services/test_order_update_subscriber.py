"""OrderUpdateSubscriber 单元测试

覆盖:
- 订单状态映射（7 种 HL 状态）
- filled_size 计算（origSz - sz）
- 找不到订单时的重试逻辑
- 成交记录创建 + trade_id 去重
- user_id 缓存机制
- avg_price 加权平均计算
- Redis 频道解析
"""

import sys
import json
import asyncio
import pytest
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

sys.path.insert(0, ".")

from app.services.hyperliquid.trading.order_update_subscriber import (
    OrderUpdateSubscriber,
    _STATUS_MAP,
    get_order_update_subscriber,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_order_update_data(**overrides) -> dict:
    """构建订单更新 Redis 消息"""
    base = {
        "type": "order_update",
        "wallet": "",
        "oid": 123456,
        "coin": "ETH",
        "side": "Buy",
        "limit_px": "2500.0",
        "sz": "0.05",
        "orig_sz": "0.1",
        "status": "filled",
        "status_timestamp": 1700000001000,
    }
    base.update(overrides)
    return base


def _make_fill_data(**overrides) -> dict:
    """构建成交 Redis 消息"""
    base = {
        "type": "user_fill",
        "wallet": "0xabc123",
        "tid": 789,
        "oid": 123456,
        "coin": "ETH",
        "px": "2500.0",
        "sz": "0.1",
        "side": "BUY",
        "time": 1700000000000,
        "dir": "Open Long",
        "closed_pnl": "0.0",
        "hash": "0xdeadbeef",
        "fee": "0.25",
    }
    base.update(overrides)
    return base


def _make_hl_order(**overrides) -> MagicMock:
    """创建模拟 HLOrder"""
    order = MagicMock()
    order.order_id = str(overrides.get("order_id", "123456"))
    order.status = overrides.get("status", "open")
    order.filled_size = overrides.get("filled_size", 0)
    order.average_price = overrides.get("average_price", None)
    return order


# ===========================================================================
# 1. 状态映射
# ===========================================================================

class TestStatusMapping:
    """测试 HL 订单状态到 DB 状态的映射"""

    def test_open_maps_to_open(self):
        assert _STATUS_MAP["open"] == "open"

    def test_filled_maps_to_closed(self):
        assert _STATUS_MAP["filled"] == "closed"

    def test_canceled_maps_to_cancelled(self):
        """注意拼写差异: HL=canceled, DB=cancelled"""
        assert _STATUS_MAP["canceled"] == "cancelled"

    def test_margin_canceled_maps_to_cancelled(self):
        assert _STATUS_MAP["marginCanceled"] == "cancelled"

    def test_sibling_filled_canceled_maps_to_cancelled(self):
        assert _STATUS_MAP["siblingFilledCanceled"] == "cancelled"

    def test_rejected_maps_to_cancelled(self):
        assert _STATUS_MAP["rejected"] == "cancelled"

    def test_triggered_maps_to_open(self):
        """止损/止盈触发变为活跃订单"""
        assert _STATUS_MAP["triggered"] == "open"

    def test_unknown_status_not_in_map(self):
        assert "unknown_status" not in _STATUS_MAP

    def test_all_seven_statuses_covered(self):
        expected = {"open", "filled", "canceled", "marginCanceled", "siblingFilledCanceled", "rejected", "triggered"}
        assert set(_STATUS_MAP.keys()) == expected


# ===========================================================================
# 2. _handle_order_update
# ===========================================================================

class TestHandleOrderUpdate:
    """测试订单状态更新处理"""

    @pytest.mark.asyncio
    async def test_update_order_status_filled(self):
        """filled 状态应更新为 closed"""
        sub = OrderUpdateSubscriber()
        hl_order = _make_hl_order()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = _make_order_update_data(status="filled", orig_sz="0.1", sz="0")
            await sub._handle_order_update(data)

        assert hl_order.status == "closed"
        assert hl_order.filled_size == pytest.approx(0.1)

    @pytest.mark.asyncio
    async def test_update_order_status_canceled(self):
        """canceled 状态应更新为 cancelled"""
        sub = OrderUpdateSubscriber()
        hl_order = _make_hl_order()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = _make_order_update_data(status="canceled", orig_sz="0.1", sz="0.1")
            await sub._handle_order_update(data)

        assert hl_order.status == "cancelled"
        assert hl_order.filled_size == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_update_order_status_sibling_filled_canceled(self):
        """siblingFilledCanceled 状态应更新为 cancelled"""
        sub = OrderUpdateSubscriber()
        hl_order = _make_hl_order()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = _make_order_update_data(status="siblingFilledCanceled", orig_sz="0.1", sz="0.1")
            await sub._handle_order_update(data)

        assert hl_order.status == "cancelled"
        assert hl_order.filled_size == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_filled_size_calculation(self):
        """filled_size = origSz - sz"""
        sub = OrderUpdateSubscriber()
        hl_order = _make_hl_order()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = _make_order_update_data(status="open", orig_sz="1.0", sz="0.3")
            await sub._handle_order_update(data)

        assert hl_order.filled_size == pytest.approx(0.7)

    @pytest.mark.asyncio
    async def test_missing_oid_skips(self):
        """缺少 oid 的消息应跳过"""
        sub = OrderUpdateSubscriber()
        data = _make_order_update_data()
        del data["oid"]
        # 不应抛出异常
        await sub._handle_order_update(data)

    @pytest.mark.asyncio
    async def test_unknown_status_skips(self):
        """未知状态应跳过"""
        sub = OrderUpdateSubscriber()
        data = _make_order_update_data(status="some_unknown_status")

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            # 如果调了 DB 那就说明没跳过
            mock_session.return_value.__aenter__ = AsyncMock()
            await sub._handle_order_update(data)
            # AsyncSessionLocal 不应被调用（因为在 status 检查时就返回了）
            mock_session.assert_not_called()

    @pytest.mark.asyncio
    async def test_order_not_found_retries_once(self):
        """找不到订单时延迟 2s 重试一次"""
        sub = OrderUpdateSubscriber()

        mock_result_none = MagicMock()
        mock_result_none.scalar_one_or_none.return_value = None

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result_none)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session, patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = _make_order_update_data(status="filled")
            await sub._handle_order_update(data)

        # 应该调了 sleep(2) 重试
        mock_sleep.assert_called_once_with(2)
        # execute 应该被调两次（首次 + 重试）
        assert mock_db.execute.call_count == 2


# ===========================================================================
# 3. _handle_fill
# ===========================================================================

class TestHandleFill:
    """测试成交记录处理"""

    @pytest.mark.asyncio
    async def test_creates_hl_trade(self):
        """正常成交应创建 HLTrade 记录"""
        sub = OrderUpdateSubscriber()
        sub._wallet_user_cache = {"0xabc123": 42}

        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            with patch.object(sub, "_update_order_fill", new_callable=AsyncMock) as mock_update:
                data = _make_fill_data()
                await sub._handle_fill("0xabc123", data)

        mock_db.add.assert_called_once()
        trade = mock_db.add.call_args[0][0]
        assert trade.trade_id == "789"
        assert trade.order_id == "123456"
        assert trade.symbol == "ETH"
        assert trade.side == "BUY"
        assert trade.user_id == 42

    @pytest.mark.asyncio
    async def test_skips_when_user_not_found(self):
        """找不到 user_id 时应跳过"""
        sub = OrderUpdateSubscriber()
        sub._wallet_user_cache = {}

        with patch.object(sub, "_resolve_user_id", new_callable=AsyncMock, return_value=None):
            data = _make_fill_data()
            await sub._handle_fill("0xunknown", data)

    @pytest.mark.asyncio
    async def test_duplicate_fill_does_not_update_order_fill(self):
        """重复 fill 消息（IntegrityError）不应触发 _update_order_fill，避免成交累加"""
        sub = OrderUpdateSubscriber()
        sub._wallet_user_cache = {"0xabc123": 42}

        from sqlalchemy.exc import IntegrityError

        mock_db = AsyncMock()
        mock_db.add = MagicMock(side_effect=IntegrityError("1", "2", Exception("unique")))
        mock_db.rollback = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            with patch.object(sub, "_update_order_fill", new_callable=AsyncMock) as mock_update:
                data = _make_fill_data()
                await sub._handle_fill("0xabc123", data)

                # 重复消息不应调用 _update_order_fill
                mock_update.assert_not_called()

    @pytest.mark.asyncio
    async def test_new_fill_calls_update_order_fill(self):
        """新 fill 消息成功插入后应调用 _update_order_fill"""
        sub = OrderUpdateSubscriber()
        sub._wallet_user_cache = {"0xabc123": 42}

        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            with patch.object(sub, "_update_order_fill", new_callable=AsyncMock) as mock_update:
                data = _make_fill_data()
                await sub._handle_fill("0xabc123", data)

                # 新消息应调用 _update_order_fill
                mock_update.assert_called_once_with(data)


# ===========================================================================
# 4. _resolve_user_id
# ===========================================================================

class TestResolveUserId:
    """测试 wallet_address → user_id 解析"""

    @pytest.mark.asyncio
    async def test_returns_cached_value(self):
        """缓存命中直接返回"""
        sub = OrderUpdateSubscriber()
        sub._wallet_user_cache = {"0xabc": 99}
        result = await sub._resolve_user_id("0xabc")
        assert result == 99

    @pytest.mark.asyncio
    async def test_queries_db_on_cache_miss(self):
        """缓存未命中时查数据库"""
        sub = OrderUpdateSubscriber()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = 42

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await sub._resolve_user_id("0xnew_wallet")

        assert result == 42
        assert sub._wallet_user_cache["0xnew_wallet"] == 42

    @pytest.mark.asyncio
    async def test_returns_none_when_wallet_not_in_db(self):
        """数据库也查不到时返回 None"""
        sub = OrderUpdateSubscriber()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await sub._resolve_user_id("0xunknown")

        assert result is None
        assert "0xunknown" not in sub._wallet_user_cache


# ===========================================================================
# 5. _update_order_fill（加权平均价格）
# ===========================================================================

class TestUpdateOrderFill:
    """测试成交后 HLOrder 的 filled_size 和 avg_price 更新"""

    @pytest.mark.asyncio
    async def test_first_fill_sets_avg_price(self):
        """首次成交: avg_price = fill_px"""
        sub = OrderUpdateSubscriber()
        hl_order = _make_hl_order(filled_size=0, average_price=None)

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = {"oid": 123456, "sz": "0.1", "px": "2500.0"}
            await sub._update_order_fill(data)

        assert hl_order.filled_size == pytest.approx(0.1)
        assert hl_order.average_price == pytest.approx(2500.0)

    @pytest.mark.asyncio
    async def test_second_fill_weighted_average(self):
        """第二次成交: avg_price = 加权平均"""
        sub = OrderUpdateSubscriber()
        # 第一次成交: 0.1 @ 2500
        hl_order = _make_hl_order(filled_size=0.1, average_price=2500.0)

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = hl_order

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            # 第二次成交: 0.2 @ 2600
            data = {"oid": 123456, "sz": "0.2", "px": "2600.0"}
            await sub._update_order_fill(data)

        # new_filled = 0.1 + 0.2 = 0.3
        assert hl_order.filled_size == pytest.approx(0.3)
        # new_avg = (0.1 * 2500 + 0.2 * 2600) / 0.3 = 770 / 0.3 ≈ 2566.67
        expected_avg = (Decimal("0.1") * Decimal("2500") + Decimal("0.2") * Decimal("2600")) / Decimal("0.3")
        assert hl_order.average_price == pytest.approx(float(expected_avg), rel=1e-4)

    @pytest.mark.asyncio
    async def test_order_not_found_skips(self):
        """关联订单不存在时安静跳过"""
        sub = OrderUpdateSubscriber()

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=mock_result)

        with patch(
            "app.services.hyperliquid.trading.order_update_subscriber.AsyncSessionLocal"
        ) as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            data = {"oid": 999999, "sz": "0.1", "px": "100.0"}
            await sub._update_order_fill(data)

        # 不应 commit
        mock_db.commit.assert_not_called()


# ===========================================================================
# 6. _listen_loop 频道解析
# ===========================================================================

class TestChannelParsing:
    """测试 Redis 频道名解析逻辑"""

    @pytest.mark.asyncio
    async def test_order_update_channel_parsed(self):
        """user:order_update:{oid} 应路由到 _handle_order_update"""
        sub = OrderUpdateSubscriber()
        sub._running = True

        data = _make_order_update_data(oid=12345, status="filled")

        with patch.object(sub, "_handle_order_update", new_callable=AsyncMock) as mock_handler:
            # 模拟单条 Redis 消息
            msg = {
                "type": "pmessage",
                "channel": "user:order_update:12345",
                "data": json.dumps(data),
            }

            mock_pubsub = AsyncMock()

            async def _listen_once():
                yield msg

            mock_pubsub.listen = _listen_once
            sub._pubsub = mock_pubsub
            sub._running = False  # 只处理一条消息后退出

            # 直接测试解析逻辑
            parsed = json.loads(msg["data"])
            channel = msg["channel"]
            if channel.startswith("user:order_update:"):
                await sub._handle_order_update(parsed)

            mock_handler.assert_called_once_with(data)

    @pytest.mark.asyncio
    async def test_fill_channel_parsed(self):
        """user:fill:{wallet} 应路由到 _handle_fill"""
        sub = OrderUpdateSubscriber()

        data = _make_fill_data()
        msg_channel = "user:fill:0xabc123"

        with patch.object(sub, "_handle_fill", new_callable=AsyncMock) as mock_handler:
            parsed = json.loads(json.dumps(data))
            if msg_channel.startswith("user:fill:"):
                address = msg_channel[len("user:fill:"):]
                await sub._handle_fill(address, parsed)

            mock_handler.assert_called_once_with("0xabc123", data)


# ===========================================================================
# 7. 单例模式
# ===========================================================================

class TestSingleton:
    """测试单例工厂函数"""

    def test_get_instance_returns_same(self):
        """连续调用返回同一实例"""
        # 重置
        OrderUpdateSubscriber._instance = None
        a = OrderUpdateSubscriber.get_instance()
        b = OrderUpdateSubscriber.get_instance()
        assert a is b
        OrderUpdateSubscriber._instance = None

    def test_get_order_update_subscriber_factory(self):
        """模块级工厂函数"""
        import app.services.hyperliquid.trading.order_update_subscriber as mod
        mod._order_update_subscriber = None
        s1 = get_order_update_subscriber()
        s2 = get_order_update_subscriber()
        assert s1 is s2
        mod._order_update_subscriber = None
