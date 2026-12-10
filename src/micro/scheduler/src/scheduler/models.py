"""Typed opt-in local scheduler contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Mapping, Any


class ScheduleState(StrEnum):
    DISABLED = "disabled"
    ENABLED = "enabled"
    PAUSED = "paused"


@dataclass(frozen=True, slots=True)
class ScheduledTask:
    task_id: str
    name: str
    interval_seconds: int
    state: ScheduleState
    next_run_at: datetime
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ScheduledExecution:
    task_id: str
    started_at: datetime
    succeeded: bool
    detail: str | None = None
