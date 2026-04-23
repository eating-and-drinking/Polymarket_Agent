"""Hyperliquid CircuitBreaker 测试

验证熔断器功能：
- 使用 Redis 存储状态
- 失败计数和熔断状态切换
"""

import sys
import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import inspect

sys.path.insert(0, '.')

from app.services.hyperliquid.copy_trade.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerState,
    ErrorType,
    get_circuit_breaker
)
import app.services.hyperliquid.copy_trade.circuit_breaker as cb_module


class TestCircuitBreakerInit:
    """初始化测试"""

    def setup_method(self):
        cb_module._circuit_breaker = None

    def teardown_method(self):
        cb_module._circuit_breaker = None

    def test_has_required_attributes(self):
        """测试必需属性"""
        cb = CircuitBreaker()

        assert hasattr(cb, '_failure_threshold')
        assert hasattr(cb, 'DEFAULT_FAILURE_THRESHOLD')
        assert hasattr(cb, 'HALF_OPEN_WAIT_SECONDS')
        assert hasattr(cb, 'REDIS_KEY_PREFIX')
        assert hasattr(cb, 'NON_CIRCUIT_BREAKER_ERRORS')

    def test_default_failure_threshold(self):
        """测试默认失败阈值"""
        cb = CircuitBreaker()
        assert cb._failure_threshold == 5
        assert cb.DEFAULT_FAILURE_THRESHOLD == 5


class TestCircuitBreakerState:
    """状态测试"""

    def test_state_values(self):
        """测试状态值"""
        assert CircuitBreakerState.CLOSED.value == "CLOSED"
        assert CircuitBreakerState.OPEN.value == "OPEN"
        assert CircuitBreakerState.HALF_OPEN.value == "HALF_OPEN"

    def test_state_is_string_enum(self):
        """测试状态是字符串枚举"""
        assert CircuitBreakerState.CLOSED == "CLOSED"
        assert CircuitBreakerState.OPEN == "OPEN"
        assert CircuitBreakerState.HALF_OPEN == "HALF_OPEN"


class TestCircuitBreakerErrorType:
    """错误类型测试"""

    def test_error_type_values(self):
        """测试错误类型值"""
        assert ErrorType.INSUFFICIENT_MARGIN.value == "INSUFFICIENT_MARGIN"
        assert ErrorType.RATE_LIMITED.value == "RATE_LIMITED"
        assert ErrorType.INVALID_API_KEY.value == "INVALID_API_KEY"

    def test_non_circuit_breaker_errors(self):
        """测试不触发熔断的错误类型"""
        cb = CircuitBreaker()
        assert ErrorType.INSUFFICIENT_MARGIN in cb.NON_CIRCUIT_BREAKER_ERRORS
        assert ErrorType.RATE_LIMITED in cb.NON_CIRCUIT_BREAKER_ERRORS
        assert ErrorType.NETWORK_TIMEOUT in cb.NON_CIRCUIT_BREAKER_ERRORS


class TestCircuitBreakerShouldTrigger:
    """触发判断测试"""

    def test_should_trigger_for_circuit_breaker_errors(self):
        """测试应该触发的错误"""
        cb = CircuitBreaker()

        # 无效 API key 应该触发
        assert cb._should_trigger_circuit_breaker("INVALID_API_KEY") is True

        # 订单拒绝应该触发
        assert cb._should_trigger_circuit_breaker("ORDER_REJECTED") is True

    def test_should_not_trigger_for_temp_errors(self):
        """测试不应该触发的临时错误"""
        cb = CircuitBreaker()

        # 保证金不足不应该触发
        assert cb._should_trigger_circuit_breaker("INSUFFICIENT_MARGIN") is False

        # 限流不应该触发
        assert cb._should_trigger_circuit_breaker("RATE_LIMITED") is False

        # 网络超时不应该触发
        assert cb._should_trigger_circuit_breaker("NETWORK_TIMEOUT") is False

    def test_should_not_trigger_for_business_errors(self):
        """测试不应该触发的业务错误"""
        cb = CircuitBreaker()

        # 无效交易对不应该触发
        assert cb._should_trigger_circuit_breaker("INVALID_SYMBOL") is False

        # 数量问题不应该触发
        assert cb._should_trigger_circuit_breaker("INVALID_QUANTITY") is False


class TestCircuitBreakerRedisKey:
    """Redis Key 测试"""

    def test_get_redis_key(self):
        """测试生成 Redis key"""
        cb = CircuitBreaker()

        key = cb._get_redis_key(123, "failures")
        assert key == "circuit_breaker:user:123:failures"

    def test_get_redis_key_with_state(self):
        """测试生成状态 Redis key"""
        cb = CircuitBreaker()

        key = cb._get_redis_key(456, "state")
        assert key == "circuit_breaker:user:456:state"


class TestCircuitBreakerInterfaceContract:
    """接口契约测试"""

    def setup_method(self):
        cb_module._circuit_breaker = None

    def teardown_method(self):
        cb_module._circuit_breaker = None

    def test_record_failure_is_async(self):
        """验证 record_failure 是异步方法"""
        assert inspect.iscoroutinefunction(CircuitBreaker.record_failure)

    def test_record_success_is_async(self):
        """验证 record_success 是异步方法"""
        assert inspect.iscoroutinefunction(CircuitBreaker.record_success)

    def test_is_open_is_async(self):
        """验证 is_open 是异步方法"""
        assert inspect.iscoroutinefunction(CircuitBreaker.is_open)

    def test_get_state_is_async(self):
        """验证 get_state 是异步方法"""
        assert inspect.iscoroutinefunction(CircuitBreaker.get_state)

    def test_reset_is_async(self):
        """验证 reset 是异步方法"""
        assert inspect.iscoroutinefunction(CircuitBreaker.reset)

    def test_record_failure_signature(self):
        """验证 record_failure 签名"""
        sig = inspect.signature(CircuitBreaker.record_failure)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'user_id' in params
        assert 'error_type' in params
        assert 'db' in params

    def test_is_open_signature(self):
        """验证 is_open 签名"""
        sig = inspect.signature(CircuitBreaker.is_open)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'user_id' in params

    def test_get_state_signature(self):
        """验证 get_state 签名"""
        sig = inspect.signature(CircuitBreaker.get_state)
        params = list(sig.parameters.keys())

        assert 'self' in params
        assert 'user_id' in params


class TestCircuitBreakerConstants:
    """常量测试"""

    def test_default_wait_seconds(self):
        """测试默认等待秒数"""
        assert CircuitBreaker.HALF_OPEN_WAIT_SECONDS == 60

    def test_failure_count_ttl(self):
        """测试失败计数 TTL"""
        assert CircuitBreaker.FAILURE_COUNT_TTL == 3600

    def test_redis_key_prefix(self):
        """测试 Redis key 前缀"""
        assert CircuitBreaker.REDIS_KEY_PREFIX == "circuit_breaker:user"


class TestCircuitBreakerFailureThreshold:
    """失败阈值测试"""

    def test_custom_failure_threshold(self):
        """测试自定义失败阈值"""
        cb = CircuitBreaker(failure_threshold=10)
        assert cb._failure_threshold == 10

    def test_default_failure_threshold(self):
        """测试默认失败阈值"""
        cb = CircuitBreaker()
        assert cb._failure_threshold == 5


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
