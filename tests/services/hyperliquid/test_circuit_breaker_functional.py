"""CircuitBreaker 功能测试

实际调用异步方法，验证熔断器的完整行为：
- record_failure: 失败记录与阈值触发
- _activate_circuit_breaker: 熔断激活与跟单暂停
- record_success: 成功重置
- is_open: 状态判断与半开探测
- reset: 手动重置
"""

import sys
import pytest
from unittest.mock import MagicMock, AsyncMock, patch, call
from datetime import datetime, timezone, timedelta

sys.path.insert(0, ".")

from app.services.hyperliquid.copy_trade.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerState,
    ErrorType,
)
from app.models.hyperliquid_models import CopyStatus, CopyPauseReason

# 统一的 redis_client patch 路径
REDIS_PATCH = "app.services.hyperliquid.copy_trade.circuit_breaker.redis_client"


@pytest.fixture
def cb():
    """创建阈值为 3 的熔断器"""
    return CircuitBreaker(failure_threshold=3)


@pytest.fixture
def mock_db():
    """模拟 AsyncSession"""
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.execute = AsyncMock()
    return db


def _make_redis_store():
    """创建一个基于 dict 的简易 Redis 模拟，支持 get/set/incr/delete/expire"""
    store = {}

    async def mock_get(key):
        return store.get(key)

    async def mock_set(key, value, ex=None, nx=False):
        if nx and key in store:
            return None  # nx=True 时键已存在返回 None
        store[key] = value
        return True

    async def mock_incr(key):
        val = int(store.get(key, 0)) + 1
        store[key] = str(val)
        return val

    async def mock_delete(*keys):
        for k in keys:
            store.pop(k, None)

    async def mock_expire(key, ttl):
        pass  # TTL 在测试中忽略

    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(side_effect=mock_get)
    mock_redis.set = AsyncMock(side_effect=mock_set)
    mock_redis.incr = AsyncMock(side_effect=mock_incr)
    mock_redis.delete = AsyncMock(side_effect=mock_delete)
    mock_redis.expire = AsyncMock(side_effect=mock_expire)

    return mock_redis, store


# ============================================================
# record_failure 测试
# ============================================================


class TestRecordFailure:
    """record_failure 功能测试"""

    @patch(REDIS_PATCH)
    async def test_non_circuit_breaker_error_does_not_increment(
        self, mock_redis, cb, mock_db
    ):
        """非熔断错误（如 INSUFFICIENT_MARGIN）不增加失败计数"""
        mock_redis.incr = AsyncMock(return_value=1)

        await cb.record_failure(1, ErrorType.INSUFFICIENT_MARGIN.value, mock_db)

        # incr 不应被调用，因为该错误类型不触发熔断
        mock_redis.incr.assert_not_called()

    @patch(REDIS_PATCH)
    async def test_demo_error_does_not_increment(self, mock_redis, cb, mock_db):
        """DEMO_ERROR 不增加失败计数"""
        mock_redis.incr = AsyncMock(return_value=1)

        await cb.record_failure(1, ErrorType.DEMO_ERROR.value, mock_db)

        mock_redis.incr.assert_not_called()

    @patch(REDIS_PATCH)
    async def test_circuit_breaker_error_increments_failure_count(
        self, mock_redis, cb, mock_db
    ):
        """ORDER_REJECTED 等熔断错误会增加失败计数"""
        mock_redis.incr = AsyncMock(return_value=1)
        mock_redis.expire = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.get = AsyncMock(return_value=None)  # 无状态 = CLOSED

        await cb.record_failure(1, ErrorType.ORDER_REJECTED.value, mock_db)

        # 验证 incr 被调用（增加失败计数）
        mock_redis.incr.assert_called_once()
        key_arg = mock_redis.incr.call_args[0][0]
        assert "failures" in key_arg

    @patch(REDIS_PATCH)
    async def test_reaching_threshold_activates_circuit_breaker(
        self, mock_redis, cb, mock_db
    ):
        """达到失败阈值时触发熔断激活"""
        # incr 返回 3，等于 failure_threshold
        mock_redis.incr = AsyncMock(return_value=3)
        mock_redis.expire = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.get = AsyncMock(return_value=None)  # CLOSED 状态

        # 模拟 db.execute 返回空的活跃配置列表
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        await cb.record_failure(1, ErrorType.ORDER_REJECTED.value, mock_db)

        # 验证 _activate_circuit_breaker 被调用：
        # 应该设置了 OPEN 状态
        set_calls = mock_redis.set.call_args_list
        state_calls = [
            c for c in set_calls if "state" in str(c) and "OPEN" in str(c)
        ]
        assert len(state_calls) > 0, "应该设置 OPEN 状态"

        # 验证 db.commit 被调用
        mock_db.commit.assert_awaited()

    @patch(REDIS_PATCH)
    async def test_half_open_failure_reverts_to_open(self, mock_redis, cb, mock_db):
        """HALF_OPEN 状态下失败应回退到 OPEN"""
        mock_redis.incr = AsyncMock(return_value=1)
        mock_redis.expire = AsyncMock()
        # 第一次 set 用于 last_failure，第二次 set 用于 last_error，
        # 第三次 set 用于 state=OPEN，第四次 set 用于 opened_at
        mock_redis.set = AsyncMock()
        # get 返回 HALF_OPEN 状态
        mock_redis.get = AsyncMock(return_value=CircuitBreakerState.HALF_OPEN.value)

        await cb.record_failure(1, ErrorType.UNKNOWN.value, mock_db)

        # 验证状态被设置回 OPEN
        set_calls = mock_redis.set.call_args_list
        state_set_calls = [
            c
            for c in set_calls
            if "state" in str(c.args[0]) if len(c.args) >= 2 and c.args[1] == CircuitBreakerState.OPEN.value
        ]
        assert len(state_set_calls) > 0, "HALF_OPEN 失败后应设回 OPEN"

        # _activate_circuit_breaker 不应被调用（因为 return 提前退出）
        mock_db.commit.assert_not_awaited()


