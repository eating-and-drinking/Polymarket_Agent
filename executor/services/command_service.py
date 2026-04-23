"""Executor command service for task lifecycle and order submission."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from executor.errors import ExecutorTaskConflictError, ExecutorTaskNotFoundError
from executor.models.account import ExecutorAccount
from executor.models.event import ExecutorEvent
from executor.models.task import ExecutorTask
from executor.provider.polymarket import ExecutorPolymarketProvider
from executor.runtime.manager import ExecutorRuntimeManager
from executor.schemas.order import ExecutorOrderSubmitRequest, ExecutorOrderSubmitResponse
from executor.schemas.task import (
    ExecutorTaskCommandRequest,
    ExecutorTaskCommandResponse,
    ExecutorTaskDecommissionRequest,
)


class ExecutorCommandService:
    """Command service for executor task lifecycle and order submission."""

    def __init__(self, db=None, event_service=None, runtime_manager=None, provider=None):
        self.db = db
        self.event_service = event_service
        self.runtime_manager = runtime_manager or ExecutorRuntimeManager()
        self.provider = provider or ExecutorPolymarketProvider()

    async def start_task(
        self,
        execution_task_id: str,
        payload: ExecutorTaskCommandRequest,
    ) -> ExecutorTaskCommandResponse:
        task, _ = await self._load_task_and_account(execution_task_id)
        if self.db is not None and task is None:
            raise ExecutorTaskNotFoundError("execution_task_not_found")
        if task is not None:
            task.execution_status = "active"
            await self.db.commit()
        await self.runtime_manager.start_task(execution_task_id)
        if self.event_service is not None:
            await self.event_service.append_event(
                {
                    "event_id": f"evt:{payload.idempotency_key}",
                    "idempotency_key": payload.idempotency_key,
                    "user_id": payload.user_id,
                    "kelly_task_id": payload.kelly_task_id,
                    "execution_task_id": execution_task_id,
                    "event_type": "execution_task.accepted",
                    "event_status": "accepted",
                    "occurred_at": datetime.now(UTC),
                    "payload": {},
                    "error": None,
                }
            )
        return ExecutorTaskCommandResponse(
            request_id=payload.idempotency_key,
            execution_task_id=execution_task_id,
            execution_status="accepted",
            accepted=True,
            idempotent_replay=False,
        )

    async def stop_task(
        self,
        execution_task_id: str,
        payload: ExecutorTaskCommandRequest,
    ) -> ExecutorTaskCommandResponse:
        task, _ = await self._load_task_and_account(execution_task_id)
        if self.db is not None and task is None:
            raise ExecutorTaskNotFoundError("execution_task_not_found")
        if task is not None:
            task.execution_status = "paused"
            await self.db.commit()
        await self.runtime_manager.stop_task(execution_task_id)
        if self.event_service is not None:
            await self.event_service.append_event(
                {
                    "event_id": f"evt:{payload.idempotency_key}",
                    "idempotency_key": payload.idempotency_key,
                    "user_id": payload.user_id,
                    "kelly_task_id": payload.kelly_task_id,
                    "execution_task_id": execution_task_id,
                    "event_type": "execution_task.paused",
                    "event_status": "paused",
                    "occurred_at": datetime.now(UTC),
                    "payload": {},
                    "error": None,
                }
            )
        return ExecutorTaskCommandResponse(
            request_id=payload.idempotency_key,
            execution_task_id=execution_task_id,
            execution_status="paused",
            accepted=True,
            idempotent_replay=False,
        )

    async def decommission_task(
        self,
        execution_task_id: str,
        payload: ExecutorTaskDecommissionRequest,
    ) -> ExecutorTaskCommandResponse:
        task, _ = await self._load_task_and_account(execution_task_id)
        if self.db is not None and task is None:
            raise ExecutorTaskNotFoundError("execution_task_not_found")
        if task is not None:
            task.execution_status = "terminated"
            task.tombstoned_at = datetime.now(UTC)
            await self.db.commit()
        if self.event_service is not None:
            await self.event_service.append_event(
                {
                    "event_id": f"evt:{payload.idempotency_key}",
                    "idempotency_key": payload.idempotency_key,
                    "user_id": payload.user_id,
                    "kelly_task_id": payload.kelly_task_id,
                    "execution_task_id": execution_task_id,
                    "event_type": "execution_task.terminated",
                    "event_status": "terminated",
                    "occurred_at": datetime.now(UTC),
                    "payload": {"close_positions_requested": payload.close_positions_requested},
                    "error": None,
                }
            )
        return ExecutorTaskCommandResponse(
            request_id=payload.idempotency_key,
            execution_task_id=execution_task_id,
            execution_status="terminated",
            accepted=True,
            idempotent_replay=False,
        )

    async def submit_order(
        self,
        execution_task_id: str,
        payload: ExecutorOrderSubmitRequest,
    ) -> ExecutorOrderSubmitResponse:
        task, account = await self._load_task_and_account(execution_task_id)
        if self.db is not None and task is None:
            raise ExecutorTaskNotFoundError("execution_task_not_found")
        if task is not None and (
            str(getattr(task, "execution_status", "")) == "terminated"
            or getattr(task, "tombstoned_at", None) is not None
        ):
            raise ExecutorTaskConflictError("execution_task_conflict")

        existing_submission = await self._find_existing_order_submission(
            execution_task_id,
            payload.idempotency_key,
        )
        if existing_submission is not None:
            return ExecutorOrderSubmitResponse(
                request_id=payload.idempotency_key,
                execution_task_id=execution_task_id,
                accepted=True,
                execution_status="accepted",
                idempotent_replay=True,
            )

        if self.event_service is not None:
            await self.event_service.append_event(
                {
                    "event_id": f"evt:{payload.idempotency_key}:queued",
                    "idempotency_key": f"{payload.idempotency_key}:queued",
                    "user_id": payload.user_id,
                    "kelly_task_id": payload.kelly_task_id,
                    "execution_task_id": execution_task_id,
                    "event_type": "copy_trade.queued",
                    "event_status": "pending",
                    "occurred_at": datetime.now(UTC),
                    "payload": {
                        **payload.order.model_dump(mode="json"),
                        "source": payload.source,
                    },
                    "error": None,
                }
            )

        provider_payload = {
            "idempotency_key": payload.idempotency_key,
            "user_id": payload.user_id,
            "kelly_task_id": payload.kelly_task_id,
            "source": payload.source,
            "order": payload.order.model_dump(mode="json"),
        }
        provider_result = await self.provider.submit_order(
            execution_task_id,
            provider_payload,
            account_snapshot=None if account is None else account.account_snapshot,
        )

        if self.event_service is not None:
            await self.event_service.append_event(
                {
                    "event_id": f"evt:{payload.idempotency_key}:submitted",
                    "idempotency_key": f"{payload.idempotency_key}:submitted",
                    "user_id": payload.user_id,
                    "kelly_task_id": payload.kelly_task_id,
                    "execution_task_id": execution_task_id,
                    "event_type": "copy_trade.submitted",
                    "event_status": "submitted",
                    "occurred_at": datetime.now(UTC),
                    "payload": {
                        **payload.order.model_dump(mode="json"),
                        "source": payload.source,
                        "order_id": provider_result.get("order_id"),
                    },
                    "error": None,
                }
            )
            order_id = provider_result.get("order_id")
            if order_id:
                detail = await self.provider.get_order(
                    execution_task_id,
                    order_id=str(order_id),
                    account_snapshot=None if account is None else account.account_snapshot,
                )
                if str(detail.get("status", "")).upper() == "MATCHED":
                    await self.event_service.append_event(
                        {
                            "event_id": f"evt:{payload.idempotency_key}:executed",
                            "idempotency_key": f"{payload.idempotency_key}:executed",
                            "user_id": payload.user_id,
                            "kelly_task_id": payload.kelly_task_id,
                            "execution_task_id": execution_task_id,
                            "event_type": "copy_trade.executed",
                            "event_status": "completed",
                            "occurred_at": datetime.now(UTC),
                            "payload": {
                                **payload.order.model_dump(mode="json"),
                                "source": payload.source,
                                "order_id": order_id,
                                "tx_hash": provider_result.get("tx_hash"),
                                "price": provider_result.get("executed_price"),
                                "size": provider_result.get("executed_size"),
                                "size_matched": detail.get("size_matched"),
                                "order_status": detail.get("status"),
                                "market": detail.get("market"),
                                "outcome": detail.get("outcome"),
                            },
                            "error": None,
                        }
                    )
        return ExecutorOrderSubmitResponse(
            request_id=payload.idempotency_key,
            execution_task_id=execution_task_id,
            accepted=True,
            execution_status="accepted",
            idempotent_replay=False,
        )

    async def _find_existing_order_submission(
        self,
        execution_task_id: str,
        idempotency_key: str,
    ) -> ExecutorEvent | None:
        if self.db is None:
            return None
        result = await self.db.execute(
            select(ExecutorEvent).where(
                ExecutorEvent.execution_task_id == execution_task_id,
                ExecutorEvent.idempotency_key.in_(
                    [
                        f"{idempotency_key}:submitted",
                        f"{idempotency_key}:executed",
                    ]
                ),
            )
        )
        return result.scalar_one_or_none()

    async def _load_task_and_account(self, execution_task_id: str) -> tuple[ExecutorTask | None, ExecutorAccount | None]:
        if self.db is None:
            return None, None
        task_result = await self.db.execute(
            select(ExecutorTask).where(ExecutorTask.execution_task_id == execution_task_id)
        )
        task = task_result.scalar_one_or_none()
        if task is None:
            return None, None
        account_result = await self.db.execute(
            select(ExecutorAccount).where(ExecutorAccount.execution_account_id == task.execution_account_id)
        )
        account = account_result.scalar_one_or_none()
        return task, account
