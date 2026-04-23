"""Follow系统 - 熔断器"""
from typing import Optional
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.utils.logger import setup_logger
from app.models.hyperliquid_models import (
    HLCopyConfig,
    CopyStatus,
    CopyPauseReason,
    get_copy_pause_reason_key,
)
from app.core.redis_client import redis_client

logger = setup_logger(__name__)


class ErrorType(str, Enum):
    DEMO_ERROR = "DEMO_ERROR"
    PERSISTENCE_ERROR = "PERSISTENCE_ERROR"
    INSUFFICIENT_MARGIN = "INSUFFICIENT_MARGIN"
    RATE_LIMITED = "RATE_LIMITED"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    INVALID_PARAMS = "INVALID_PARAMS"
    INVALID_SYMBOL = "INVALID_SYMBOL"
    INVALID_QUANTITY = "INVALID_QUANTITY"
    INVALID_API_KEY = "INVALID_API_KEY"
    ORDER_REJECTED = "ORDER_REJECTED"
    POSITION_NOT_FOUND = "POSITION_NOT_FOUND"
    UNKNOWN = "UNKNOWN"


class CircuitBreakerState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreaker:
    DEFAULT_FAILURE_THRESHOLD = 5
    HALF_OPEN_WAIT_SECONDS = 60
    FAILURE_COUNT_TTL = 3600
    CIRCUIT_BREAKER_TTL = 86400  # 熔断状态24小时后自动清除
    REDIS_KEY_PREFIX = "circuit_breaker:user"

    # 不触发熔断的错误类型
    NON_CIRCUIT_BREAKER_ERRORS = {
        ErrorType.DEMO_ERROR,           # Demo 模拟异常不应触发熔断
        ErrorType.PERSISTENCE_ERROR,    # 本地持久化异常不应触发熔断
        ErrorType.INSUFFICIENT_MARGIN,  # 保证金不足是正常情况
        ErrorType.RATE_LIMITED,         # 限流是临时情况
        ErrorType.NETWORK_TIMEOUT,      # 网络问题是临时情况
        ErrorType.POSITION_NOT_FOUND,   # 仓位不存在可能是正常情况
        ErrorType.INVALID_SYMBOL,       # 无效交易对只跳过该币种
        ErrorType.INVALID_QUANTITY,     # 数量问题不应触发熔断
    }

    def __init__(self, failure_threshold: int = DEFAULT_FAILURE_THRESHOLD):
        self._failure_threshold = failure_threshold

    @property
    def failure_threshold(self) -> int:
        return self._failure_threshold

    def _get_redis_key(self, user_id: int, suffix: str) -> str:
        return f"{self.REDIS_KEY_PREFIX}:{user_id}:{suffix}"

    def _should_trigger_circuit_breaker(self, error_type: str) -> bool:
        try:
            error_enum = ErrorType(error_type)
            return error_enum not in self.NON_CIRCUIT_BREAKER_ERRORS
        except ValueError:
            return True

    async def record_failure(self, user_id: int, error_type: str, db: AsyncSession) -> None:
        if not self._should_trigger_circuit_breaker(error_type):
            logger.debug(f"用户 {user_id} 错误类型 {error_type} 不触发熔断")
            return

        failures_key = self._get_redis_key(user_id, "failures")
        failures = await redis_client.incr(failures_key)

        await redis_client.expire(failures_key, self.FAILURE_COUNT_TTL)
        await redis_client.set(
            self._get_redis_key(user_id, "last_failure"),
            datetime.now(timezone.utc).isoformat()
        )
        await redis_client.set(
            self._get_redis_key(user_id, "last_error"),
            error_type
        )

        logger.warning(
            f"用户 {user_id} 连续失败 {failures} 次，"
            f"错误类型: {error_type}"
        )

        # HALF_OPEN 中失败，立即回退到 OPEN
        state = await redis_client.get(self._get_redis_key(user_id, "state"))
        if state == CircuitBreakerState.HALF_OPEN.value:
            await redis_client.set(
                self._get_redis_key(user_id, "state"),
                CircuitBreakerState.OPEN.value
            )
            await redis_client.set(
                self._get_redis_key(user_id, "opened_at"),
                datetime.now(timezone.utc).isoformat()
            )
            logger.warning(
                f"用户 {user_id} HALF_OPEN 探测失败，回退到 OPEN 状态"
            )
            return

        if failures >= self._failure_threshold:
            await self._activate_circuit_breaker(user_id, db)

    async def _activate_circuit_breaker(
        self,
        user_id: int,
        db: AsyncSession
    ) -> None:
        """激活熔断器 - 自动暂停该用户的所有跟单配置"""
        await redis_client.set(
            self._get_redis_key(user_id, "state"),
            CircuitBreakerState.OPEN.value,
            ex=self.CIRCUIT_BREAKER_TTL
        )
        await redis_client.set(
            self._get_redis_key(user_id, "opened_at"),
            datetime.now(timezone.utc).isoformat(),
            ex=self.CIRCUIT_BREAKER_TTL
        )

        result = await db.execute(
            select(HLCopyConfig).where(
                HLCopyConfig.user_id == user_id,
                HLCopyConfig.status == CopyStatus.ACTIVE
            )
        )
        active_configs = result.scalars().all()

        for config in active_configs:
            config.status = CopyStatus.PAUSED
            config.stopped_at = datetime.now(timezone.utc)

        await db.commit()

        for config in active_configs:
            await redis_client.set(
                get_copy_pause_reason_key(config.id),
                CopyPauseReason.CIRCUIT_BREAKER.value
            )

        logger.error(
            f"用户 {user_id} 熔断器激活！"
            f"连续失败 {self._failure_threshold} 次，"
            f"已自动暂停 {len(active_configs)} 个跟单配置"
        )

    async def record_success(self, user_id: int) -> None:
        failures_key = self._get_redis_key(user_id, "failures")
        failures = await redis_client.get(failures_key)

        if failures and int(failures) > 0:
            logger.info(
                f"用户 {user_id} 交易成功，重置失败计数 "
                f"(之前: {failures})"
            )

        await redis_client.delete(failures_key)
        await redis_client.delete(self._get_redis_key(user_id, "last_error"))
        # 清理探测标记
        await redis_client.delete(self._get_redis_key(user_id, "half_open_probe"))

        state = await redis_client.get(self._get_redis_key(user_id, "state"))
        if state == CircuitBreakerState.HALF_OPEN.value:
            await redis_client.set(
                self._get_redis_key(user_id, "state"),
                CircuitBreakerState.CLOSED.value
            )
            logger.info(f"用户 {user_id} 从半开状态恢复为正常状态")

    async def is_open(self, user_id: int) -> bool:
        state = await redis_client.get(self._get_redis_key(user_id, "state"))

        if not state or state == CircuitBreakerState.CLOSED.value:
            return False

        if state == CircuitBreakerState.OPEN.value:
            # 检查失败计数是否已过期（1小时后自动清零）
            failures = await redis_client.get(self._get_redis_key(user_id, "failures"))
            if not failures or int(failures) == 0:
                # 失败计数已清零，自动恢复
                await redis_client.delete(self._get_redis_key(user_id, "state"))
                await redis_client.delete(self._get_redis_key(user_id, "opened_at"))
                logger.info(f"用户 {user_id} 失败计数已清零，自动恢复正常状态")
                return False
            
            opened_at_str = await redis_client.get(
                self._get_redis_key(user_id, "opened_at")
            )

            if opened_at_str:
                opened_at = datetime.fromisoformat(opened_at_str)
                now = datetime.now(timezone.utc)
                elapsed = (now - opened_at).total_seconds()

                if elapsed > self.HALF_OPEN_WAIT_SECONDS:
                    await redis_client.set(
                        self._get_redis_key(user_id, "state"),
                        CircuitBreakerState.HALF_OPEN.value
                    )
                    logger.info(
                        f"用户 {user_id} 进入半开状态 "
                        f"(熔断 {elapsed:.0f} 秒后)"
                    )
                    return False

            return True

        if state == CircuitBreakerState.HALF_OPEN.value:
            # 限制 HALF_OPEN 探测：仅允许一个请求通过
            probe_key = self._get_redis_key(user_id, "half_open_probe")
            probing = await redis_client.set(probe_key, "1", nx=True, ex=self.HALF_OPEN_WAIT_SECONDS)
            if not probing:
                return True  # 已有探测请求进行中，拒绝
            return False  # 允许这一个请求作为探测

        return False

    async def reset(self, user_id: int, db: AsyncSession) -> None:
        """重置熔断器 - 手动重置用户的熔断状态"""
        failures = await redis_client.get(self._get_redis_key(user_id, "failures"))
        state = await redis_client.get(self._get_redis_key(user_id, "state"))

        if not failures and not state:
            logger.info(f"用户 {user_id} 没有熔断状态，无需重置")
            return

        await redis_client.delete(self._get_redis_key(user_id, "failures"))
        await redis_client.delete(self._get_redis_key(user_id, "state"))
        await redis_client.delete(self._get_redis_key(user_id, "last_failure"))
        await redis_client.delete(self._get_redis_key(user_id, "last_error"))
        await redis_client.delete(self._get_redis_key(user_id, "opened_at"))

        logger.info(
            f"用户 {user_id} 熔断器已重置 "
            f"(之前连续失败 {failures or 0} 次，状态: {state or 'CLOSED'})"
        )

    async def get_failure_count(self, user_id: int) -> int:
        failures = await redis_client.get(self._get_redis_key(user_id, "failures"))
        return int(failures) if failures else 0

    async def get_state(self, user_id: int) -> dict:
        failures = await redis_client.get(self._get_redis_key(user_id, "failures"))
        state = await redis_client.get(self._get_redis_key(user_id, "state"))
        last_failure = await redis_client.get(self._get_redis_key(user_id, "last_failure"))
        last_error = await redis_client.get(self._get_redis_key(user_id, "last_error"))
        opened_at = await redis_client.get(self._get_redis_key(user_id, "opened_at"))

        return {
            "user_id": user_id,
            "consecutive_failures": int(failures) if failures else 0,
            "state": state or CircuitBreakerState.CLOSED.value,
            "is_open": state == CircuitBreakerState.OPEN.value,
            "last_failure_time": last_failure,
            "last_error_type": last_error,
            "opened_at": opened_at
        }


_circuit_breaker: Optional[CircuitBreaker] = None


def get_circuit_breaker() -> CircuitBreaker:
    """获取熔断器单例"""
    global _circuit_breaker
    if _circuit_breaker is None:
        _circuit_breaker = CircuitBreaker()
    return _circuit_breaker
