"""测试币安熔断器"""

import pytest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone

from app.services.binance.binance_circuit_breaker import (
    BinanceCircuitBreaker,
    BinanceCircuitBreakerErrorType,
)


class TestBinanceCircuitBreaker:
    """测试 BinanceCircuitBreaker 类"""

    @pytest.fixture
    def circuit_breaker(self):
        """创建熔断器实例"""
        return BinanceCircuitBreaker(failure_threshold=3)

    @pytest.mark.asyncio
    async def test_record_failure_temp_error_not_triggered(
        self, circuit_breaker
    ):
        """测试临时错误不触发熔断器"""
        kol_account_id = 1

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)

            # 临时错误不应该触发熔断
            for i in range(5):
                triggered = await circuit_breaker.record_failure(
                    kol_account_id,
                    BinanceCircuitBreakerErrorType.NETWORK_TIMEOUT.value
                )
                assert triggered is False

            # 检查状态
            state = await circuit_breaker.get_state(kol_account_id)
            assert state["state"] == "CLOSED"
            assert state["consecutive_failures"] == 0  # 不计数

    @pytest.mark.asyncio
    async def test_record_failure_rate_limited_not_triggered(
        self, circuit_breaker
    ):
        """测试限流错误不触发熔断器"""
        kol_account_id = 2

        # 限流错误不应该触发熔断
        triggered = await circuit_breaker.record_failure(
            kol_account_id,
            BinanceCircuitBreakerErrorType.RATE_LIMITED.value
        )
        assert triggered is False

    @pytest.mark.asyncio
    async def test_record_failure_invalid_api_key_triggers(
        self, circuit_breaker
    ):
        """测试无效 API Key 触发熔断器"""
        kol_account_id = 3

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.incr = AsyncMock(return_value=1)
            mock_redis.expire = AsyncMock(return_value=True)
            mock_redis.set = AsyncMock(return_value=True)
            mock_redis.get = AsyncMock(return_value=None)

            # 第1次失败
            triggered = await circuit_breaker.record_failure(
                kol_account_id,
                BinanceCircuitBreakerErrorType.INVALID_API_KEY.value
            )
            assert triggered is False

            # 第2次失败
            mock_redis.incr.return_value = 2
            triggered = await circuit_breaker.record_failure(
                kol_account_id,
                BinanceCircuitBreakerErrorType.INVALID_API_KEY.value
            )
            assert triggered is False

            # 第3次失败 - 触发熔断
            mock_redis.incr.return_value = 3

            # 模拟数据库操作
            with patch('app.core.database.AsyncSessionLocal') as MockSession:
                mock_session = AsyncMock()
                mock_session.__aenter__ = AsyncMock(return_value=mock_session)
                mock_session.__aexit__ = AsyncMock()
                mock_session.execute = AsyncMock()
                mock_session.commit = AsyncMock()

                triggered = await circuit_breaker.record_failure(
                    kol_account_id,
                    BinanceCircuitBreakerErrorType.INVALID_API_KEY.value
                )
                assert triggered is True

            # 验证熔断状态
            mock_redis.get = AsyncMock(side_effect=[
                "3",    # failures
                "OPEN", # state
                datetime.now(timezone.utc).isoformat(),  # last_failure
                "INVALID_API_KEY",  # last_error
                datetime.now(timezone.utc).isoformat(),  # opened_at
            ])

            state = await circuit_breaker.get_state(kol_account_id)
            assert state["is_open"] is True
            assert state["state"] == "OPEN"

    @pytest.mark.asyncio
    async def test_record_success_resets_failures(self, circuit_breaker):
        """测试成功重置失败计数"""
        kol_account_id = 4

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(return_value="5")
            mock_redis.delete = AsyncMock(return_value=True)
            mock_redis.set = AsyncMock(return_value=True)

            # 记录成功
            await circuit_breaker.record_success(kol_account_id)

            # 验证删除失败计数
            assert mock_redis.delete.called

    @pytest.mark.asyncio
    async def test_is_open_when_closed(self, circuit_breaker):
        """测试熔断器关闭状态"""
        kol_account_id = 5

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)

            is_open = await circuit_breaker.is_open(kol_account_id)
            assert is_open is False

    @pytest.mark.asyncio
    async def test_is_open_when_open(self, circuit_breaker):
        """测试熔断器打开状态"""
        kol_account_id = 6

        # 使用带时区的 UTC 时间字符串
        now_utc = datetime.now(timezone.utc)
        now_utc_str = now_utc.isoformat()

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            # is_open 方法需要按顺序获取 3 个值：state, failures, opened_at
            mock_redis.get = AsyncMock(side_effect=[
                "OPEN",      # state
                "3",         # failures（需要提供，否则代码会出错）
                now_utc_str, # opened_at
            ])

            is_open = await circuit_breaker.is_open(kol_account_id)
            assert is_open is True

    @pytest.mark.asyncio
    async def test_is_open_transitions_to_half_open(
        self, circuit_breaker
    ):
        """测试熔断器从打开过渡到半开"""
        kol_account_id = 7

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            # 模拟熔断已打开超过等待时间（使用无效时间格式会触发 elapsed = inf）
            # is_open 方法需要按顺序获取 3 个值：state, failures, opened_at
            mock_redis.get = AsyncMock(side_effect=[
                "OPEN",       # state
                "3",          # failures（需要提供）
                "invalid-date" # opened_at（无效日期，elapsed = inf，触发进入半开状态）
            ])
            mock_redis.set = AsyncMock(return_value=True)

            is_open = await circuit_breaker.is_open(kol_account_id)
            # 无效日期会触发进入半开状态
            assert is_open is False

            # 验证设置为半开状态
            mock_redis.set.assert_called()

    @pytest.mark.asyncio
    async def test_reset(self, circuit_breaker):
        """测试熔断器重置"""
        kol_account_id = 8

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(side_effect=[
                "5",    # failures
                "OPEN", # state
            ])
            mock_redis.delete = AsyncMock(return_value=True)

            await circuit_breaker.reset(kol_account_id)

            # 验证所有 key 都被删除
            assert mock_redis.delete.call_count >= 5

    @pytest.mark.asyncio
    async def test_get_failure_count(self, circuit_breaker):
        """测试获取失败计数"""
        kol_account_id = 9

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(return_value="3")

            count = await circuit_breaker.get_failure_count(kol_account_id)
            assert count == 3

    @pytest.mark.asyncio
    async def test_get_failure_count_zero(self, circuit_breaker):
        """测试获取失败计数为 0"""
        kol_account_id = 10

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(return_value=None)

            count = await circuit_breaker.get_failure_count(kol_account_id)
            assert count == 0

    @pytest.mark.asyncio
    async def test_get_state(self, circuit_breaker):
        """测试获取熔断器状态"""
        kol_account_id = 11

        with patch('app.services.binance.binance_circuit_breaker.redis_client') as mock_redis:
            mock_redis.get = AsyncMock(side_effect=[
                "2",    # failures
                "OPEN", # state
                "2024-01-01T00:00:00",  # last_failure
                "INVALID_API_KEY",  # last_error
                "2024-01-01T00:00:00",  # opened_at
            ])

            state = await circuit_breaker.get_state(kol_account_id)

            assert state["kol_account_id"] == kol_account_id
            assert state["consecutive_failures"] == 2
            assert state["state"] == "OPEN"
            assert state["is_open"] is True
            assert state["last_error_type"] == "INVALID_API_KEY"

    def test_should_trigger_for_critical_errors(self, circuit_breaker):
        """测试关键错误应该触发熔断"""
        # API Key 相关错误应该触发
        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.BAD_API_KEY_FMT.value
        ) is True

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.INVALID_API_KEY.value
        ) is True

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.API_KEY_LOCKED.value
        ) is True

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.UNAUTHORIZED.value
        ) is True

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.ACCOUNT_INACTIVE.value
        ) is True

    def test_should_not_trigger_for_temp_errors(self, circuit_breaker):
        """测试临时错误不应该触发熔断"""
        # 临时错误不应该触发
        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.RATE_LIMITED.value
        ) is False

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.NETWORK_TIMEOUT.value
        ) is False

    def test_should_not_trigger_for_business_errors(self, circuit_breaker):
        """测试业务逻辑错误不应该触发熔断"""
        # 业务逻辑错误不应该触发
        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.INSUFFICIENT_MARGIN.value
        ) is False

        assert circuit_breaker._should_trigger_circuit_breaker(
            BinanceCircuitBreakerErrorType.POSITION_NOT_FOUND.value
        ) is False


