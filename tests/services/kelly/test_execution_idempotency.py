"""Tests for Kelly execution idempotency key generation."""

from app.kelly.services.execution.idempotency import build_execution_idempotency_key


def test_build_execution_idempotency_key_is_stable_for_same_business_input():
    key_a = build_execution_idempotency_key(
        "task_start",
        task_id=77,
        operation_key="status:draft->running@2026-04-22T10:10:00+00:00",
    )
    key_b = build_execution_idempotency_key(
        "task_start",
        task_id=77,
        operation_key="status:draft->running@2026-04-22T10:10:00+00:00",
    )

    assert key_a == key_b


def test_build_execution_idempotency_key_changes_when_business_input_changes():
    key_a = build_execution_idempotency_key(
        "task_order",
        task_id=77,
        operation_key="COPY_TASK(0xabc123)|tok-1|BUY|0.42|5",
    )
    key_b = build_execution_idempotency_key(
        "task_order",
        task_id=77,
        operation_key="COPY_TASK(0xabc123)|tok-1|BUY|0.43|5",
    )

    assert key_a != key_b
