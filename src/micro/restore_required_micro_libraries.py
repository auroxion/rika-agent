from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parent


def write(relative: str, content: str) -> None:
    path = ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(content).lstrip(), encoding="utf-8")


BUILD = '''
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "{name}"
version = "0.1.0"
description = "Aira Desktop recovered released contract"
requires-python = ">=3.11"
{dependencies}

[tool.setuptools]
package-dir = {{"" = "src"}}

[tool.setuptools.packages.find]
where = ["src"]
'''

write("activity-journal/pyproject.toml", BUILD.format(name="activity-journal", dependencies='dependencies = ["pydantic>=2,<3"]'))
write("activity-journal/src/activity_journal/__init__.py", '''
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
''')

write("chat-machine-coordinator/pyproject.toml", BUILD.format(name="chat-machine-coordinator", dependencies='dependencies = []'))
write("chat-machine-coordinator/src/chat_machine_coordinator/__init__.py", '''
from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class MachineBindingState(StrEnum):
    NONE = "none"
    REQUESTED = "requested"
    ATTACHED = "attached"

@dataclass(frozen=True)
class MachineBinding:
    chat_id: str
    state: MachineBindingState
    request_id: str | None = None
    machine_id: str | None = None

class ChatMachineCoordinator:
    def __init__(self) -> None:
        self._bindings: dict[str, MachineBinding] = {}
    def binding(self, chat_id: str) -> MachineBinding:
        return self._bindings.get(chat_id, MachineBinding(chat_id=chat_id, state=MachineBindingState.NONE))
    def request(self, chat_id: str, request_id: str) -> MachineBinding:
        if self.binding(chat_id).state is not MachineBindingState.NONE:
            raise ValueError("machine binding already exists for chat")
        binding = MachineBinding(chat_id=chat_id, state=MachineBindingState.REQUESTED, request_id=request_id)
        self._bindings[chat_id] = binding
        return binding
    def attach_approved(self, chat_id: str, request_id: str, machine_id: str) -> MachineBinding:
        binding = self.binding(chat_id)
        if binding.state is not MachineBindingState.REQUESTED or binding.request_id != request_id:
            raise ValueError("machine approval does not match active request")
        attached = MachineBinding(chat_id=chat_id, state=MachineBindingState.ATTACHED, request_id=request_id, machine_id=machine_id)
        self._bindings[chat_id] = attached
        return attached
''')

write("command-router/pyproject.toml", BUILD.format(name="command-router", dependencies='dependencies = []'))
write("command-router/src/command_router/__init__.py", '''
from __future__ import annotations
from dataclasses import dataclass

_ALLOWED = frozenset({"plan", "skills", "mcp", "shell", "tasks"})
class CommandError(ValueError):
    pass
@dataclass(frozen=True)
class Command:
    name: str
    arguments: str

def parse(text: str) -> Command | None:
    candidate = text.strip()
    if not candidate.startswith("/"):
        return None
    body = candidate[1:]
    if not body or body.startswith("/"):
        raise CommandError("A slash command name is required")
    name, _, arguments = body.partition(" ")
    if name not in _ALLOWED:
        raise CommandError(f"Unsupported slash command: /{name}")
    return Command(name=name, arguments=arguments.strip())
''')

write("work-trace-projection/pyproject.toml", BUILD.format(name="work-trace-projection", dependencies='dependencies = []'))
write("work-trace-projection/src/work_trace_projection/__init__.py", '''
from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class WorkTraceProjection:
    sequence: int
    summary: str
    kind: str
    terminal_preview_available: bool

def compact(event: object) -> WorkTraceProjection:
    kind = getattr(getattr(event, "kind", "unknown"), "value", str(getattr(event, "kind", "unknown")))
    return WorkTraceProjection(sequence=int(getattr(event, "sequence")), summary=str(getattr(event, "display_summary")), kind=kind, terminal_preview_available=kind == "terminal_output")
''')

write("terminal-session-broker/pyproject.toml", BUILD.format(name="terminal-session-broker", dependencies='dependencies = ["pydantic>=2,<3"]'))
write("terminal-session-broker/src/terminal_session_broker/__init__.py", '''
from .core import TerminalBrokerError, TerminalPreview, TerminalSession, TerminalSessionBroker, TerminalState
__all__ = ["TerminalBrokerError", "TerminalPreview", "TerminalSession", "TerminalSessionBroker", "TerminalState"]
''')

print("Restored bridge-required micro-library source contracts.")
