from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Callable

class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

@dataclass(frozen=True)
class TaskEvent:
    task_id: str
    kind: str
    detail: str

@dataclass
class AiraTask:
    task_id: str
    state: TaskState = TaskState.PENDING
    events: list[TaskEvent] = field(default_factory=list)
    def transition(self, state: TaskState) -> None:
        allowed = {TaskState.PENDING: {TaskState.RUNNING, TaskState.CANCELLED}, TaskState.RUNNING: {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}, TaskState.COMPLETED: set(), TaskState.FAILED: set(), TaskState.CANCELLED: set()}
        if state not in allowed[self.state]:
            raise ValueError(f"invalid task transition: {self.state} -> {state}")
        self.state = state

class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[Callable[[TaskEvent], None]] = []
    def subscribe(self, callback: Callable[[TaskEvent], None]) -> None:
        self._subscribers.append(callback)
    def emit(self, event: TaskEvent) -> None:
        for callback in tuple(self._subscribers):
            callback(event)
