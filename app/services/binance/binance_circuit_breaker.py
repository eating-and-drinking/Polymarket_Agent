"""币安监控熔断器

用于 BinanceKolAccount 的熔断器，继承 Hyperliquid 熔断器的核心逻辑：
- 三态管理 (CLOSED/OPEN/HALF_OPEN)
- Redis 存储失败计数
- 错误分类决定是否触发熔断

触发动作：
- 停止监控该 KOL 账户
- 更新 BinanceKolAccount.monitor_status = "error"
- 发送通知（预留）
"""
from typing import Optional
import asyncio
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy.orm import Session
from sqlalchemy import select

from app.core import database as database_module
from app.utils.logger import setup_logger
from app.models.hyperliquid_models import BinanceKolAccount
from app.core.redis_client import redis_client
from app.services.binance.monitor_errors import BinanceMonitorErrorType

# 延迟导入以避免循环导入
from app.services.hyperliquid.copy_trade.circuit_breaker import (
    CircuitBreaker as HLCircuitBreaker,
    CircuitBreakerState,
)

logger = setup_logger(__name__)


class BinanceCircuitBreakerErrorType(str, Enum):
    """币安熔断器关注的错误类型

    继承 Hyperliquid 的 ErrorType，但针对 Binance User Data Stream 场景调整
    """
    # 业务逻辑错误 - 不触发熔断
    INSUFFICIENT_MARGIN = "INSUFFICIENT_MARGIN"
    RATE_LIMITED = "RATE_LIMITED"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    POSITION_NOT_FOUND = "POSITION_NOT_FOUND"
    ORDER_NOT_EXIST = "ORDER_NOT_EXIST"

    # 配置/权限错误 - 应该触发熔断
    BAD_API_KEY_FMT = "BAD_API_KEY_FMT"
    INVALID_API_KEY = "INVALID_API_KEY"
    API_KEY_LOCKED = "API_KEY_LOCKED"
    UNAUTHORIZED = "UNAUTHORIZED"
    NO_PLACE_ORDER_PERMISSION = "NO_PLACE_ORDER_PERMISSION"
    ACCOUNT_INACTIVE = "ACCOUNT_INACTIVE"
    ACCOUNT_IN_LIQUIDATION = "ACCOUNT_IN_LIQUIDATION"

    # 其他错误
    UNKNOWN = "UNKNOWN"