# ============================================================
# _activate_circuit_breaker 测试
# ============================================================


class TestActivateCircuitBreaker:
    """_activate_circuit_breaker 功能测试"""

    @patch(REDIS_PATCH)
    async def test_sets_open_state_in_redis(self, mock_redis, cb, mock_db):
        """激活熔断器应在 Redis 中设置 OPEN 状态"""
        mock_redis.set = AsyncMock()

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        await cb._activate_circuit_breaker(1, mock_db)

        # 验证 state 被设为 OPEN
        set_calls = mock_redis.set.call_args_list
        state_call = [
            c
            for c in set_calls
            if c.args[0].endswith(":state") and c.args[1] == CircuitBreakerState.OPEN.value
        ]
        assert len(state_call) == 1, "应设置一次 OPEN 状态"

    @patch(REDIS_PATCH)
    async def test_queries_active_configs_and_pauses_them(
        self, mock_redis, cb, mock_db
    ):
        """激活熔断器应查询活跃配置并暂停"""
        mock_redis.set = AsyncMock()

        # 模拟两个活跃配置
        mock_config1 = MagicMock()
        mock_config1.id = 10
        mock_config1.status = CopyStatus.ACTIVE

        mock_config2 = MagicMock()
        mock_config2.id = 20
        mock_config2.status = CopyStatus.ACTIVE

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [
            mock_config1,
            mock_config2,
        ]
        mock_db.execute = AsyncMock(return_value=mock_result)

        await cb._activate_circuit_breaker(1, mock_db)

        # 验证 db.execute 被调用（查询活跃配置）
        mock_db.execute.assert_awaited_once()

        # 验证配置状态被修改为 PAUSED
        assert mock_config1.status == CopyStatus.PAUSED
        assert mock_config2.status == CopyStatus.PAUSED

        # 验证 stopped_at 被设置
        assert mock_config1.stopped_at is not None
        assert mock_config2.stopped_at is not None

        # 验证 db.commit 被调用
        mock_db.commit.assert_awaited_once()

    @patch(REDIS_PATCH)
    async def test_sets_pause_reason_for_each_config(self, mock_redis, cb, mock_db):
        """激活熔断器应为每个配置设置暂停原因"""
        mock_redis.set = AsyncMock()

        mock_config = MagicMock()
        mock_config.id = 42
        mock_config.status = CopyStatus.ACTIVE

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_config]
        mock_db.execute = AsyncMock(return_value=mock_result)

        await cb._activate_circuit_breaker(1, mock_db)

        # 验证为配置设置了暂停原因（Redis key 包含 config_id）
        set_calls = mock_redis.set.call_args_list
        pause_reason_calls = [
            c
            for c in set_calls
            if "pause_reason:42" in str(c.args[0])
        ]
        assert len(pause_reason_calls) == 1, "应为配置设置暂停原因"
        assert pause_reason_calls[0].args[1] == CopyPauseReason.CIRCUIT_BREAKER.value


