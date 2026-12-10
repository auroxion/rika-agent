from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parent


def write(relative: str, content: str) -> None:
    path = ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(content).lstrip(), encoding="utf-8")


def package(slug: str, module: str, code: str, dependencies: str = "") -> None:
    dependency_line = f"dependencies = [{dependencies}]" if dependencies else "dependencies = []"
    write(f"{slug}/pyproject.toml", f'''
        [build-system]
        requires = ["setuptools>=68"]
        build-backend = "setuptools.build_meta"

        [project]
        name = "{slug}"
        version = "0.1.0"
        description = "Aira Desktop federation contract"
        requires-python = ">=3.11"
        {dependency_line}

        [tool.setuptools]
        package-dir = {{"" = "src"}}

        [tool.setuptools.packages.find]
        where = ["src"]
    ''')
    write(f"{slug}/README.md", f"# {slug}\n\nRecovered Aira-Desktop `0.1.0` contract package. Its public API is deliberately narrow and independently buildable.\n")
    write(f"{slug}/src/{module}/__init__.py", code)


package("protocol", "protocol", '''
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "0.1"

class EventEnvelope(BaseModel):
    """Versioned, strict transport envelope shared by Python and desktop clients."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["0.1"] = SCHEMA_VERSION
    event_id: str = Field(min_length=1, max_length=128)
    event_type: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    correlation_id: str | None = Field(default=None, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
''', '"pydantic>=2,<3"')

package("contract-testkit", "contract_testkit", '''
from __future__ import annotations
from typing import Any
from protocol import EventEnvelope

class ContractViolation(AssertionError):
    pass

def assert_event_conforms(value: Any) -> EventEnvelope:
    try:
        return EventEnvelope.model_validate(value)
    except Exception as exc:
        raise ContractViolation(str(exc)) from exc

def assert_version(event: EventEnvelope, expected: str = "0.1") -> None:
    if event.schema_version != expected:
        raise ContractViolation(f"expected schema {expected}, received {event.schema_version}")
''', '"protocol>=0.1,<0.2"')

package("module-sdk", "module_sdk", '''
from __future__ import annotations
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, field_validator

class TrustTier(StrEnum):
    CORE = "core"
    VERIFIED = "verified"
    COMMUNITY = "community"

class ModuleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    module_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")
    version: str = Field(pattern=r"^\\d+\\.\\d+\\.\\d+$")
    trust_tier: TrustTier
    capabilities: tuple[str, ...] = ()
    entrypoint: str = Field(min_length=1, max_length=256)
    @field_validator("capabilities")
    @classmethod
    def capabilities_are_unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) != len(set(value)):
            raise ValueError("capabilities must be unique")
        if any(not item or item.strip() != item for item in value):
            raise ValueError("capabilities must be non-empty normalized values")
        return value
''', '"pydantic>=2,<3"')

package("policy-kit", "policy_kit", '''
from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class CapabilityDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ESCALATE = "escalate"

@dataclass(frozen=True)
class CapabilityRequest:
    capability: str
    module_id: str
    user_approved: bool = False

@dataclass(frozen=True)
class PolicyResult:
    decision: CapabilityDecision
    reason: str

def evaluate(request: CapabilityRequest, *, granted: set[str] | frozenset[str] = frozenset(), denied: set[str] | frozenset[str] = frozenset()) -> PolicyResult:
    if request.capability in denied:
        return PolicyResult(CapabilityDecision.DENY, "capability is explicitly denied")
    if request.user_approved or request.capability in granted:
        return PolicyResult(CapabilityDecision.ALLOW, "capability is granted")
    return PolicyResult(CapabilityDecision.ESCALATE, "user approval is required")
''')

package("core", "core", '''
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
''')

package("provider-kit", "provider_kit", '''
from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class ProviderKind(StrEnum):
    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    LOCAL = "local"

@dataclass(frozen=True)
class ProviderProfile:
    provider_id: str
    kind: ProviderKind
    models: tuple[str, ...]
    credential_key: str

@dataclass(frozen=True)
class StreamChunk:
    content: str
    finished: bool = False

class ProviderRouter:
    def __init__(self) -> None:
        self._profiles: dict[str, ProviderProfile] = {}
    def register(self, profile: ProviderProfile) -> None:
        if profile.provider_id in self._profiles:
            raise ValueError("duplicate provider profile")
        self._profiles[profile.provider_id] = profile
    def route(self, model: str) -> ProviderProfile:
        matches = [profile for profile in self._profiles.values() if model in profile.models]
        if len(matches) != 1:
            raise ValueError("model must resolve to exactly one provider")
        return matches[0]
''')

package("mcp-bridge", "mcp_bridge", '''
from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class MCPTransport(StrEnum):
    STDIO = "stdio"
    SSE = "sse"

@dataclass(frozen=True)
class MCPServerSpec:
    server_id: str
    transport: MCPTransport
    command: tuple[str, ...] = ()
    url: str | None = None

def validate_server(spec: MCPServerSpec) -> MCPServerSpec:
    if spec.transport is MCPTransport.STDIO and not spec.command:
        raise ValueError("stdio MCP server requires a command")
    if spec.transport is MCPTransport.SSE and not (spec.url and spec.url.startswith(("http://", "https://"))):
        raise ValueError("SSE MCP server requires an HTTP(S) URL")
    return spec
''')

