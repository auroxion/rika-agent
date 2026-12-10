"""Typed, secret-safe UI projections for the native Aira GTK frontend."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class BlockSubtype(StrEnum):
    QUESTION = "question"
    FORM = "form"
    CONFIRM = "confirm"
    CHOICE = "choice"
    PROGRESS = "progress"


class SurfaceKind(StrEnum):
    IDLE = "idle"
    TERMINAL = "terminal"
    CODE = "code"
    DIFF = "diff"
    MARKDOWN = "markdown"
    GUI = "gui"
    TOOL = "tool"
    ERROR = "error"


@dataclass(slots=True)
class Conversation:
    conversation_id: str
    title: str
    updated_at: str = ""
    pinned_model_id: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Conversation:
        return cls(
            conversation_id=str(payload["id"]),
            title=str(payload["title"]),
            updated_at=str(payload.get("updated_at") or ""),
            pinned_model_id=payload.get("pinned_model_id"),
        )


@dataclass(slots=True)
class AgentStep:
    """One agent tool invocation rendered as a collapsible step card."""

    call_id: str
    name: str
    arguments: str
    step: int
    output: str | None = None


@dataclass(slots=True)
class Block:
    """A block protocol widget rendered inline in the chat transcript.

    Sub-types: question, form, confirm, choice, progress.
    Answers are persisted as user ChatMessages.
    """

    id: str
    subtype: BlockSubtype
    payload: dict[str, Any]
    answered: bool = False

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Block:
        block = payload.get("block") if isinstance(payload.get("block"), dict) else payload
        raw_id = str(block.get("id") or "")
        raw_type = str(block.get("type") or block.get("subtype") or "")
        inner = block.get("payload") if isinstance(block.get("payload"), dict) else {}
        subtype = BlockSubtype(raw_type) if raw_type in {item.value for item in BlockSubtype} else BlockSubtype.QUESTION
        return cls(id=raw_id, subtype=subtype, payload=dict(inner), answered=bool(block.get("answered")))

    def validate(self) -> str | None:
        if not self.id or len(self.id) > 128:
            return "block id must be 1..128 chars"
        if self.subtype == BlockSubtype.QUESTION:
            if not isinstance(self.payload.get("prompt"), str) or not str(self.payload.get("prompt")).strip():
                return "question requires prompt"
        elif self.subtype == BlockSubtype.FORM:
            fields = self.payload.get("fields")
            if not isinstance(fields, list) or not fields:
                return "form requires non-empty fields"
            for field_item in fields:
                if not isinstance(field_item, dict) or not str(field_item.get("id") or "").strip():
                    return "form field requires id"
        elif self.subtype == BlockSubtype.CONFIRM:
            if not isinstance(self.payload.get("prompt"), str) or not str(self.payload.get("prompt")).strip():
                return "confirm requires prompt"
        elif self.subtype == BlockSubtype.CHOICE:
            opts = self.payload.get("options")
            if not isinstance(opts, list) or not opts:
                return "choice requires non-empty options"
        elif self.subtype == BlockSubtype.PROGRESS:
            if not isinstance(self.payload.get("label"), str):
                return "progress requires label"
        return None


@dataclass(slots=True)
class ChatMessage:
    role: MessageRole
    content: str
    streaming: bool = False
    error: bool = False
    message_id: str | None = None
    retryable: bool = False
    failure_code: str | None = None
    block: Block | None = None


@dataclass(slots=True)
class ActivityFrame:
    sequence: int
    kind: str
    summary: str
    status: str
    payload: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_frame(cls, frame: dict[str, Any]) -> ActivityFrame:
        trace = frame.get("work_trace") if isinstance(frame.get("work_trace"), dict) else {}
        return cls(
            sequence=int(frame.get("sequence") or trace.get("sequence") or 0),
            kind=str(trace.get("kind") or frame.get("type") or "task_progress"),
            summary=str(trace.get("summary") or frame.get("summary") or "Working"),
            status=str(frame.get("status") or "running"),
            payload={key: value for key, value in frame.items() if key not in {"work_trace", "summary", "sequence", "status"}},
        )

    @property
    def surface_kind(self) -> SurfaceKind:
        if self.payload.get("terminal") or self.kind == "terminal_bytes":
            return SurfaceKind.TERMINAL
        if self.kind in {"file_written", "file_read"}:
            return SurfaceKind.CODE
        if "diff" in self.kind:
            return SurfaceKind.DIFF
        if self.kind.startswith("gui_"):
            return SurfaceKind.GUI
        if self.kind in {"error", "cancelled"}:
            return SurfaceKind.ERROR
        if self.kind in {"mcp_call", "subagent_spawned", "subagent_progress", "task_progress"}:
            return SurfaceKind.TOOL
        return SurfaceKind.IDLE


class TodoStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(slots=True)
class TodoItem:
    """One line of the pinned per-chat checklist (C12)."""

    item_id: str
    title: str
    status: TodoStatus = TodoStatus.PENDING

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> TodoItem:
        raw = str(payload.get("status") or "")
        try:
            status = TodoStatus(raw)
        except ValueError:
            status = TodoStatus.PENDING
        return cls(item_id=str(payload.get("id") or ""), title=str(payload.get("title") or ""), status=status)

    @property
    def complete(self) -> bool:
        return self.status is TodoStatus.COMPLETED


@dataclass(slots=True)
class PlanState:
    """The durable plan document plus its review state (C14)."""

    markdown: str = ""
    state: str = "draft"
    goal: str | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> PlanState | None:
        if not isinstance(payload, dict):
            return None
        markdown = str(payload.get("markdown") or "")
        if not markdown.strip():
            return None
        goal = payload.get("goal")
        return cls(
            markdown=markdown,
            state=str(payload.get("state") or "draft"),
            goal=str(goal) if isinstance(goal, str) else None,
        )

    @property
    def awaiting_review(self) -> bool:
        return self.state == "draft"

    @property
    def state_label(self) -> str:
        labels = {"draft": "Awaiting review", "approved": "Approved", "dismissed": "Dismissed"}
        return labels.get(self.state, self.state.title())


@dataclass(slots=True)
class ConversationState:
    """Durable per-chat goal, checklist, plan and tool policy (C09, C12-C14)."""

    chat_id: str = ""
    goal: str | None = None
    goal_status: str = "active"
    todos: tuple[TodoItem, ...] = ()
    plan: PlanState | None = None
    tool_policy: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> ConversationState:
        if not isinstance(payload, dict):
            return cls()
        raw_todos = payload.get("todos") if isinstance(payload.get("todos"), list) else []
        policy = payload.get("tool_policy") if isinstance(payload.get("tool_policy"), dict) else {}
        goal = payload.get("goal")
        return cls(
            chat_id=str(payload.get("chat_id") or ""),
            goal=str(goal) if isinstance(goal, str) and goal.strip() else None,
            goal_status=str(payload.get("goal_status") or "active"),
            todos=tuple(TodoItem.from_payload(item) for item in raw_todos if isinstance(item, dict)),
            plan=PlanState.from_payload(payload.get("plan")),
            tool_policy={str(key): str(value) for key, value in policy.items()},
        )

    @property
    def completed_count(self) -> int:
        return sum(1 for item in self.todos if item.complete)

    @property
    def checklist_label(self) -> str:
        if not self.todos:
            return "Checklist"
        return f"{self.completed_count}/{len(self.todos)} done"

    @property
    def goal_label(self) -> str:
        if not self.goal:
            return ""
        return f"(paused) {self.goal}" if self.goal_status != "active" else self.goal


@dataclass(slots=True)
class WorkspaceChange:
    """One applied guest-file change with its bounded unified diff (B02)."""

    change_id: str
    path: str
    state: str
    diff: str
    created_at: str = ""
    before_bytes: int | None = None
    after_bytes: int = 0
    diff_truncated: bool = False

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> WorkspaceChange:
        before = payload.get("before_bytes")
        return cls(
            change_id=str(payload.get("id") or ""),
            path=str(payload.get("path") or ""),
            state=str(payload.get("state") or "applied"),
            diff=str(payload.get("diff") or ""),
            created_at=str(payload.get("created_at") or ""),
            before_bytes=int(before) if isinstance(before, int) else None,
            after_bytes=int(payload.get("after_bytes") or 0),
            diff_truncated=bool(payload.get("diff_truncated")),
        )

    @property
    def is_creation(self) -> bool:
        return self.before_bytes is None

    @property
    def reverable(self) -> bool:
        return self.state != "reverted"

    @property
    def summary(self) -> str:
        verb = "created" if self.is_creation else "modified"
        return f"{verb} · {self.state}"


@dataclass(slots=True)
class PendingApproval:
    """One persisted structured question awaiting the user (C10 inbox)."""

    approval_id: str
    chat_id: str
    block: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    expires_at: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> PendingApproval:
        block = payload.get("block") if isinstance(payload.get("block"), dict) else {}
        return cls(
            approval_id=str(payload.get("approval_id") or block.get("id") or ""),
            chat_id=str(payload.get("conversation_id") or ""),
            block=dict(block),
            created_at=str(payload.get("created_at") or ""),
            expires_at=str(payload.get("expires_at") or ""),
        )

    @property
    def subtype(self) -> str:
        return str(self.block.get("type") or self.block.get("subtype") or "question")

    @property
    def prompt(self) -> str:
        inner = self.block.get("payload") if isinstance(self.block.get("payload"), dict) else {}
        for key in ("title", "prompt", "label"):
            value = inner.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:160]
        return self.subtype.title()


@dataclass(slots=True)
class ToolDescriptor:
    """One registered agent tool as the permission panel sees it (C09)."""

    name: str
    category: str
    timeout_seconds: int = 0
    mutates: bool = False
    approval: str = "auto"

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ToolDescriptor:
        return cls(
            name=str(payload.get("name") or ""),
            category=str(payload.get("category") or "session"),
            timeout_seconds=int(payload.get("timeout_seconds") or 0),
            mutates=bool(payload.get("mutates")),
            approval=str(payload.get("approval") or "auto"),
        )


@dataclass(slots=True)
class McpTool:
    name: str
    description: str = ""
    destructive: bool = False
    enabled: bool = True

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> McpTool:
        return cls(
            name=str(payload.get("name") or ""),
            description=str(payload.get("description") or ""),
            destructive=bool(payload.get("destructive")),
            enabled=bool(payload.get("enabled", True)),
        )


@dataclass(slots=True)
class McpServer:
    """One registered MCP server with its per-tool enablement (C25)."""

    server_id: str
    display_name: str
    transport: str = "stdio"
    endpoint: str = ""
    state: str = "stopped"
    managed: bool = False
    argv: tuple[str, ...] = ()
    disabled_tools: tuple[str, ...] = ()
    tools: tuple[McpTool, ...] = ()

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> McpServer:
        tools = payload.get("tools") if isinstance(payload.get("tools"), list) else []
        return cls(
            server_id=str(payload.get("server_id") or ""),
            display_name=str(payload.get("display_name") or payload.get("server_id") or ""),
            transport=str(payload.get("transport") or "stdio"),
            endpoint=str(payload.get("endpoint") or ""),
            state=str(payload.get("state") or "stopped"),
            managed=bool(payload.get("managed")),
            argv=tuple(str(item) for item in (payload.get("argv") or [])),
            disabled_tools=tuple(str(item) for item in (payload.get("disabled_tools") or [])),
            tools=tuple(McpTool.from_payload(item) for item in tools if isinstance(item, dict)),
        )

    @property
    def destructive_count(self) -> int:
        return sum(1 for tool in self.tools if tool.destructive)


@dataclass(slots=True)
class BackgroundJob:
    """One durable background job for the jobs panel (C22)."""

    operation_id: str
    operation_type: str = ""
    state: str = "pending"
    state_label: str = "Queued"
    attempt_count: int = 0
    chat_id: str = ""
    run_id: str = ""
    next_attempt_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    cancellable: bool = False
    retryable: bool = False

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> BackgroundJob:
        return cls(
            operation_id=str(payload.get("operation_id") or ""),
            operation_type=str(payload.get("operation_type") or ""),
            state=str(payload.get("state") or "pending"),
            state_label=str(payload.get("state_label") or payload.get("state") or "Queued"),
            attempt_count=int(payload.get("attempt_count") or 0),
            chat_id=str(payload.get("chat_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            next_attempt_at=str(payload.get("next_attempt_at") or ""),
            created_at=str(payload.get("created_at") or ""),
            updated_at=str(payload.get("updated_at") or ""),
            cancellable=bool(payload.get("cancellable")),
            retryable=bool(payload.get("retryable")),
        )


@dataclass(slots=True)
class ScheduledTask:
    """One recurring chat prompt (C23)."""

    task_id: str
    name: str = ""
    interval_seconds: int = 0
    state: str = "disabled"
    next_run_at: str = ""
    chat_id: str = ""
    prompt: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ScheduledTask:
        return cls(
            task_id=str(payload.get("task_id") or ""),
            name=str(payload.get("name") or payload.get("task_id") or ""),
            interval_seconds=int(payload.get("interval_seconds") or 0),
            state=str(payload.get("state") or "disabled"),
            next_run_at=str(payload.get("next_run_at") or ""),
            chat_id=str(payload.get("chat_id") or ""),
            prompt=str(payload.get("prompt") or ""),
        )

    @property
    def interval_label(self) -> str:
        seconds = self.interval_seconds
        if seconds and seconds % 86400 == 0:
            return f"every {seconds // 86400} d"
        if seconds and seconds % 3600 == 0:
            return f"every {seconds // 3600} h"
        if seconds and seconds % 60 == 0:
            return f"every {seconds // 60} min"
        return f"every {seconds} s" if seconds else "no interval"

    @property
    def enabled(self) -> bool:
        return self.state == "enabled"


@dataclass(slots=True)
class MemoryNode:
    """One durable memory node, flattened from the scoped tree (C26)."""

    node_id: str
    path: str
    name: str = ""
    scope: str = ""
    kind: str = "note"
    revision: int = 1
    deleted: bool = False
    content: str = ""
    consent_state: str = "approved"

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> MemoryNode:
        return cls(
            node_id=str(payload.get("node_id") or ""),
            path=str(payload.get("path") or ""),
            name=str(payload.get("name") or ""),
            scope=str(payload.get("scope") or ""),
            kind=str(payload.get("kind") or "note"),
            revision=int(payload.get("revision") or 1),
            deleted=bool(payload.get("deleted")),
            content=str(payload.get("content") or ""),
            consent_state=str(payload.get("consent_state") or "approved"),
        )

    @classmethod
    def flatten(cls, entries: Any) -> tuple[MemoryNode, ...]:
        """Flatten a nested tree payload into leaf rows, depth-first."""
        nodes: list[MemoryNode] = []
        if not isinstance(entries, list):
            return ()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            node = cls.from_payload(entry)
            if node.node_id:
                nodes.append(node)
            nodes.extend(cls.flatten(entry.get("children")))
        return tuple(nodes)


@dataclass(slots=True)
class Citation:
    """One collected web/document source (C28)."""

    citation_id: str
    source: str = ""
    title: str = ""
    url: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Citation:
        return cls(
            citation_id=str(payload.get("id") or payload.get("url") or ""),
            source=str(payload.get("source") or ""),
            title=str(payload.get("title") or payload.get("url") or ""),
            url=str(payload.get("url") or ""),
        )


@dataclass(slots=True)
class GuardNotice:
    """One collapsed agent-loop guard event (C11)."""

    reason: str
    label: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> GuardNotice:
        raw_detail = payload.get("detail") if isinstance(payload.get("detail"), dict) else {}
        reason = str(payload.get("reason") or "guard")
        return cls(
            reason=reason,
            label=str(payload.get("label") or reason.replace("_", " ").title()),
            detail={str(key): value for key, value in raw_detail.items()},
        )

    @property
    def detail_text(self) -> str:
        parts = [f"{key} = {value}" for key, value in sorted(self.detail.items()) if value not in (None, "")]
        return " · ".join(parts)


def _setting_kind(default: Any) -> str:
    """Infer the editor for a declared setting from its default value."""
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int):
        return "int"
    if isinstance(default, float):
        return "number"
    if isinstance(default, str):
        return "string"
    return "opaque"


@dataclass(slots=True)
class SettingsDefinition:
    """One declared runtime setting, rendered into a generated page (C30)."""

    key: str
    kind: str = "string"
    default: Any = None
    description: str = ""
    section: str = ""
    label: str = ""
    choices: tuple[Any, ...] = ()
    nullable: bool = False
    minimum: float | None = None
    maximum: float | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SettingsDefinition:
        default = payload.get("default")
        kind = str(payload.get("type") or payload.get("kind") or _setting_kind(default))
        choices = payload.get("choices") if isinstance(payload.get("choices"), list) else []
        minimum = payload.get("minimum")
        maximum = payload.get("maximum")
        return cls(
            key=str(payload.get("key") or ""),
            kind=kind,
            default=default,
            description=str(payload.get("description") or ""),
            section=str(payload.get("section") or ""),
            label=str(payload.get("label") or payload.get("key") or ""),
            choices=tuple(tuple(choice) if isinstance(choice, (list, tuple)) else choice for choice in choices),
            nullable=bool(payload.get("nullable", False)),
            minimum=float(minimum) if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) else None,
            maximum=float(maximum) if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) else None,
        )

    @property
    def boolean(self) -> bool:
        return self.kind in {"bool", "boolean"} or isinstance(self.default, bool)


@dataclass(slots=True)
class ProviderCatalogEntry:
    kind: str
    display_name: str
    protocol: str
    default_base_url: str | None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ProviderCatalogEntry:
        return cls(
            kind=str(payload["kind"]),
            display_name=str(payload.get("display_name") or payload["kind"]),
            protocol=str(payload.get("protocol") or "openai-compatible"),
            default_base_url=payload.get("default_base_url"),
        )


@dataclass(slots=True)
class ProviderProfile:
    provider_id: str
    display_name: str
    kind: str
    credential_reference: str
    model_ids: tuple[str, ...]
    enabled: bool

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ProviderProfile:
        models = payload.get("models") if isinstance(payload.get("models"), list) else []
        return cls(
            provider_id=str(payload["provider_id"]),
            display_name=str(payload.get("display_name") or payload["provider_id"]),
            kind=str(payload.get("kind") or ""),
            credential_reference=str(payload.get("credential_reference") or ""),
            model_ids=tuple(str(model.get("model_id")) for model in models if isinstance(model, dict) and model.get("model_id")),
            enabled=bool(payload.get("enabled", True)),
        )


@dataclass(slots=True)
class ProfileCustomization:
    display_name: str = ""
    avatar_path: str | None = None
    interests: tuple[str, ...] = ()
    base_image_path: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ProfileCustomization:
        interests = payload.get("interests") if isinstance(payload.get("interests"), list) else []
        return cls(
            display_name=str(payload.get("display_name") or ""),
            avatar_path=str(payload["avatar_path"]) if payload.get("avatar_path") else None,
            interests=tuple(str(item).strip() for item in interests if str(item).strip()),
            base_image_path=str(payload["base_image_path"]) if payload.get("base_image_path") else None,
        )

    def as_payload(self) -> dict[str, Any]:
        return {
            "display_name": self.display_name.strip(),
            "avatar_path": self.avatar_path,
            "interests": list(self.interests),
            "base_image_path": self.base_image_path,
        }