# ============================================================
# record_success 测试
# ============================================================


class TestRecordSuccess:
    """record_success 功能测试"""

    @patch(REDIS_PATCH)
    async def test_resets_failure_count(self, mock_redis, cb):
        """成功后应重置失败计数"""
        mock_redis.get = AsyncMock(return_value="2")  # 之前有失败
        mock_redis.delete = AsyncMock()

        await cb.record_success(1)

        # 验证 failures key 被删除
        delete_calls = mock_redis.delete.call_args_list
        failures_deleted = any("failures" in str(c) for c in delete_calls)
        assert failures_deleted, "应删除 failures 计数"

    @patch(REDIS_PATCH)
    async def test_half_open_success_transitions_to_closed(self, mock_redis, cb):
        """HALF_OPEN 状态下成功应转为 CLOSED"""
        # get 按调用顺序返回: failures="1", state="HALF_OPEN"
        mock_redis.get = AsyncMock(
            side_effect=["1", CircuitBreakerState.HALF_OPEN.value]
        )
        mock_redis.delete = AsyncMock()
        mock_redis.set = AsyncMock()

        await cb.record_success(1)

        # 验证状态被设为 CLOSED
        set_calls = mock_redis.set.call_args_list
        closed_calls = [
            c
            for c in set_calls
            if c.args[1] == CircuitBreakerState.CLOSED.value
        ]
        assert len(closed_calls) == 1, "HALF_OPEN 成功后应设为 CLOSED"


# ============================================================
# is_open 测试
# ============================================================


class TestIsOpen:
    """is_open 功能测试"""

    @patch(REDIS_PATCH)
    async def test_returns_false_when_no_state(self, mock_redis, cb):
        """无状态时（CLOSED）返回 False"""
        mock_redis.get = AsyncMock(return_value=None)

        result = await cb.is_open(1)

        assert result is False

    @patch(REDIS_PATCH)
    async def test_returns_true_when_open_within_wait_period(self, mock_redis, cb):
        """OPEN 且在等待期内应返回 True"""
        # 模拟刚刚打开的熔断器
        now = datetime.now(timezone.utc)
        # get 按调用顺序: state=OPEN, failures="5", opened_at=now
        mock_redis.get = AsyncMock(
            side_effect=[
                CircuitBreakerState.OPEN.value,  # state
                "5",                              # failures
                now.isoformat(),                  # opened_at
            ]
        )

        result = await cb.is_open(1)

        assert result is True

    @patch(REDIS_PATCH)
    async def test_transitions_to_half_open_after_wait_period(self, mock_redis, cb):
        """等待期过后应转为 HALF_OPEN 并返回 False"""
        # 模拟 2 分钟前打开的熔断器（超过 60 秒等待期）
        past = datetime.now(timezone.utc) - timedelta(seconds=120)
        mock_redis.get = AsyncMock(
            side_effect=[
                CircuitBreakerState.OPEN.value,  # state
                "5",                              # failures
                past.isoformat(),                 # opened_at
            ]
        )
        mock_redis.set = AsyncMock()

        result = await cb.is_open(1)

        assert result is False

        # 验证状态被设为 HALF_OPEN
        set_calls = mock_redis.set.call_args_list
        half_open_calls = [
            c
            for c in set_calls
            if c.args[1] == CircuitBreakerState.HALF_OPEN.value
        ]
        assert len(half_open_calls) == 1, "应设为 HALF_OPEN"

    @patch(REDIS_PATCH)
    async def test_half_open_allows_one_probe_request(self, mock_redis, cb):
        """HALF_OPEN 状态允许一个探测请求通过"""
        mock_redis.get = AsyncMock(
            return_value=CircuitBreakerState.HALF_OPEN.value
        )
        # nx=True 时首次 set 返回 True（成功设置）
        mock_redis.set = AsyncMock(return_value=True)

        result = await cb.is_open(1)

        # 第一个请求应该被放行
        assert result is False

    @patch(REDIS_PATCH)
    async def test_half_open_blocks_subsequent_requests(self, mock_redis, cb):
        """HALF_OPEN 状态阻止后续请求"""
        mock_redis.get = AsyncMock(
            return_value=CircuitBreakerState.HALF_OPEN.value
        )
        # nx=True 时返回 None（键已存在，说明已有探测进行中）
        mock_redis.set = AsyncMock(return_value=None)

        result = await cb.is_open(1)

        # 后续请求应该被阻止
        assert result is True

    @patch(REDIS_PATCH)
    async def test_open_with_zero_failures_auto_recovers(self, mock_redis, cb):
        """OPEN 状态但失败计数为 0 时应自动恢复"""
        mock_redis.get = AsyncMock(
            side_effect=[
                CircuitBreakerState.OPEN.value,  # state
                None,                             # failures（已过期清零）
            ]
        )
        mock_redis.delete = AsyncMock()

        result = await cb.is_open(1)

        assert result is False

        # 验证清理了 state 和 opened_at
        delete_calls = mock_redis.delete.call_args_list
        assert len(delete_calls) >= 2, "应清理 state 和 opened_at"


