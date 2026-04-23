"""Gate 熔断器

用于 Gate API 调用的熔断器，继承 Hyperliquid 熔断器的核心逻辑：
- 连续失败超过阈值后打开熔断器
- 等待恢复超时后进入半开状态
- 半开状态下允许部分请求用于测试恢复

功能：
- 防止 API 错误导致的级联故障
- 自动恢复机制
- 状态持久化（可选）
"""
import enum
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class CircuitState(enum.Enum):
    """熔断器状态"""
    CLOSED = "closed"     # 关闭，正常工作
    OPEN = "open"         # 打开，拒绝请求
    HALF_OPEN = "half_open"  # 半开，允许部分请求


@dataclass
class GateCircuitBreakerConfig:
    """Gate 熔断器配置"""
    name: str = "gate_circuit_breaker"
    failure_threshold: int = 5       # 失败阈值（连续失败次数）
    recovery_timeout: int = 60       # 恢复超时（秒）
    half_open_requests: int = 3      # 半开状态允许的请求数
    success_threshold: int = 2       # 半开状态下需要的成功次数


class GateCircuitBreaker:
    """Gate API 熔断器

    用于防止 Gate API 错误导致的级联故障。

    使用示例:
        breaker = GateCircuitBreaker()
        if breaker.is_open():
            raise CircuitBreakerError("熔断器已打开")

        try:
            result = await api_call()
            await breaker.record_success()
        except Exception as e:
            await breaker.record_failure()
            raise
    """

    # 状态
    CLOSED = CircuitState.CLOSED
    OPEN = CircuitState.OPEN
    HALF_OPEN = CircuitState.HALF_OPEN

    def __init__(
        self,
        config: Optional[GateCircuitBreakerConfig] = None
    ):
        self.config = config or GateCircuitBreakerConfig()

        # 状态追踪
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time: Optional[float] = None
        self._half_open_success_count = 0
        self._half_open_request_count = 0

        # 统计
        self._total_requests = 0
        self._total_success = 0
        self._total_failure = 0

        logger.info(
            f"GateCircuitBreaker '{self.config.name}' 初始化完成，"
            f"失败阈值={self.config.failure_threshold}, "
            f"恢复超时={self.config.recovery_timeout}s"
        )

    @property
    def state(self) -> CircuitState:
        """获取当前状态"""
        if self._state == CircuitState.OPEN:
            # 检查是否超时，可以进入半开状态
            if self._last_failure_time and self._is_recovery_timeout():
                self._state = CircuitState.HALF_OPEN
                self._half_open_success_count = 0
                self._half_open_request_count = 0
                logger.info(
                    f"GateCircuitBreaker '{self.config.name}' 进入半开状态"
                )
        return self._state

    @property
    def failure_count(self) -> int:
        """获取连续失败次数"""
        return self._failure_count

    def is_closed(self) -> bool:
        """是否关闭状态"""
        return self.state == CircuitState.CLOSED

    def is_open(self) -> bool:
        """是否打开状态（拒绝请求）"""
        return self.state == CircuitState.OPEN

    def is_half_open(self) -> bool:
        """是否半开状态"""
        return self.state == CircuitState.HALF_OPEN

    def _is_recovery_timeout(self) -> bool:
        """检查是否超过恢复超时时间"""
        if not self._last_failure_time:
            return True
        elapsed = time.time() - self._last_failure_time
        return elapsed >= self.config.recovery_timeout

    async def record_success(self):
        """记录成功请求

        在半开状态下，连续成功会关闭熔断器
        """
        self._total_requests += 1
        self._total_success += 1

        if self._state == CircuitState.HALF_OPEN:
            self._half_open_success_count += 1
            self._half_open_request_count += 1

            if self._half_open_success_count >= self.config.success_threshold:
                self._close()
                logger.info(
                    f"GateCircuitBreaker '{self.config.name}' 恢复关闭状态 "
                    f"(半开期间成功: {self._half_open_success_count})"
                )
        elif self._state == CircuitState.CLOSED:
            # 关闭状态下，成功会重置失败计数
            self._failure_count = 0

    async def record_failure(self, error_type: Optional[str] = None):
        """记录失败请求

        连续失败超过阈值会打开熔断器
        """
        self._total_requests += 1
        self._total_failure += 1
        self._failure_count += 1
        self._last_failure_time = time.time()

        if self._state == CircuitState.HALF_OPEN:
            # 半开状态下，任何失败都会重新打开熔断器
            self._open()
            logger.warning(
                f"GateCircuitBreaker '{self.config.name}' 半开状态检测到失败，"
                f"重新打开熔断器 (连续失败: {self._failure_count})"
            )
        elif self._state == CircuitState.CLOSED:
            # 关闭状态下，检查是否超过阈值
            if self._failure_count >= self.config.failure_threshold:
                self._open()
                logger.warning(
                    f"GateCircuitBreaker '{self.config.name}' 打开熔断器 "
                    f"(连续失败: {self._failure_count})"
                )

    def _close(self):
        """关闭熔断器"""
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._half_open_success_count = 0
        self._half_open_request_count = 0

    def _open(self):
        """打开熔断器"""
        self._state = CircuitState.OPEN
        self._half_open_success_count = 0
        self._half_open_request_count = 0

    def reset(self):
        """重置熔断器"""
        self._close()
        self._total_requests = 0
        self._total_success = 0
        self._total_failure = 0
        self._last_failure_time = None
        logger.info(f"GateCircuitBreaker '{self.config.name}' 已重置")

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "name": self.config.name,
            "state": self._state.value,
            "failure_count": self._failure_count,
            "last_failure_time": self._last_failure_time,
            "total_requests": self._total_requests,
            "total_success": self._total_success,
            "total_failure": self._total_failure,
            "success_rate": (
                self._total_success / self._total_requests
                if self._total_requests > 0 else 1.0
            )
        }


class GateCircuitBreakerError(Exception):
    """熔断器异常"""
    pass


# 单例模式
_gate_circuit_breaker: Optional[GateCircuitBreaker] = None


def get_gate_circuit_breaker(
    failure_threshold: int = 5,
    recovery_timeout: int = 60
) -> GateCircuitBreaker:
    """获取 GateCircuitBreaker 单例"""
    global _gate_circuit_breaker
    if _gate_circuit_breaker is None:
        config = GateCircuitBreakerConfig(
            name="gate_circuit_breaker",
            failure_threshold=failure_threshold,
            recovery_timeout=recovery_timeout
        )
        _gate_circuit_breaker = GateCircuitBreaker(config=config)
    return _gate_circuit_breaker
