import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import time
from typing import Optional

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.hyperliquid_models import CopyExecutionMode, CopyStatus, HLCopyConfig, HLUserWallet, HLWalletAuthStatus
from app.services.hyperliquid.funding.activation_service import WalletActivationService
from app.services.hyperliquid.funding.builder_fee_service import BuilderFeeService
from app.services.hyperliquid.funding.job_runner import WalletActivationJobRunner
from app.utils.logger import setup_logger

logger = setup_logger(__name__)


class WalletActivationWorkerService:
    """资金钱包激活后台 Worker。

    这个 Worker 只负责两件事：
    1. 启动时恢复 pending/running 的激活任务。
    2. 低频对账 Builder Fee 远端状态，并回写本地授权状态。

    激活任务不会再通过定时轮询反复扫描；正常流程由接口在创建任务后显式调度。
    """

    DEFAULT_SCAN_LIMIT = 100

    # Builder Fee 对账固定按分钟节奏执行，每分钟只处理一小批钱包，
    # 并在批次内顺序摊开，避免请求集中打到同一时刻。
    BUILDER_FEE_RECONCILE_INTERVAL_SECONDS = 60
    BUILDER_FEE_RECONCILE_BATCH_SIZE = 3
    BUILDER_FEE_RECHECK_INTERVAL_SECONDS = 600

    def __init__(self):
        self._builder_fee_task: Optional[asyncio.Task] = None
        self._job_tasks: dict[int, asyncio.Task] = {}
        self._builder_fee_reconcile_cursor = 0

    async def start(self) -> None:
        """启动 Worker。"""
        if self._builder_fee_task and not self._builder_fee_task.done():
            return

        await self.scan_once()
        self._builder_fee_task = asyncio.create_task(self._builder_fee_loop())
        logger.info("资金钱包激活 Worker 已启动")

    async def stop(self) -> None:
        """停止 Worker，并等待任务结束。"""
        if self._builder_fee_task:
            self._builder_fee_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._builder_fee_task
            self._builder_fee_task = None

        tasks = list(self._job_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._job_tasks.clear()
        logger.info("资金钱包激活 Worker 已停止")

    async def scan_once(self, limit: int = DEFAULT_SCAN_LIMIT) -> int:
        """启动后主动恢复一批未完成的激活任务。"""
        async with AsyncSessionLocal() as db:
            job_ids = await WalletActivationService(db).list_recoverable_job_ids(limit=limit)

        scheduled_count = 0
        for job_id in job_ids:
            if self._schedule_job(job_id):
                scheduled_count += 1

        if scheduled_count:
            logger.info("资金钱包激活 Worker 已恢复任务 count=%s", scheduled_count)
        return scheduled_count

    def schedule_job(self, job_id: int) -> bool:
        """显式调度单个激活任务。"""
        return self._schedule_job(job_id)

    async def reconcile_builder_fee_once(self, limit: int = BUILDER_FEE_RECONCILE_BATCH_SIZE) -> int:
        """对一批活跃配置绑定的钱包执行 Builder Fee 对账。"""
        async with AsyncSessionLocal() as db:
            wallet_rows = await self._load_wallets_for_builder_fee_reconcile(db=db, limit=limit)
            if not wallet_rows and self._builder_fee_reconcile_cursor > 0:
                self._builder_fee_reconcile_cursor = 0
                wallet_rows = await self._load_wallets_for_builder_fee_reconcile(db=db, limit=limit)

        if not wallet_rows:
            return 0

        builder_fee_service = BuilderFeeService()
        spacing_seconds = self.BUILDER_FEE_RECONCILE_INTERVAL_SECONDS / max(len(wallet_rows), 1)

        for index, wallet_row in enumerate(wallet_rows):
            wallet_id = self._get_wallet_row_value(wallet_row, "wallet_id", "id")
            wallet_address = self._get_wallet_row_value(wallet_row, "wallet_address")
            try:
                approval_status = await builder_fee_service.get_builder_fee_status(wallet_address)
            except Exception:
                logger.exception(
                    "Builder Fee 对账失败 wallet_id=%s wallet_address=%s",
                    wallet_id,
                    wallet_address,
                )
            else:
                await self._update_builder_fee_reconcile_result(
                    wallet_id=wallet_id,
                    wallet_address=wallet_address,
                    is_active=approval_status.is_active,
                )

            if index < len(wallet_rows) - 1:
                await asyncio.sleep(spacing_seconds)

        self._builder_fee_reconcile_cursor = self._get_wallet_row_value(wallet_rows[-1], "wallet_id", "id")
        return len(wallet_rows)

    async def _builder_fee_loop(self) -> None:
        """后台低频对账 Builder Fee。"""
        while True:
            started_at = time.monotonic()
            try:
                scanned_count = await self.reconcile_builder_fee_once(limit=self.BUILDER_FEE_RECONCILE_BATCH_SIZE)
                if scanned_count:
                    logger.debug("Builder Fee 对账完成 scanned=%s", scanned_count)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Builder Fee 对账任务失败")

            elapsed = time.monotonic() - started_at
            await asyncio.sleep(max(0, self.BUILDER_FEE_RECONCILE_INTERVAL_SECONDS - elapsed))

    def _schedule_job(self, job_id: int) -> bool:
        """为激活任务创建后台执行协程。"""
        task = self._job_tasks.get(job_id)
        if task and not task.done():
            return False

        task = asyncio.create_task(self._run_job(job_id))
        self._job_tasks[job_id] = task
        task.add_done_callback(lambda _: self._job_tasks.pop(job_id, None))
        return True

    async def _run_job(self, job_id: int) -> None:
        """执行单个激活任务。"""
        await WalletActivationJobRunner.run_job(job_id)

    async def _update_builder_fee_reconcile_result(self, wallet_id: int, wallet_address: str, is_active: bool) -> None:
        """回写单个钱包的 Builder Fee 对账结果。"""
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(HLWalletAuthStatus).where(HLWalletAuthStatus.wallet_id == wallet_id).limit(1)
            )
            auth_status = result.scalar_one_or_none()
            if not auth_status:
                return

            auth_status.builder_fee_checked_at = datetime.now(timezone.utc)
            if not is_active:
                self._mark_builder_fee_revoked(auth_status)
                logger.warning(
                    "Builder Fee 已失效，已回写本地授权状态 wallet_id=%s wallet_address=%s",
                    wallet_id,
                    wallet_address,
                )
            await db.commit()

    async def _load_wallets_for_builder_fee_reconcile(self, db, limit: int) -> list[dict[str, object]]:
        """加载一批需要对账的钱包。

        这里只扫描仍被活跃 Hyperliquid Agent 跟单配置绑定的钱包，
        避免对无活跃业务的钱包浪费 Hyperliquid 权重。
        同时跳过刚检查过的钱包，减少重复远端查询与日志噪音。
        """
        checked_before = datetime.now(timezone.utc) - timedelta(seconds=self.BUILDER_FEE_RECHECK_INTERVAL_SECONDS)
        result = await db.execute(
            select(HLUserWallet.id, HLUserWallet.wallet_address)
            .distinct(HLUserWallet.id)
            .join(HLWalletAuthStatus, HLWalletAuthStatus.wallet_id == HLUserWallet.id)
            .join(HLCopyConfig, HLCopyConfig.funding_wallet_id == HLUserWallet.id)
            .where(
                HLUserWallet.id > self._builder_fee_reconcile_cursor,
                HLUserWallet.is_active.is_(True),
                HLWalletAuthStatus.all_authorized.is_(True),
                (
                    HLWalletAuthStatus.builder_fee_checked_at.is_(None)
                    | (HLWalletAuthStatus.builder_fee_checked_at <= checked_before)
                ),
                HLCopyConfig.status == CopyStatus.ACTIVE.value,
                HLCopyConfig.execution_mode == CopyExecutionMode.HYPERLIQUID_AGENT.value,
                HLCopyConfig.activation_required_snapshot.is_(True),
                HLCopyConfig.funding_wallet_id.isnot(None),
            )
            .order_by(HLUserWallet.id.asc())
            .limit(limit)
        )
        return [{"wallet_id": row.id, "wallet_address": row.wallet_address} for row in result.all()]

    @staticmethod
    def _mark_builder_fee_revoked(auth_status: HLWalletAuthStatus) -> None:
        """远端 Builder Fee 失效后，回写本地授权状态。"""
        auth_status.builder_fee_done = False
        auth_status.all_authorized = False
        auth_status.activation_status = "idle"
        auth_status.error_step = "builder_fee"
        auth_status.error_message = "Builder Fee 授权已失效，请重新激活资金钱包"

    @staticmethod
    def _get_wallet_row_value(wallet_row, *keys):
        """兼容轻量查询字典结果和测试里使用的对象结果。"""
        if isinstance(wallet_row, dict):
            for key in keys:
                if key in wallet_row:
                    return wallet_row[key]
        else:
            for key in keys:
                if hasattr(wallet_row, key):
                    return getattr(wallet_row, key)
        raise KeyError(f"钱包对账结果缺少字段: {keys}")


_wallet_activation_worker_service: Optional[WalletActivationWorkerService] = None


def get_wallet_activation_worker_service() -> WalletActivationWorkerService:
    """获取资金钱包激活 Worker 单例。"""
    global _wallet_activation_worker_service
    if _wallet_activation_worker_service is None:
        _wallet_activation_worker_service = WalletActivationWorkerService()
    return _wallet_activation_worker_service
