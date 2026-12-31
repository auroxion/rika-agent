"""Immutable public records for the Aira Desktop local-store API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class SettingRecord:
    key: str
    value: Any
    revision: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class WorkspaceRecord:
    workspace_id: str
    root_path: str
    display_name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    """A named group of conversations with its own instructions and memory."""

    project_id: str
    name: str
    instruction: str
    memory: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ProjectFolderRecord:
    folder_id: str
    project_id: str
    name: str
    parent_id: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationRecord:
    conversation_id: str
    title: str
    workspace_id: str | None
    pinned_model_id: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    active_parent_message_id: str | None = None
    project_id: str | None = None
    folder_id: str | None = None
    memory_scope: str = "none"
    prompt_id: str | None = None
    #: The bot this conversation belonged to, once that bot was deleted. A dead
    #: conversation keeps its messages and refuses new turns.
    dead_bot_id: str | None = None


@dataclass(frozen=True, slots=True)
class PromptPresetRecord:
    """A saved system prompt the user can pin to a chat."""

    prompt_id: str
    name: str
    body: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    message_id: str
    conversation_id: str
    role: str
    content: str
    sequence: int
    status: str
    failure_code: str | None
    created_at: datetime
    parent_message_id: str | None = None
    archived_at: datetime | None = None
    #: The provider/model that answered, recorded when the run completes. None on
    #: messages that never reached a provider (a user turn, a cancelled run).
    model: str | None = None

@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    conversation_id: str
    status: str
    idempotency_key: str
    started_at: datetime
    updated_at: datetime
    interrupted_at: datetime | None


@dataclass(frozen=True, slots=True)
class ActivityRecord:
    event_id: str
    run_id: str
    conversation_id: str
    sequence: int
    event_type: str
    status: str
    summary: str
    payload: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class AttachmentRecord:
    attachment_id: str
    conversation_id: str
    relative_path: str
    media_type: str
    digest: str
    size_bytes: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    approval_id: str
    conversation_id: str
    capability: str
    scope: str
    decision: str
    expires_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ProviderProfileRecord:
    provider_id: str
    display_name: str
    credential_reference: str
    configuration: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ProviderRouteRecord:
    route_id: str
    conversation_id: str
    provider_id: str
    model_id: str
    reason: str
    route_sequence: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ProviderUsageRecord:
    usage_id: str
    conversation_id: str
    provider_id: str
    model_id: str
    input_tokens: int | None
    output_tokens: int | None
    certainty: str
    details: dict[str, Any]
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationTaskRecord:
    task_id: str
    run_id: str
    parent_task_id: str | None
    title: str
    state: str
    step_count: int
    max_subagents: int
    max_steps: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ScheduledTaskRecord:
    task_id: str
    name: str
    interval_seconds: int
    state: str
    next_run_at: datetime
    payload: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """One web/doc source collected for a conversation (C28)."""

    citation_id: str
    conversation_id: str
    source: str
    title: str
    url: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class WorkspaceChangeRecord:
    change_id: str
    workspace_id: str
    relative_path: str
    before_content: bytes | None
    after_content: bytes
    before_digest: str | None
    after_digest: str
    diff: str
    state: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryNodeRecord:
    node_id: str
    parent_id: str | None
    path: str
    name: str
    scope: str
    kind: str
    content: str
    metadata: dict[str, Any]
    consent_state: str
    revision: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class MemoryRevisionRecord:
    revision_id: str
    node_id: str
    revision: int
    content: str
    metadata: dict[str, Any]
    author: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryEmbeddingRecord:
    """One memory node's vector for one embedding model.

    ``revision`` is the node revision the vector was computed from, so a stale
    vector is detectable rather than silently used, and ``content_sha256`` is
    what the indexer compares before spending a request on re-embedding.
    """

    node_id: str
    model_id: str
    revision: int
    dimensions: int
    vector: tuple[float, ...]
    content_sha256: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RetryQueueRecord:
    operation_id: str
    operation_type: str
    payload: dict[str, Any]
    idempotency_key: str
    attempt_count: int
    next_attempt_at: datetime
    expires_at: datetime | None
    state: str
    lease_owner: str | None
    lease_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ConversationStateRecord:
    """Durable per-chat goal, checklist, plan, and tool-policy state (C09, C12-C14)."""

    conversation_id: str
    goal: str | None
    goal_status: str
    todos: tuple[dict[str, Any], ...]
    plan: dict[str, Any] | None
    tool_policy: dict[str, Any]
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PendingApprovalRecord:
    """One persisted structured question awaiting the user (C10)."""

    approval_id: str
    conversation_id: str
    block: dict[str, Any]
    state: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class MessageSearchHit:
    """One keyword-search hit with a bounded snippet (C27)."""

    message_id: str
    conversation_id: str
    role: str
    sequence: int
    snippet: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class BotRegistrationRecord:
    """One configured bot. The token itself is never stored, only its reference."""

    bot_id: str
    name: str
    username: str
    transport: str
    token_reference: str
    agent_name: str
    instruction: str
    skill_ids: tuple[str, ...]
    owner_ids: tuple[int, ...]
    enabled: bool
    group_reply_mode: str
    created_at: datetime
    updated_at: datetime
    #: "shared" reads and writes the memory of the Aira the user chats with;
    #: "independent" keeps a memory of its own, sealed in both directions.
    memory_mode: str = "shared"


@dataclass(frozen=True, slots=True)
class BotLogRecord:
    """One recorded bot exchange, for the in-app bot console."""

    log_id: str
    bot_id: str
    direction: str
    method: str
    payload: dict[str, Any]
    at: datetime
