import asyncio

from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_client
from app.services.hyperliquid.funding.workflow_service import WalletActivationWorkflowService
from app.services.hyperliquid.funding.activation_service import WalletActivationService
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class WalletActivationJobRunner:
    """资金钱包激活后台执行器。

    这一层只负责后台调度，不负责具体步骤实现：
    1. 为每个资金钱包加 Redis 锁，避免并发重复执行。
    2. 使用独立数据库会话加载 job，并交给 workflow 推进。
    3. 接口层只负责入队，真正执行在后台完成。
    """

    LOCK_KEY_PREFIX = "hl:funding:activation:wallet"
    LOCK_TTL_SECONDS = 15 * 60
    RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""

    @classmethod
    def enqueue(cls, job_id: int) -> None:
        """把激活任务放到后台执行。"""
        asyncio.create_task(cls.run_job(job_id))

    @classmethod
    async def run_job(cls, job_id: int) -> None:
        """后台执行单个激活任务。"""
        async with AsyncSessionLocal() as db:
            activation_service = WalletActivationService(db)
            job = await activation_service.get_job_for_worker(job_id)
            if not job:
                logger.warning("激活任务不存在，跳过执行: job_id=%s", job_id)
                return

            wallet_id = job.wallet_id
            lock_key = f"{cls.LOCK_KEY_PREFIX}:{wallet_id}"
            lock_value = str(job_id)
            lock_acquired = await cls._acquire_lock(lock_key, lock_value)
            if not lock_acquired:
                logger.info("资金钱包激活任务已有执行中实例，跳过重复触发: job_id=%s wallet_id=%s", job_id, wallet_id)
                return

            try:
                workflow_service = WalletActivationWorkflowService(db)
                await workflow_service.run_job(job)
            except Exception:
                logger.exception("后台执行资金钱包激活任务失败: job_id=%s wallet_id=%s", job_id, wallet_id)
            finally:
                await cls._release_lock(lock_key, lock_value)

    @classmethod
    async def _acquire_lock(cls, lock_key: str, lock_value: str) -> bool:
        """尝试获取资金钱包级别的激活锁。"""
        if redis_client.redis_client is None:
            logger.error("Redis 未初始化，无法执行资金钱包激活任务: lock_key=%s", lock_key)
            return False
        return bool(await redis_client.set(lock_key, lock_value, nx=True, ex=cls.LOCK_TTL_SECONDS))

    @classmethod
    async def _release_lock(cls, lock_key: str, lock_value: str) -> None:
        """释放资金钱包级别的激活锁。"""
        if redis_client.redis_client is None:
            return
        await redis_client.redis_client.eval(cls.RELEASE_LOCK_LUA, 1, lock_key, lock_value)