package("tool-gateway", "tool_gateway", '''
from __future__ import annotations
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    required_inputs: tuple[str, ...] = ()
    approval_required: bool = True

@dataclass(frozen=True)
class ToolInvocation:
    tool_id: str
    arguments: dict[str, Any]
    approved: bool = False

def validate_invocation(spec: ToolSpec, invocation: ToolInvocation) -> ToolInvocation:
    if spec.tool_id != invocation.tool_id:
        raise ValueError("tool identifier mismatch")
    missing = [key for key in spec.required_inputs if key not in invocation.arguments]
    if missing:
        raise ValueError(f"missing required tool inputs: {', '.join(missing)}")
    if spec.approval_required and not invocation.approved:
        raise PermissionError("tool invocation requires approval")
    return invocation
''')

package("workspace", "workspace", '''
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

@dataclass(frozen=True)
class FileSnapshot:
    relative_path: str
    digest: str
    size: int

class Workspace:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
    def resolve(self, relative_path: str) -> Path:
        candidate = (self.root / relative_path).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("workspace path escapes root")
        return candidate
    def snapshot(self, relative_path: str) -> FileSnapshot:
        path = self.resolve(relative_path)
        data = path.read_bytes()
        return FileSnapshot(relative_path=str(path.relative_to(self.root)), digest=sha256(data).hexdigest(), size=len(data))
''')

package("agent-runtime", "agent_runtime", '''
from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class AgentBudget:
    max_steps: int
    max_subagents: int
    def __post_init__(self) -> None:
        if self.max_steps < 1 or self.max_subagents < 0:
            raise ValueError("budget limits must be non-negative and include one step")

class AgentRuntime:
    def __init__(self, budget: AgentBudget) -> None:
        self.budget = budget
        self.steps = 0
        self.subagents = 0
    def consume_step(self) -> None:
        if self.steps >= self.budget.max_steps:
            raise RuntimeError("task step budget exhausted")
        self.steps += 1
    def spawn_subagent(self) -> int:
        if self.subagents >= self.budget.max_subagents:
            raise RuntimeError("subagent budget exhausted")
        self.subagents += 1
        return self.subagents
''')

package("memory", "memory", '''
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone

@dataclass(frozen=True)
class MemoryEntry:
    task_id: str
    key: str
    value: str
    created_at: datetime

class TaskMemory:
    def __init__(self) -> None:
        self._entries: dict[str, list[MemoryEntry]] = {}
    def remember(self, task_id: str, key: str, value: str) -> MemoryEntry:
        entry = MemoryEntry(task_id, key, value, datetime.now(timezone.utc))
        self._entries.setdefault(task_id, []).append(entry)
        return entry
    def recall(self, task_id: str) -> tuple[MemoryEntry, ...]:
        return tuple(self._entries.get(task_id, ()))
''')

package("observability", "observability", '''
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
import re

_SECRET = re.compile(r"(?i)(api[_-]?key|token|secret|password)\\s*[:=]\\s*[^\\s,;]+")

def redact(text: str) -> str:
    return _SECRET.sub(lambda match: match.group(1) + "=[REDACTED]", text)

@dataclass(frozen=True)
class ObservationRecord:
    category: str
    message: str
    occurred_at: datetime
    @classmethod
    def create(cls, category: str, message: str) -> "ObservationRecord":
        return cls(category=category, message=redact(message), occurred_at=datetime.now(timezone.utc))
''')

package("computer-driver", "computer_driver", '''
from __future__ import annotations
from dataclasses import dataclass
import sys

@dataclass(frozen=True)
class MachineHandle:
    machine_id: str
    platform: str = "linux"

class LinuxMachineAdapter:
    def available(self) -> bool:
        return sys.platform.startswith("linux")
    def attach(self, machine_id: str) -> MachineHandle:
        if not self.available():
            raise RuntimeError("Aira-Computer is available only on Linux")
        if not machine_id:
            raise ValueError("machine identifier is required")
        return MachineHandle(machine_id=machine_id)
''')

package("computer-observer", "computer_observer", '''
from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class GUIActionKind(StrEnum):
    CLICK = "gui_click"
    TYPE = "gui_type"
    SCROLL = "gui_scroll"
    OBSERVATION = "gui_observation"

@dataclass(frozen=True)
class GUIAction:
    kind: GUIActionKind
    summary: str
    checkpoint: str | None = None
    x: int | None = None
    y: int | None = None
    def __post_init__(self) -> None:
        if not self.summary:
            raise ValueError("GUI action summary is required")
        if (self.x is None) != (self.y is None):
            raise ValueError("GUI coordinates must be supplied together")
''')

write("desktop-bridge/Cargo.toml", '''
[package]
name = "desktop-bridge"
version = "0.1.0"
edition = "2021"
description = "Aira Desktop local bridge/session boundary"
license = "MIT"

[lib]
name = "desktop_bridge"
path = "src/lib.rs"
''')
write("desktop-bridge/README.md", "# desktop-bridge\n\nRecovered Rust crate for local session-token and bridge endpoint contracts.\n")
write("desktop-bridge/src/lib.rs", '''
use std::fs::File;
use std::io::Read;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DesktopSession {
    pub token: String,
    pub endpoint: String,
}

pub fn session_token() -> std::io::Result<String> {
    let mut bytes = [0_u8; 24];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

pub fn local_session(port: u16) -> std::io::Result<DesktopSession> {
    Ok(DesktopSession {
        token: session_token()?,
        endpoint: format!("ws://127.0.0.1:{port}/ws"),
    })
}
''')

print("Recovered the missing Aira federation source contracts.")
