"""Typed contracts for durable conversation streaming and bounded agent tasks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Any


class ConversationEventType(StrEnum):
    RUN_STARTED = "run_started"
    ASSISTANT_DELTA = "assistant_delta"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELLED = "run_cancelled"
    RETRY_SCHEDULED = "retry_scheduled"
    TASK_STARTED = "task_started"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"


class TaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class TaskBudget:
    max_subagents: int = 4
    max_steps: int = 100

    def __post_init__(self) -> None:
        if not 0 <= self.max_subagents <= 32:
            raise ValueError("max_subagents must be between 0 and 32")
        if not 1 <= self.max_steps <= 10_000:
            raise ValueError("max_steps must be between 1 and 10,000")


@dataclass(frozen=True, slots=True)
class ConversationEvent:
    event_type: ConversationEventType
    run_id: str
    conversation_id: str
    message_id: str | None
    content: str | None = None
    payload: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class AgentTask:
    task_id: str
    run_id: str
    parent_task_id: str | None
    title: str
    state: TaskState
    step_count: int
    budget: TaskBudget
