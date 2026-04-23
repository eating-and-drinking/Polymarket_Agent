"""Gate 熔断器测试"""
import pytest
import asyncio
import time
from app.services.gate.gate_circuit_breaker import (
    GateCircuitBreaker,
    GateCircuitBreakerConfig,
    GateCircuitBreakerError,
    CircuitState,
    get_gate_circuit_breaker,
)


class TestGateCircuitBreakerConfig:
    """测试熔断器配置"""

    def test_default_config(self):
        """测试默认配置"""
        config = GateCircuitBreakerConfig()
        assert config.failure_threshold == 5
        assert config.recovery_timeout == 60
        assert config.half_open_requests == 3
        assert config.success_threshold == 2
        assert config.name == "gate_circuit_breaker"

    def test_custom_config(self):
        """测试自定义配置"""
        config = GateCircuitBreakerConfig(
            name="test_breaker",
            failure_threshold=3,
            recovery_timeout=30
        )
        assert config.name == "test_breaker"
        assert config.failure_threshold == 3
        assert config.recovery_timeout == 30


class TestGateCircuitBreakerState:
    """测试熔断器状态"""

    def test_initial_state_closed(self):
        """测试初始状态为关闭"""
        breaker = GateCircuitBreaker()
        assert breaker.state == CircuitState.CLOSED
        assert breaker.is_closed()
        assert not breaker.is_open()
        assert not breaker.is_half_open()

    def test_state_properties(self):
        """测试状态属性"""
        breaker = GateCircuitBreaker()
        assert breaker.failure_count == 0


class TestGateCircuitBreakerFailureTracking:
    """测试失败计数"""

    def test_record_failure_updates_count(self):
        """测试记录失败增加计数"""
        breaker = GateCircuitBreaker()
        assert breaker.failure_count == 0

        # 模拟失败
        asyncio.run(breaker.record_failure())

        assert breaker.failure_count == 1

    def test_record_success_resets_count(self):
        """测试记录成功重置计数"""
        breaker = GateCircuitBreaker()

        # 记录几次失败
        for _ in range(3):
            asyncio.run(breaker.record_failure())

        assert breaker.failure_count == 3

        # 记录成功
        asyncio.run(breaker.record_success())
        assert breaker.failure_count == 0

    def test_opens_after_threshold(self):
        """测试超过阈值后打开熔断器"""
        config = GateCircuitBreakerConfig(failure_threshold=3)
        breaker = GateCircuitBreaker(config=config)

        for _ in range(3):
            asyncio.run(breaker.record_failure())

        assert breaker.is_open()


class TestGateCircuitBreakerHalfOpen:
    """测试半开状态"""

    def test_transitions_to_half_open_after_timeout(self):
        """测试超时后进入半开状态"""
        config = GateCircuitBreakerConfig(
            failure_threshold=2,
            recovery_timeout=1  # 1秒超时
        )
        breaker = GateCircuitBreaker(config=config)

        # 触发熔断
        for _ in range(2):
            asyncio.run(breaker.record_failure())

        assert breaker.is_open()

        # 等待超时
        time.sleep(1.1)

        # 检查状态（访问 state 属性会触发状态转换）
        assert breaker.is_half_open()

    def test_closes_after_success_in_half_open(self):
        """测试半开状态下成功关闭熔断器"""
        config = GateCircuitBreakerConfig(
            failure_threshold=2,
            recovery_timeout=1,
            success_threshold=2
        )
        breaker = GateCircuitBreaker(config=config)

        # 触发熔断
        for _ in range(2):
            asyncio.run(breaker.record_failure())

        # 确认熔断器已打开
        assert breaker._state == CircuitState.OPEN

        # 等待超时后访问 state 属性，触发状态转换
        time.sleep(1.1)
        _ = breaker.state  # 触发从 OPEN 到 HALF_OPEN 的转换

        # 确认进入半开状态
        assert breaker._state == CircuitState.HALF_OPEN

        # 半开状态下记录成功
        asyncio.run(breaker.record_success())
        asyncio.run(breaker.record_success())

        # 确认回到关闭状态
        assert breaker._state == CircuitState.CLOSED


class TestGateCircuitBreakerError:
    """测试熔断器异常"""

    def test_error_class(self):
        """测试异常类定义"""
        error = GateCircuitBreakerError("测试错误")
        assert isinstance(error, Exception)


class TestGateCircuitBreakerStats:
    """测试统计信息"""


class TestGateCircuitBreakerSingleton:
    """测试单例模式"""




class TestGateCircuitBreakerReset:
    """测试重置功能"""

    def test_reset(self):
        """测试重置熔断器"""
        config = GateCircuitBreakerConfig(failure_threshold=2)
        breaker = GateCircuitBreaker(config=config)

        for _ in range(2):
            asyncio.run(breaker.record_failure())

        assert breaker.is_open()

        # 重置
        breaker.reset()

        assert breaker.is_closed()
        assert breaker.failure_count == 0