class BinanceCircuitBreaker(HLCircuitBreaker):
    """币安 KOL 账户熔断器

    继承 Hyperliquid CircuitBreaker 的核心逻辑，重写触发动作：
    - Hyperliquid: 暂停用户的跟单配置
    - Binance: 停止 KOL 账户的监控
    """

    # 不触发熔断的错误类型（与 Hyperliquid 类似）
    NON_CIRCUIT_BREAKER_ERRORS = {
        # 临时性错误 - 应该重试，不触发熔断
        BinanceCircuitBreakerErrorType.RATE_LIMITED,
        BinanceCircuitBreakerErrorType.NETWORK_TIMEOUT,

        # 业务逻辑错误 - 不是系统问题
        BinanceCircuitBreakerErrorType.INSUFFICIENT_MARGIN,
        BinanceCircuitBreakerErrorType.POSITION_NOT_FOUND,
        BinanceCircuitBreakerErrorType.ORDER_NOT_EXIST,
    }

    # Redis key 前缀
    REDIS_KEY_PREFIX = "circuit_breaker:binance:kol"

    # 熔断器配置
    DEFAULT_FAILURE_THRESHOLD = 5  # 连续5次失败触发
    HALF_OPEN_WAIT_SECONDS = 60    # 60秒后尝试恢复

    def __init__(
        self,
        failure_threshold: Optional[int] = None,
        half_open_wait_seconds: Optional[int] = None
    ):
        """初始化熔断器

        Args:
            failure_threshold: 连续失败次数阈值（默认5）
            half_open_wait_seconds: 半开状态等待秒数（默认60）
        """
        super().__init__(failure_threshold=failure_threshold or self.DEFAULT_FAILURE_THRESHOLD)
        self._half_open_wait_seconds = half_open_wait_seconds or self.HALF_OPEN_WAIT_SECONDS

    def _get_redis_key(self, kol_account_id: int, suffix: str) -> str:
        """生成 Redis key"""
        return f"{self.REDIS_KEY_PREFIX}:{kol_account_id}:{suffix}"

    def _should_trigger_circuit_breaker(self, error_type: str) -> bool:
        """判断是否应该触发熔断器

        Args:
            error_type: 错误类型字符串

        Returns:
            True 如果应该触发熔断，False 如果不应该
        """
        try:
            error_enum = BinanceCircuitBreakerErrorType(error_type)
            return error_enum not in self.NON_CIRCUIT_BREAKER_ERRORS
        except ValueError:
            # 未知错误类型，检查是否应该触发
            # 对于监控相关的关键错误，应该触发
            critical_error_types = {
                BinanceMonitorErrorType.BAD_API_KEY_FMT.value,
                BinanceMonitorErrorType.INVALID_API_KEY.value,
                BinanceMonitorErrorType.API_KEY_LOCKED.value,
                BinanceMonitorErrorType.UNAUTHORIZED.value,
                BinanceMonitorErrorType.ACCOUNT_INACTIVE.value,
                BinanceMonitorErrorType.ACCOUNT_IN_LIQUIDATION.value,
            }
            return error_type in critical_error_types

    async def record_failure(
        self,
        kol_account_id: int,
        error_type: str,
        db: Optional[Session] = None
    ) -> bool:
        """记录一次失败

        Args:
            kol_account_id: KOL 账户 ID
            error_type: 错误类型
            db: 数据库会话（可选，用于更新状态）

        Returns:
            True 如果触发了熔断，False 如果没有
        """
        if not self._should_trigger_circuit_breaker(error_type):
            logger.debug(
                f"[kol_{kol_account_id}] 错误类型 {error_type} 不触发熔断"
            )
            return False

        failures_key = self._get_redis_key(kol_account_id, "failures")
        failures = await redis_client.incr(failures_key)

        # 设置 TTL（1小时）
        await redis_client.expire(failures_key, 3600)

        # 记录最后失败信息
        await redis_client.set(
            self._get_redis_key(kol_account_id, "last_failure"),
            datetime.now(timezone.utc).isoformat()
        )
        await redis_client.set(
            self._get_redis_key(kol_account_id, "last_error"),
            error_type
        )

        logger.warning(
            f"[kol_{kol_account_id}] 连续失败 {failures}/{self._failure_threshold} 次，"
            f"错误类型: {error_type}"
        )

        if failures >= self._failure_threshold:
            await self._activate_circuit_breaker(kol_account_id, db)
            return True

        return False

    async def record_success(self, kol_account_id: int) -> None:
        """记录一次成功，重置失败计数

        Args:
            kol_account_id: KOL 账户 ID
        """
        failures_key = self._get_redis_key(kol_account_id, "failures")
        failures = await redis_client.get(failures_key)

        if failures and int(failures) > 0:
            logger.info(
                f"[kol_{kol_account_id}] 监控成功，重置失败计数 "
                f"(之前: {failures})"
            )

        await redis_client.delete(failures_key)
        await redis_client.delete(self._get_redis_key(kol_account_id, "last_error"))

        # 检查状态，如果是半开状态则恢复到关闭
        state = await redis_client.get(self._get_redis_key(kol_account_id, "state"))
        if state == CircuitBreakerState.HALF_OPEN.value:
            await redis_client.set(
                self._get_redis_key(kol_account_id, "state"),
                CircuitBreakerState.CLOSED.value
            )
            logger.info(
                f"[kol_{kol_account_id}] 从半开状态恢复到正常状态"
            )

    async def _activate_circuit_breaker(
        self,
        kol_account_id: int,
        db: Optional[Session] = None
    ) -> None:
        """激活熔断器 - 停止 KOL 账户监控

        Args:
            kol_account_id: KOL 账户 ID
            db: 数据库会话（用于更新状态）
        """
        # 设置熔断状态
        await redis_client.set(
            self._get_redis_key(kol_account_id, "state"),
            CircuitBreakerState.OPEN.value
        )
        await redis_client.set(
            self._get_redis_key(kol_account_id, "opened_at"),
            datetime.now(timezone.utc).isoformat()
        )

        # 更新数据库状态
        if db:
            await self._update_kol_status_in_db(kol_account_id, db)
        else:
            # 如果没有传入 db，创建一个新的会话

            async with database_module.AsyncSessionLocal() as session:  # type: ignore
                await self._update_kol_status_in_db(kol_account_id, session)

        logger.error(
            f"[kol_{kol_account_id}] 熔断器激活！"
            f"连续失败 {self._failure_threshold} 次，已停止监控"
        )

    async def _update_kol_status_in_db(
        self,
        kol_account_id: int,
        db: Session
    ) -> None:
        """更新 KOL 账户在数据库中的状态

        Args:
            kol_account_id: KOL 账户 ID
            db: 数据库会话（可能是 Session 或 AsyncSession）
        """
        try:
            stmt = select(BinanceKolAccount).where(
                BinanceKolAccount.id == kol_account_id
            )
            # AsyncSession 需要 await
            if hasattr(db, 'execute') and asyncio.iscoroutinefunction(db.execute):
                result = await db.execute(stmt)
            else:
                result = db.execute(stmt)
            kol_account = result.scalar_one_or_none()

            if kol_account:
                kol_account.monitor_status = "error"    # type: ignore
                last_error = await redis_client.get(
                    self._get_redis_key(kol_account_id, "last_error")
                )
                kol_account.error_message = f"熔断器激活，连续失败: {last_error}"   # type: ignore
                kol_account.last_error_at = datetime.now(timezone.utc)  # type: ignore
                kol_account.last_error_type = last_error    # type: ignore

                # AsyncSession 需要 await
                if hasattr(db, 'commit') and asyncio.iscoroutinefunction(db.commit):
                    await db.commit()
                else:
                    db.commit()
                logger.info(
                    f"[kol_{kol_account_id}] 数据库状态已更新为 error"
                )
        except Exception as e:
            logger.exception(f"[kol_{kol_account_id}] 更新数据库状态失败: {e}")
            await db.rollback()

    async def is_open(self, kol_account_id: int) -> bool:
        """检查熔断器是否打开

        Args:
            kol_account_id: KOL 账户 ID

        Returns:
            True 如果熔断器打开，False 如果关闭或半开
        """
        state = await redis_client.get(self._get_redis_key(kol_account_id, "state"))

        if not state or state == CircuitBreakerState.CLOSED.value:
            return False

        if state == CircuitBreakerState.OPEN.value:
            # 检查失败计数是否已过期（1小时后自动清零）
            failures = await redis_client.get(self._get_redis_key(kol_account_id, "failures"))
            if not failures or int(failures) == 0:
                # 失败计数已清零，自动恢复
                await redis_client.delete(self._get_redis_key(kol_account_id, "state"))
                await redis_client.delete(self._get_redis_key(kol_account_id, "opened_at"))
                logger.info(f"[kol_{kol_account_id}] 失败计数已清零，自动恢复正常状态")
                return False
            
            opened_at_str = await redis_client.get(
                self._get_redis_key(kol_account_id, "opened_at")
            )

            if opened_at_str:
                # 处理时区：确保比较的是同一时区
                try:
                    opened_at = datetime.fromisoformat(opened_at_str)
                    # 如果 opened_at 是无时区的，添加 UTC 时区
                    if opened_at.tzinfo is None:
                        opened_at = opened_at.replace(tzinfo=timezone.utc)
                    now = datetime.now(timezone.utc)
                    elapsed = (now - opened_at).total_seconds()
                except (ValueError, TypeError):
                    elapsed = float('inf')

                if elapsed > self._half_open_wait_seconds:
                    # 进入半开状态，允许一次尝试
                    await redis_client.set(
                        self._get_redis_key(kol_account_id, "state"),
                        CircuitBreakerState.HALF_OPEN.value
                    )
                    logger.info(
                        f"[kol_{kol_account_id}] 进入半开状态 "
                        f"(熔断 {elapsed:.0f} 秒后)"
                    )
                    return False  # 半开状态允许尝试

            return True  # 打开状态，阻止请求

        if state == CircuitBreakerState.HALF_OPEN.value:
            return False  # 半开状态允许请求

        return False

    async def reset(self, kol_account_id: int, db: Optional[Session] = None) -> None:
        """重置熔断器

        Args:
            kol_account_id: KOL 账户 ID
            db: 数据库会话（可选，用于更新状态）
        """
        # 获取当前状态用于日志
        failures = await redis_client.get(self._get_redis_key(kol_account_id, "failures"))
        state = await redis_client.get(self._get_redis_key(kol_account_id, "state"))

        # 删除所有相关 key
        keys_to_delete = [
            self._get_redis_key(kol_account_id, "failures"),
            self._get_redis_key(kol_account_id, "state"),
            self._get_redis_key(kol_account_id, "last_failure"),
            self._get_redis_key(kol_account_id, "last_error"),
            self._get_redis_key(kol_account_id, "opened_at"),
        ]
        for key in keys_to_delete:
            await redis_client.delete(key)

        logger.info(
            f"[kol_{kol_account_id}] 熔断器已重置 "
            f"(之前连续失败 {failures or 0} 次，状态: {state or 'CLOSED'})"
        )

        # 更新数据库状态
        if db:
            try:
                result = db.execute(
                    select(BinanceKolAccount).where(
                        BinanceKolAccount.id == kol_account_id
                    )
                )
                kol_account = result.scalar_one_or_none()
                if kol_account and kol_account.monitor_status == "error":   # type: ignore
                    kol_account.monitor_status = "stopped"  # type: ignore
                    db.commit()
            except Exception as e:
                logger.exception(f"[kol_{kol_account_id}] 重置数据库状态失败: {e}")
                await db.rollback()

    async def get_failure_count(self, kol_account_id: int) -> int:
        """获取失败计数

        Args:
            kol_account_id: KOL 账户 ID

        Returns:
            连续失败次数
        """
        failures = await redis_client.get(
            self._get_redis_key(kol_account_id, "failures")
        )
        return int(failures) if failures else 0

    async def get_state(self, kol_account_id: int) -> dict:
        """获取熔断器状态

        Args:
            kol_account_id: KOL 账户 ID

        Returns:
            状态字典
        """
        failures = await redis_client.get(
            self._get_redis_key(kol_account_id, "failures")
        )
        state = await redis_client.get(
            self._get_redis_key(kol_account_id, "state")
        )
        last_failure = await redis_client.get(
            self._get_redis_key(kol_account_id, "last_failure")
        )
        last_error = await redis_client.get(
            self._get_redis_key(kol_account_id, "last_error")
        )
        opened_at = await redis_client.get(
            self._get_redis_key(kol_account_id, "opened_at")
        )

        return {
            "kol_account_id": kol_account_id,
            "consecutive_failures": int(failures) if failures else 0,
            "state": state or CircuitBreakerState.CLOSED.value,
            "is_open": state == CircuitBreakerState.OPEN.value,
            "is_half_open": state == CircuitBreakerState.HALF_OPEN.value,
            "is_closed": not state or state == CircuitBreakerState.CLOSED.value,
            "last_failure_time": last_failure,
            "last_error_type": last_error,
            "opened_at": opened_at,
            "failure_threshold": self._failure_threshold,
        }


# 单例模式
_circuit_breaker: Optional[BinanceCircuitBreaker] = None


def get_binance_circuit_breaker() -> BinanceCircuitBreaker:
    """获取币安熔断器单例"""
    global _circuit_breaker
    if _circuit_breaker is None:
        _circuit_breaker = BinanceCircuitBreaker()
    return _circuit_breaker
