"""Caller-driven opt-in local scheduler; no background process is started here."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from desktop_store import DesktopStore
from resilience_kit import AiraError, ErrorCode

from .models import ScheduleState, ScheduledExecution, ScheduledTask


TaskExecutor = Callable[[ScheduledTask], None]


class LocalScheduler:
    def __init__(self, store: DesktopStore, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._store = store
        self._clock = clock

    def create(self, task_id: str, name: str, interval_seconds: int, payload: dict[str, Any] | None = None) -> ScheduledTask:
        record = self._store.upsert_scheduled_task(task_id, name, interval_seconds, "disabled", self._now() + timedelta(seconds=interval_seconds), payload)
        return self._from_record(record)

    def enable(self, task_id: str, *, next_run_at: datetime | None = None) -> ScheduledTask:
        record = self._store.get_scheduled_task(task_id)
        if record is None:
            raise AiraError(ErrorCode.VALIDATION, "Scheduled task does not exist.", "scheduler", False)
        updated = self._store.upsert_scheduled_task(task_id, record.name, record.interval_seconds, "enabled", next_run_at or self._now(), record.payload)
        return self._from_record(updated)

    def pause(self, task_id: str) -> ScheduledTask:
        record = self._store.get_scheduled_task(task_id)
        if record is None:
            raise AiraError(ErrorCode.VALIDATION, "Scheduled task does not exist.", "scheduler", False)
        return self._from_record(self._store.upsert_scheduled_task(task_id, record.name, record.interval_seconds, "paused", record.next_run_at, record.payload))

    def tick(self, executor: TaskExecutor) -> tuple[ScheduledExecution, ...]:
        now = self._now()
        executions: list[ScheduledExecution] = []
        for record in self._store.due_scheduled_tasks(now):
            task = self._from_record(record)
            try:
                executor(task)
                executions.append(ScheduledExecution(task.task_id, now, True))
            except Exception:
                executions.append(ScheduledExecution(task.task_id, now, False, "Task execution failed."))
            self._store.upsert_scheduled_task(task.task_id, task.name, task.interval_seconds, "enabled", now + timedelta(seconds=task.interval_seconds), dict(task.payload))
        return tuple(executions)

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _from_record(record: Any) -> ScheduledTask:
        return ScheduledTask(record.task_id, record.name, record.interval_seconds, ScheduleState(record.state), record.next_run_at, record.payload)