# ============================================================
# reset 测试
# ============================================================


class TestReset:
    """reset 功能测试"""

    @patch(REDIS_PATCH)
    async def test_clears_all_redis_keys(self, mock_redis, cb, mock_db):
        """重置应清除所有 Redis 键"""
        mock_redis.get = AsyncMock(
            side_effect=["3", CircuitBreakerState.OPEN.value]
        )
        mock_redis.delete = AsyncMock()

        await cb.reset(1, mock_db)

        # 验证 5 个键被删除: failures, state, last_failure, last_error, opened_at
        delete_calls = mock_redis.delete.call_args_list
        deleted_keys = [str(c) for c in delete_calls]
        assert len(delete_calls) == 5, f"应删除 5 个键，实际删除 {len(delete_calls)} 个"

    @patch(REDIS_PATCH)
    async def test_noop_when_no_state_exists(self, mock_redis, cb, mock_db):
        """无熔断状态时是空操作"""
        mock_redis.get = AsyncMock(return_value=None)
        mock_redis.delete = AsyncMock()

        await cb.reset(1, mock_db)

        # 不应有任何 delete 调用
        mock_redis.delete.assert_not_called()


# ============================================================
# 集成场景测试（使用 dict-based Redis 模拟）
# ============================================================


class TestCircuitBreakerIntegration:
    """端到端集成场景测试（模拟 Redis 存储）"""

    @patch(REDIS_PATCH)
    async def test_full_lifecycle_closed_to_open_to_half_open_to_closed(
        self, mock_redis, mock_db
    ):
        """完整生命周期: CLOSED -> OPEN -> HALF_OPEN -> CLOSED"""
        redis_mock, store = _make_redis_store()
        # 将模拟的方法绑定到 patch 的对象
        mock_redis.get = redis_mock.get
        mock_redis.set = redis_mock.set
        mock_redis.incr = redis_mock.incr
        mock_redis.delete = redis_mock.delete
        mock_redis.expire = redis_mock.expire

        cb = CircuitBreaker(failure_threshold=2)

        # 模拟 db.execute 返回空配置列表
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        # 第一次失败：计数=1，不触发熔断
        await cb.record_failure(1, ErrorType.ORDER_REJECTED.value, mock_db)
        assert store.get("circuit_breaker:user:1:failures") == "1"

        # 第二次失败：计数=2，达到阈值，触发熔断
        await cb.record_failure(1, ErrorType.ORDER_REJECTED.value, mock_db)
        assert store.get("circuit_breaker:user:1:state") == CircuitBreakerState.OPEN.value

        # 验证 is_open 返回 True（刚打开，在等待期内）
        is_blocked = await cb.is_open(1)
        assert is_blocked is True

        # 模拟等待期过后：手动修改 opened_at 到过去
        past = datetime.now(timezone.utc) - timedelta(seconds=120)
        store["circuit_breaker:user:1:opened_at"] = past.isoformat()

        # is_open 应转为 HALF_OPEN 并返回 False
        is_blocked = await cb.is_open(1)
        assert is_blocked is False
        assert store.get("circuit_breaker:user:1:state") == CircuitBreakerState.HALF_OPEN.value

        # 成功后应转为 CLOSED
        await cb.record_success(1)
        assert store.get("circuit_breaker:user:1:state") == CircuitBreakerState.CLOSED.value


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
