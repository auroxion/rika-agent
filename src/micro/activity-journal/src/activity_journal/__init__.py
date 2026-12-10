from __future__ import annotations
from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field

class ActivityKind(StrEnum):
    PLANNING = "planning"
    FILE_READ = "file_read"
    FILE_WRITTEN = "file_written"
    MCP_CALL = "mcp_call"
    SUBAGENT_SPAWNED = "subagent_spawned"
    SUBAGENT_PROGRESS = "subagent_progress"
    APPROVAL_REQUESTED = "approval_requested"
    GUI_CLICK = "gui_click"
    GUI_TYPE = "gui_type"
    GUI_SCROLL = "gui_scroll"
    GUI_OBSERVATION = "gui_observation"
    COMPUTER_ALLOCATED = "computer_allocated"
    TERMINAL_CONNECTED = "terminal_connected"
    TERMINAL_INPUT = "terminal_input"
    TERMINAL_OUTPUT = "terminal_output"
    TOOL_REQUESTED = "tool_requested"
    ERROR = "error"
    COMPLETED = "completed"

class ActivityStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

class RunActivityEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    event_id: str = Field(min_length=1, max_length=128)
    run_id: str = Field(min_length=1, max_length=128)
    chat_id: str = Field(min_length=1, max_length=128)
    sequence: int = Field(ge=1)
    occurred_at: datetime
    kind: ActivityKind
    status: ActivityStatus
    display_summary: str = Field(min_length=1, max_length=4096)
    payload: dict[str, object] = Field(default_factory=dict)

class ActivityProjection(BaseModel):
    model_config = ConfigDict(frozen=True)
    cursor_sequence: int
    is_live: bool
    events: tuple[RunActivityEvent, ...]

class ActivityJournal:
    def __init__(self) -> None:
        self._events: list[RunActivityEvent] = []
    def append(self, event: RunActivityEvent) -> None:
        if self._events and event.sequence != self._events[-1].sequence + 1:
            raise ValueError("activity sequence must be contiguous")
        if not self._events and event.sequence != 1:
            raise ValueError("first activity sequence must be 1")
        self._events.append(event)
    def events(self) -> tuple[RunActivityEvent, ...]:
        return tuple(self._events)
    def projection(self, cursor: int | None = None) -> ActivityProjection:
        if not self._events:
            return ActivityProjection(cursor_sequence=0, is_live=True, events=())
        current = self._events[-1].sequence if cursor is None else max(1, min(cursor, self._events[-1].sequence))
        return ActivityProjection(cursor_sequence=current, is_live=current == self._events[-1].sequence, events=tuple(event for event in self._events if event.sequence <= current))