class TestBinanceCircuitBreakerSingleton:
    """测试熔断器单例"""




class TestBinanceCircuitBreakerErrorType:
    """测试错误类型枚举"""

    def test_error_type_values(self):
        """测试错误类型值"""
        # 临时错误
        assert BinanceCircuitBreakerErrorType.RATE_LIMITED.value == "RATE_LIMITED"
        assert BinanceCircuitBreakerErrorType.NETWORK_TIMEOUT.value == "NETWORK_TIMEOUT"

        # 关键错误
        assert BinanceCircuitBreakerErrorType.INVALID_API_KEY.value == "INVALID_API_KEY"
        assert BinanceCircuitBreakerErrorType.API_KEY_LOCKED.value == "API_KEY_LOCKED"
        assert BinanceCircuitBreakerErrorType.UNAUTHORIZED.value == "UNAUTHORIZED"
        assert BinanceCircuitBreakerErrorType.ACCOUNT_INACTIVE.value == "ACCOUNT_INACTIVE"

    def test_error_type_non_circuit_breaker(self):
        """测试不触发熔断的错误类型集合"""
        assert BinanceCircuitBreakerErrorType.RATE_LIMITED in BinanceCircuitBreaker.NON_CIRCUIT_BREAKER_ERRORS
        assert BinanceCircuitBreakerErrorType.NETWORK_TIMEOUT in BinanceCircuitBreaker.NON_CIRCUIT_BREAKER_ERRORS
        assert BinanceCircuitBreakerErrorType.INSUFFICIENT_MARGIN in BinanceCircuitBreaker.NON_CIRCUIT_BREAKER_ERRORS

        assert BinanceCircuitBreakerErrorType.INVALID_API_KEY not in BinanceCircuitBreaker.NON_CIRCUIT_BREAKER_ERRORS
        assert BinanceCircuitBreakerErrorType.API_KEY_LOCKED not in BinanceCircuitBreaker.NON_CIRCUIT_BREAKER_ERRORS
