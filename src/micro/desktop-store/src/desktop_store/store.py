"""Durable, local-only SQLite repositories for Aira Desktop.

The store intentionally holds configuration references, never raw provider secrets. It is
thread-safe for one process and exposes explicit transaction boundaries so higher-level
libraries can compose durable work without silently swallowing failures.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import sqlite3
import threading
import tempfile
from array import array
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .errors import (
    CredentialBoundaryError,
    DesktopStoreError,
    StoreConcurrencyError,
    StoreIntegrityError,
    StoreMigrationError,
    StoreValidationError,
)
from .models import (
    ProjectFolderRecord,
    ProjectRecord,
    PromptPresetRecord,
    ActivityRecord,
    ApprovalRecord,
    AttachmentRecord,
    BotLogRecord,
    BotRegistrationRecord,
    CitationRecord,
    ConversationRecord,
    ConversationStateRecord,
    ConversationTaskRecord,
    MessageRecord,
    MemoryEmbeddingRecord,
    MemoryNodeRecord,
    MemoryRevisionRecord,
    MessageSearchHit,
    PendingApprovalRecord,
    ProviderProfileRecord,
    ProviderRouteRecord,
    ProviderUsageRecord,
    RetryQueueRecord,
    RunRecord,
    ScheduledTaskRecord,
    SettingRecord,
    WorkspaceChangeRecord,
    WorkspaceRecord,
)

_SCHEMA_VERSION = 19
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
# Model identifiers legitimately contain a namespace separator on OpenAI-compatible
# registries (Groq, OpenRouter, and Hugging Face all issue ``vendor/model`` ids).
_MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}$")
_SETTING_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_CREDENTIAL_VALUE_PATTERN = re.compile(
    r"(?i)(?:\bsk-[A-Za-z0-9_-]{12,}\b|\bapi[_-]?key\s*[:=]|\bbearer\s+[A-Za-z0-9._-]{12,}|\baccess[_-]?token\s*[:=]|\bsecret\s*[:=])"
)
_CREDENTIAL_KEY_PATTERN = re.compile(r"(?i)(?:api[_-]?key|secret|password|token|credential)")
#: Repeated lookups keep one SQL literal so call sites stay inside the line budget.
_BOT_USERNAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,30}[Bb][Oo][Tt]$")
_BOT_TOKEN_PATTERN = re.compile(r"\b\d{5,15}:[A-Za-z0-9_-]{30,64}\b")
_BOT_TRANSPORTS = frozenset({"telegram-polling"})
#: How a bot answers in a group: only when addressed (the default), or every
#: message it receives. A bot that replies to other people's conversation is the
#: kind of thing a user has to apologise for, so the quiet mode is the default.
_BOT_GROUP_REPLY_MODES = frozenset({"addressed", "every-message"})
#: Whether a bot reads and writes the memory of the Aira the user chats with, or
#: keeps a memory of its own. Independent memory is a wall in both directions: the
#: bot cannot read the user's chats or notes, and Aira cannot read the bot's.
_BOT_MEMORY_MODES = frozenset({"shared", "independent"})
_CONVERSATION_EXISTS_SQL = "SELECT 1 FROM conversations WHERE conversation_id = ?"
_CONVERSATION_STATE_SQL = "SELECT * FROM conversation_state WHERE conversation_id = ?"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_text(value: datetime) -> str:
    if value.tzinfo is None:
        raise StoreValidationError("datetime values must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _from_text(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise StoreValidationError("value must be JSON-serializable") from exc


def _decode(value: str) -> Any:
    return json.loads(value)


def _restrict_owner_permissions(path: Path, mode: int) -> None:
    """Apply owner-only permissions to Aira-managed local files when present."""
    if os.name != "posix" or not path.exists():
        return
    try:
        os.chmod(path, mode)
    except OSError as exc:
        raise StoreIntegrityError("could not secure local Aira data permissions") from exc


def _add_column(connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Add a column only when it is missing.

    A migration interrupted between its ``ALTER TABLE`` and its version row
    leaves a database that has the column but not the version. Re-running the
    plain statement then fails with "duplicate column name" and the store never
    opens again, which is a boot failure for a user, not a test artifact. Every
    column a migration adds goes through here, so a half-applied step is simply
    finished on the next open.
    """
    present = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    if column not in present:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _ensure_identifier(value: str, field: str) -> str:
    if not _ID_PATTERN.fullmatch(value):
        raise StoreValidationError(f"{field} must be 1-128 normalized identifier characters")
    return value


def _ensure_model_id(value: str, field: str) -> str:
    if not _MODEL_ID_PATTERN.fullmatch(value) or ".." in value:
        raise StoreValidationError(f"{field} must be a 1-128 character model identifier")
    return value


def _ensure_non_empty(value: str, field: str, maximum: int = 32_768) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise StoreValidationError(f"{field} must be a non-empty string up to {maximum} characters")
    return value


def _normalize_memory_path(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("/"):
        raise StoreValidationError("memory path must be an absolute virtual path")
    parts = [part for part in value.split("/") if part]
    if not parts:
        raise StoreValidationError("the memory root cannot be stored as a node")
    if len(parts) > 16 or any(part in {".", ".."} or not _ID_PATTERN.fullmatch(part) for part in parts):
        raise StoreValidationError("memory path contains an invalid segment")
    return "/" + "/".join(parts)


def _assert_no_credentials(value: Any, path: str = "value") -> None:
    if isinstance(value, str):
        if _CREDENTIAL_VALUE_PATTERN.search(value):
            raise CredentialBoundaryError(f"raw credential-like material is not permitted in {path}")
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized.endswith("_reference"):
                if not isinstance(child, str) or not child.startswith(("keyring://", "secret://", "env://")):
                    raise CredentialBoundaryError(f"external credential reference is invalid in {path}.{key}")
                continue
            public_limit_keys = {"max_tokens", "max_output_tokens", "context_window_tokens", "input_tokens", "output_tokens", "token_budget"}
            if normalized not in public_limit_keys and _CREDENTIAL_KEY_PATTERN.search(str(key)):
                raise CredentialBoundaryError(f"credential-like key is not permitted in {path}.{key}")
            _assert_no_credentials(child, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _assert_no_credentials(child, f"{path}[{index}]")


class DesktopStore:
    """A local SQLite database with explicit, safe persistence contracts."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._post_commit_hook: Callable[[], None] | None = None
        self._connection = self._open_connection(self.path)
        self.migrate()
        self._secure_database_files()

    @staticmethod
    def _open_connection(path: Path) -> sqlite3.Connection:
        """Open an Aira-owned SQLite database using the durable local-store profile."""
        connection = sqlite3.connect(
            path,
            check_same_thread=False,
            isolation_level=None,
            timeout=10.0,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _reopen_connection(self) -> None:
        self._connection = self._open_connection(self.path)

    def _remove_sqlite_sidecars(self) -> None:
        for sidecar in (self.path.with_name(self.path.name + "-wal"), self.path.with_name(self.path.name + "-shm")):
            if sidecar.is_symlink():
                raise StoreIntegrityError("refusing to remove symbolic-link SQLite sidecar")
            sidecar.unlink(missing_ok=True)

    def _secure_database_files(self) -> None:
        """Keep the SQLite database and WAL/SHM sidecars owner-readable only."""
        _restrict_owner_permissions(self.path, 0o600)
        _restrict_owner_permissions(self.path.with_name(self.path.name + "-wal"), 0o600)
        _restrict_owner_permissions(self.path.with_name(self.path.name + "-shm"), 0o600)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def set_post_commit_hook(self, hook: Callable[[], None] | None) -> None:
        """Install one internal durability hook invoked after each successful store transaction."""
        with self._lock:
            self._post_commit_hook = hook

    def __enter__(self) -> "DesktopStore":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide one explicit immediate SQLite transaction; nested use is forbidden."""
        if getattr(self._local, "in_transaction", False):
            raise StoreConcurrencyError("nested DesktopStore transactions are not supported")
        with self._lock:
            self._local.in_transaction = True
            committed = False
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                yield self._connection
                self._connection.execute("COMMIT")
                committed = True
            except BaseException:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
                raise
            finally:
                self._local.in_transaction = False
            if committed:
                self._secure_database_files()
                hook = self._post_commit_hook
                if hook is not None:
                    hook()

    @contextmanager
    def _migration_lock(self) -> Iterator[None]:
        """Serialize migrations across processes sharing one database file.

        The version is read outside any write transaction, so two processes that
        open a fresh database at the same moment both see version 0 and both run
        the same steps; whichever commits second hits "duplicate column name" and
        its store never opens. The database file's own lock cannot cover this,
        because ``executescript`` commits any open transaction before it runs, so
        the whole sequence is guarded by an exclusive lock on a sibling file.
        """
        lock_path = self.path.with_name(self.path.name + ".migrate-lock")
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def migrate(self) -> int:
        """Apply all known monotonic migrations and return the resulting schema version."""
        with self._lock, self._migration_lock():
            self._connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            current_row = self._connection.execute("SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations").fetchone()
            current = int(current_row["version"])
            if current > _SCHEMA_VERSION:
                raise StoreMigrationError("database schema is newer than this Aira Desktop version")
            if current == _SCHEMA_VERSION:
                return current
            try:
                if current < 1:
                    self._migration_1(self._connection, _to_text(_now()))
                    current = 1
                if current < 2:
                    self._migration_2(self._connection, _to_text(_now()))
                    current = 2
                if current < 3:
                    self._migration_3(self._connection, _to_text(_now()))
                    current = 3
                if current < 4:
                    self._migration_4(self._connection, _to_text(_now()))
                    current = 4
                if current < 5:
                    self._migration_5(self._connection, _to_text(_now()))
                    current = 5
                if current < 6:
                    self._migration_6(self._connection, _to_text(_now()))
                    current = 6
                if current < 7:
                    self._migration_7(self._connection, _to_text(_now()))
                    current = 7
                if current < 8:
                    self._migration_8(self._connection, _to_text(_now()))
                    current = 8
                if current < 9:
                    self._migration_9(self._connection, _to_text(_now()))
                    current = 9
                if current < 10:
                    self._migration_10(self._connection, _to_text(_now()))
                    current = 10
                if current < 11:
                    self._migration_11(self._connection, _to_text(_now()))
                    current = 11
                if current < 12:
                    self._migration_12(self._connection, _to_text(_now()))
                    current = 12
                if current < 13:
                    self._migration_13(self._connection, _to_text(_now()))
                    current = 13
                if current < 14:
                    self._migration_14(self._connection, _to_text(_now()))
                    current = 14
                if current < 15:
                    self._migration_15(self._connection, _to_text(_now()))
                    current = 15
                if current < 16:
                    self._migration_16(self._connection, _to_text(_now()))
                    current = 16
                if current < 17:
                    self._migration_17(self._connection, _to_text(_now()))
                    current = 17
                if current < 18:
                    self._migration_18(self._connection, _to_text(_now()))
                    current = 18
                if current < 19:
                    self._migration_19(self._connection, _to_text(_now()))
                    current = 19
            except sqlite3.DatabaseError as exc:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
                raise StoreMigrationError("failed to migrate local Aira Desktop database") from exc
            return current

    @staticmethod
    def _migration_1(connection: sqlite3.Connection, applied_at: str) -> None:
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK (revision >= 1),
                updated_at TEXT NOT NULL
            );
            CREATE TABLE workspaces (
                workspace_id TEXT PRIMARY KEY,
                root_path TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE conversations (
                conversation_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_id TEXT REFERENCES workspaces(workspace_id) ON DELETE SET NULL,
                pinned_model_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                archived_at TEXT
            );
            CREATE TABLE messages (
                message_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
                content TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK (sequence >= 1),
                status TEXT NOT NULL CHECK (status IN ('pending', 'streaming', 'complete', 'failed', 'cancelled')),
                created_at TEXT NOT NULL,
                UNIQUE(conversation_id, sequence)
            );
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'interrupted', 'completed', 'failed', 'cancelled')),
                idempotency_key TEXT NOT NULL,
                started_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                interrupted_at TEXT,
                UNIQUE(conversation_id, idempotency_key)
            );
            CREATE TABLE activity_events (
                event_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                sequence INTEGER NOT NULL CHECK (sequence >= 1),
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                UNIQUE(run_id, sequence)
            );
            CREATE TABLE attachments (
                attachment_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                relative_path TEXT NOT NULL,
                media_type TEXT NOT NULL,
                digest TEXT NOT NULL,
                size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
                created_at TEXT NOT NULL
            );
            CREATE TABLE approvals (
                approval_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                capability TEXT NOT NULL,
                scope TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('allow', 'deny', 'revoke')),
                expires_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE provider_profiles (
                provider_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                credential_reference TEXT NOT NULL,
                configuration_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE provider_routes (
                route_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                route_sequence INTEGER NOT NULL CHECK (route_sequence >= 1),
                created_at TEXT NOT NULL,
                UNIQUE(conversation_id, route_sequence)
            );
            CREATE TABLE retry_queue (
                operation_id TEXT PRIMARY KEY,
                operation_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                attempt_count INTEGER NOT NULL CHECK (attempt_count >= 0),
                next_attempt_at TEXT NOT NULL,
                expires_at TEXT,
                state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'cancelled', 'succeeded', 'failed', 'expired')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE memory_links (
                link_id TEXT PRIMARY KEY,
                conversation_id TEXT REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
                memory_node_id TEXT NOT NULL,
                relation TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX idx_messages_conversation_sequence ON messages(conversation_id, sequence);
            CREATE INDEX idx_runs_conversation ON runs(conversation_id, updated_at);
            CREATE INDEX idx_activity_run_sequence ON activity_events(run_id, sequence);
            CREATE INDEX idx_retry_queue_due ON retry_queue(state, next_attempt_at);
            CREATE INDEX idx_provider_routes_conversation ON provider_routes(conversation_id, route_sequence);
            INSERT INTO schema_migrations(version, applied_at) VALUES (1, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_2(connection: sqlite3.Connection, applied_at: str) -> None:
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE memory_nodes (
                node_id TEXT PRIMARY KEY,
                parent_id TEXT REFERENCES memory_nodes(node_id) ON DELETE RESTRICT,
                path TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                scope TEXT NOT NULL,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                consent_state TEXT NOT NULL CHECK (consent_state IN ('proposed', 'approved', 'automatic')),
                revision INTEGER NOT NULL CHECK (revision >= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT
            );
            CREATE TABLE memory_revisions (
                revision_id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL REFERENCES memory_nodes(node_id) ON DELETE CASCADE,
                revision INTEGER NOT NULL CHECK (revision >= 1),
                content TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                author TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(node_id, revision)
            );
            CREATE VIRTUAL TABLE memory_fts USING fts5(node_id UNINDEXED, path, name, content);
            CREATE INDEX idx_memory_nodes_parent ON memory_nodes(parent_id, name);
            CREATE INDEX idx_memory_nodes_scope ON memory_nodes(scope, deleted_at);
            CREATE INDEX idx_memory_revisions_node ON memory_revisions(node_id, revision DESC);
            INSERT INTO schema_migrations(version, applied_at) VALUES (2, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_3(connection: sqlite3.Connection, applied_at: str) -> None:
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            ALTER TABLE retry_queue ADD COLUMN lease_owner TEXT;
            ALTER TABLE retry_queue ADD COLUMN lease_expires_at TEXT;
            CREATE INDEX idx_retry_queue_lease ON retry_queue(state, lease_expires_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (3, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_4(connection: sqlite3.Connection, applied_at: str) -> None:
        """Add an explicit terminal failure state without losing queued work."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            ALTER TABLE retry_queue RENAME TO retry_queue_legacy;
            DROP INDEX idx_retry_queue_due;
            DROP INDEX idx_retry_queue_lease;
            CREATE TABLE retry_queue (
                operation_id TEXT PRIMARY KEY,
                operation_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                attempt_count INTEGER NOT NULL CHECK (attempt_count >= 0),
                next_attempt_at TEXT NOT NULL,
                expires_at TEXT,
                state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'cancelled', 'succeeded', 'failed', 'expired')),
                lease_owner TEXT,
                lease_expires_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO retry_queue(
                operation_id, operation_type, payload_json, idempotency_key,
                attempt_count, next_attempt_at, expires_at, state, lease_owner,
                lease_expires_at, created_at, updated_at
            ) SELECT
                operation_id, operation_type, payload_json, idempotency_key,
                attempt_count, next_attempt_at, expires_at, state, lease_owner,
                lease_expires_at, created_at, updated_at
            FROM retry_queue_legacy;
            DROP TABLE retry_queue_legacy;
            CREATE INDEX idx_retry_queue_due ON retry_queue(state, next_attempt_at);
            CREATE INDEX idx_retry_queue_lease ON retry_queue(state, lease_expires_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (4, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_5(connection: sqlite3.Connection, applied_at: str) -> None:
        """Add durable staged workspace-change state."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE workspace_changes (
                change_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
                relative_path TEXT NOT NULL,
                before_content BLOB,
                after_content BLOB NOT NULL,
                before_digest TEXT,
                after_digest TEXT NOT NULL,
                diff TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('staged', 'applied', 'reverted')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX idx_workspace_changes_workspace_state ON workspace_changes(workspace_id, state, created_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (5, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_6(connection: sqlite3.Connection, applied_at: str) -> None:
        """Add opt-in durable local scheduler definitions."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE scheduled_tasks (
                task_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                interval_seconds INTEGER NOT NULL CHECK (interval_seconds >= 1),
                state TEXT NOT NULL CHECK (state IN ('disabled', 'enabled', 'paused')),
                next_run_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX idx_scheduled_tasks_due ON scheduled_tasks(state, next_run_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (6, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_7(connection: sqlite3.Connection, applied_at: str) -> None:
        """Persist only normalized public failure codes for durable chat retries."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            table = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages'").fetchone()
            if table is not None:
                columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(messages)").fetchall()}
                if "failure_code" not in columns:
                    connection.execute("ALTER TABLE messages ADD COLUMN failure_code TEXT")
            connection.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)", (7, applied_at))
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _migration_8(connection: sqlite3.Connection, applied_at: str) -> None:
        """Persist restart-safe conversation task graphs without storing prompt content."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE conversation_tasks (
                task_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                parent_task_id TEXT REFERENCES conversation_tasks(task_id) ON DELETE SET NULL,
                title TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('running', 'completed', 'failed', 'cancelled')),
                step_count INTEGER NOT NULL CHECK (step_count >= 0),
                max_subagents INTEGER NOT NULL CHECK (max_subagents >= 0),
                max_steps INTEGER NOT NULL CHECK (max_steps >= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX idx_conversation_tasks_run ON conversation_tasks(run_id, created_at, task_id);
            INSERT INTO schema_migrations(version, applied_at) VALUES (8, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_9(connection: sqlite3.Connection, applied_at: str) -> None:
        """Persist normalized provider usage without retaining it indefinitely in memory."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE provider_usage (
                usage_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                input_tokens INTEGER CHECK (input_tokens IS NULL OR input_tokens >= 0),
                output_tokens INTEGER CHECK (output_tokens IS NULL OR output_tokens >= 0),
                certainty TEXT NOT NULL CHECK (certainty IN ('reported', 'error_confirmed', 'estimated')),
                details_json TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            );
            CREATE INDEX idx_provider_usage_conversation ON provider_usage(conversation_id, recorded_at, usage_id);
            CREATE INDEX idx_provider_usage_provider ON provider_usage(provider_id, recorded_at, usage_id);
            INSERT INTO schema_migrations(version, applied_at) VALUES (9, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_10(connection: sqlite3.Connection, applied_at: str) -> None:
        """Conversation branching: message lineage and active-branch selection."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            tables = {
                str(row[0])
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if "messages" in tables:
                message_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(messages)").fetchall()}
                if "parent_message_id" not in message_columns:
                    connection.execute(
                        "ALTER TABLE messages ADD COLUMN parent_message_id TEXT REFERENCES messages(message_id)"
                    )
                if "archived_at" not in message_columns:
                    connection.execute("ALTER TABLE messages ADD COLUMN archived_at TEXT")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_conversation_parent "
                    "ON messages(conversation_id, parent_message_id)"
                )
                connection.execute("CREATE INDEX IF NOT EXISTS idx_messages_parent ON messages(parent_message_id)")
            if "conversations" in tables:
                conversation_columns = {
                    str(row[1]) for row in connection.execute("PRAGMA table_info(conversations)").fetchall()
                }
                if "active_parent_message_id" not in conversation_columns:
                    connection.execute(
                        "ALTER TABLE conversations ADD COLUMN active_parent_message_id "
                        "TEXT REFERENCES messages(message_id)"
                    )
            connection.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)", (10, applied_at))
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _migration_11(connection: sqlite3.Connection, applied_at: str) -> None:
        """Per-chat state, pending approvals, and message search (C09-C14, C27).

        Keyword search uses an FTS5 table kept in sync by triggers; when the
        linked SQLite lacks FTS5 the migration records the schema anyway and
        `search_messages` falls back to a bounded LIKE scan.
        """
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS conversation_state (
                conversation_id TEXT PRIMARY KEY REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                goal TEXT,
                goal_status TEXT NOT NULL DEFAULT 'active' CHECK (goal_status IN ('active', 'paused')),
                todos_json TEXT NOT NULL DEFAULT '[]',
                plan_json TEXT,
                tool_policy_json TEXT NOT NULL DEFAULT '{{}}',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_approvals (
                approval_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                block_json TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('pending', 'answered', 'expired')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_pending_approvals_conversation
                ON pending_approvals(conversation_id, state, expires_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (11, '{applied_at}');
            COMMIT;
            """
        )
        try:
            connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts "
                    "USING fts5(content, message_id UNINDEXED, conversation_id UNINDEXED)"
            )
            connection.executescript(
                """
                CREATE TRIGGER IF NOT EXISTS messages_fts_insert AFTER INSERT ON messages BEGIN
                    INSERT INTO messages_fts(rowid, content, message_id, conversation_id)
                    VALUES (new.rowid, new.content, new.message_id, new.conversation_id);
                END;
                CREATE TRIGGER IF NOT EXISTS messages_fts_delete AFTER DELETE ON messages BEGIN
                    DELETE FROM messages_fts WHERE rowid = old.rowid;
                END;
                CREATE TRIGGER IF NOT EXISTS messages_fts_update AFTER UPDATE OF content ON messages BEGIN
                    DELETE FROM messages_fts WHERE rowid = old.rowid;
                    INSERT INTO messages_fts(rowid, content, message_id, conversation_id)
                    VALUES (new.rowid, new.content, new.message_id, new.conversation_id);
                END;
                INSERT INTO messages_fts(rowid, content, message_id, conversation_id)
                    SELECT rowid, content, message_id, conversation_id FROM messages;
                """
            )
        except sqlite3.OperationalError:
            # No FTS5 module: keyword search degrades to the LIKE path.
            pass

    @staticmethod
    def _migration_19(connection: sqlite3.Connection, applied_at: str) -> None:
        """Semantic recall alongside the keyword index, never instead of it.

        Memory was recalled with FTS5 and bm25 only. An embedding is a second
        signal over the same node, so it lives in its own table keyed by the node
        and the revision that was embedded: a revised node's old vector stops
        matching its text, and the row is replaced when the new revision is
        indexed. The vector is a packed float32 blob, because the store is one
        SQLite file and there is no vector extension in it.
        """
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS memory_embeddings (
                node_id TEXT NOT NULL REFERENCES memory_nodes(node_id) ON DELETE CASCADE,
                model_id TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK (revision >= 1),
                dimensions INTEGER NOT NULL CHECK (dimensions >= 1 AND dimensions <= 8192),
                vector BLOB NOT NULL,
                content_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (node_id, model_id)
            );
            CREATE INDEX IF NOT EXISTS idx_memory_embeddings_model ON memory_embeddings(model_id, node_id);
            INSERT INTO schema_migrations(version, applied_at) VALUES (19, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_18(connection: sqlite3.Connection, applied_at: str) -> None:
        """A conversation left behind by a bot that was deleted.

        Deleting a bot keeps the conversations it had: they are the record of what
        was said, and the user asked to keep them. What they lose is the ability to
        answer, because the bot behind them is gone. The column names that bot, so
        the window can show the conversation as dead and the bridge can refuse a
        send instead of failing somewhere deeper.
        """
        _add_column(connection, "conversations", "dead_bot_id", "TEXT")
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            INSERT INTO schema_migrations(version, applied_at) VALUES (18, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_17(connection: sqlite3.Connection, applied_at: str) -> None:
        """Whether a bot shares Aira's memory or keeps one of its own.

        A bot is the same Aira behind another door, so by default it remembers
        what Aira remembers. A bot reached over a chat app can also be given a
        memory of its own, and then neither side can read the other's: the bot
        sees nothing the user told Aira here, and what the bot is told stays with
        the bot. The column is the switch; the memory module enforces the wall.
        """
        _add_column(
            connection,
            "bots",
            "memory_mode",
            "TEXT NOT NULL DEFAULT 'shared' CHECK (memory_mode IN ('shared', 'independent'))",
        )
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            INSERT INTO schema_migrations(version, applied_at) VALUES (17, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_16(connection: sqlite3.Connection, applied_at: str) -> None:
        """Whether a bot answers every group message or only when addressed.

        A bot added to a group hears everything once its privacy mode is off or it
        is an admin. Answering all of it means replying to two colleagues talking
        to each other, so the default is to answer only when named, replied to or
        commanded; a bot whose job is to follow a group can say so instead.
        """
        _add_column(
            connection,
            "bots",
            "group_reply_mode",
            "TEXT NOT NULL DEFAULT 'addressed' CHECK (group_reply_mode IN ('addressed', 'every-message'))",
        )
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            INSERT INTO schema_migrations(version, applied_at) VALUES (16, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_15(connection: sqlite3.Connection, applied_at: str) -> None:
        """The model that answered, on the message it answered.

        Every surface asks the same question ("which model replied?") and the only
        answer lived in memory on whichever client ran the turn. The provider's
        usage ledger already knows the route that served each stream, so the
        bridge records it on the assistant message and the message is the answer
        from then on.
        """
        _add_column(connection, "messages", "model", "TEXT")
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            INSERT INTO schema_migrations(version, applied_at) VALUES (15, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_14(connection: sqlite3.Connection, applied_at: str) -> None:
        """Saved system prompts, and the one a chat pins.

        The web kept a prompt library in the tab, so a prompt chosen there never
        reached a run: the bridge assembled its system prompt without knowing the
        user had one. A preset lives in the store now and a conversation can point
        at one, which is what makes the choice mean something.
        """
        _add_column(connection, "conversations", "prompt_id", "TEXT")
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS prompt_presets (
                prompt_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO schema_migrations(version, applied_at) VALUES (14, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_12(connection: sqlite3.Connection, applied_at: str) -> None:
        """Citations collected from web and document research (C28)."""
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS citations (
                citation_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                source TEXT NOT NULL CHECK (source IN ('web_search', 'fetch_url', 'docs')),
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_citations_conversation ON citations(conversation_id, created_at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (12, '{applied_at}');
            COMMIT;
            """
        )

    @staticmethod
    def _migration_13(connection: sqlite3.Connection, applied_at: str) -> None:
        """Projects and chat-app bots.

        Projects: named groups of conversations with their own instructions and
        memory (C42). The web had a project store of its own, so a project created
        there was invisible to the runtime and its instructions never reached a
        run. A project now lives where the agent can read it.

        Bots: a bot row keeps a credential reference and never the token itself,
        so the database stays free of secrets exactly as the provider profiles do.
        """
        for column, definition in (
            ("project_id", "TEXT"),
            ("folder_id", "TEXT"),
            ("memory_scope", "TEXT NOT NULL DEFAULT 'none'"),
        ):
            _add_column(connection, "conversations", column, definition)
        connection.executescript(
            f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS projects (
                project_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                instruction TEXT NOT NULL DEFAULT '',
                memory TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                archived_at TEXT
            );
            CREATE TABLE IF NOT EXISTS project_folders (
                folder_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                parent_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_project_folders_project ON project_folders(project_id);
            CREATE INDEX IF NOT EXISTS idx_conversations_project ON conversations(project_id);
            CREATE TABLE IF NOT EXISTS bots (
                bot_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                username TEXT NOT NULL UNIQUE,
                transport TEXT NOT NULL CHECK (transport IN ('telegram-polling')),
                token_reference TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                instruction TEXT NOT NULL DEFAULT '',
                skill_ids_json TEXT NOT NULL DEFAULT '[]',
                owner_ids_json TEXT NOT NULL DEFAULT '[]',
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bot_logs (
                log_id TEXT PRIMARY KEY,
                bot_id TEXT NOT NULL REFERENCES bots(bot_id) ON DELETE CASCADE,
                direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
                method TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bot_logs_bot ON bot_logs(bot_id, at);
            INSERT INTO schema_migrations(version, applied_at) VALUES (13, '{applied_at}');
            COMMIT;
            """
        )

    def clear_messages(self, conversation_id: str) -> int:
        """Delete one conversation's whole transcript; returns the count (C15).

        The conversation, its durable state, citations and workspace changes
        survive: only the browseable transcript is cleared. FTS rows follow the
        messages through the delete trigger.
        """
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            cursor = connection.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        return int(cursor.rowcount or 0)

    def record_citation(
        self, citation_id: str, conversation_id: str, source: str, title: str, url: str
    ) -> CitationRecord:
        """Persist one source citation for a conversation (C28)."""
        citation_id = _ensure_identifier(citation_id, "citation_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if source not in {"web_search", "fetch_url", "docs"}:
            raise StoreValidationError("citation source is invalid")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or len(url) > 2_048:
            raise StoreValidationError("citation url must be an http(s) URL")
        _assert_no_credentials({"title": title, "url": url}, "citation")
        title = _ensure_non_empty(title, "citation title", 512)
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            connection.execute(
                "INSERT INTO citations(citation_id, conversation_id, source, title, url, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (citation_id, conversation_id, source, title, url, timestamp),
            )
        return CitationRecord(citation_id, conversation_id, source, title, url, _from_text(timestamp) or _now())

    def list_citations(self, conversation_id: str) -> tuple[CitationRecord, ...]:
        """Citations collected for one conversation, oldest first (C28)."""
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM citations WHERE conversation_id = ? ORDER BY created_at, citation_id", (conversation_id,)
            ).fetchall()
        return tuple(
            CitationRecord(
                row["citation_id"], row["conversation_id"], row["source"], row["title"], row["url"],
                _from_text(row["created_at"]) or _now(),
            )
            for row in rows
        )

    def get_conversation_state(self, conversation_id: str) -> ConversationStateRecord | None:
        """Return the durable per-chat state, or None when nothing is stored yet."""
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        with self._lock:
            row = self._connection.execute(_CONVERSATION_STATE_SQL, (conversation_id,)).fetchone()
        return self._conversation_state_from_row(row) if row is not None else None

    def _write_conversation_state(self, conversation_id: str, **changes: Any) -> ConversationStateRecord:
        """Read-modify-write the per-chat state row inside one transaction."""
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        allowed = {"goal", "goal_status", "todos_json", "plan_json", "tool_policy_json"}
        if set(changes) - allowed:
            raise StoreValidationError("conversation state update contains unknown fields")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            row = connection.execute(_CONVERSATION_STATE_SQL, (conversation_id,)).fetchone()
            values = {
                "goal": row["goal"] if row is not None else None,
                "goal_status": row["goal_status"] if row is not None else "active",
                "todos_json": row["todos_json"] if row is not None else "[]",
                "plan_json": row["plan_json"] if row is not None else None,
                "tool_policy_json": row["tool_policy_json"] if row is not None else "{}",
            }
            values.update(changes)
            connection.execute(
                "INSERT INTO conversation_state(conversation_id, goal, goal_status, todos_json, "
                "plan_json, tool_policy_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(conversation_id) DO UPDATE SET goal = excluded.goal, goal_status = excluded.goal_status, "
                "todos_json = excluded.todos_json, plan_json = excluded.plan_json, "
                "tool_policy_json = excluded.tool_policy_json, updated_at = excluded.updated_at",
                (
                    conversation_id,
                    values["goal"],
                    values["goal_status"],
                    values["todos_json"],
                    values["plan_json"],
                    values["tool_policy_json"],
                    timestamp,
                ),
            )
            updated = connection.execute(_CONVERSATION_STATE_SQL, (conversation_id,)).fetchone()
        assert updated is not None
        return self._conversation_state_from_row(updated)

    def set_conversation_goal(
        self, conversation_id: str, goal: str, *, status: str = "active"
    ) -> ConversationStateRecord:
        """Persist the durable goal for one chat (C13)."""
        goal = _ensure_non_empty(goal, "goal", 4_000)
        _assert_no_credentials(goal, "goal")
        if status not in {"active", "paused"}:
            raise StoreValidationError("goal status is invalid")
        return self._write_conversation_state(conversation_id, goal=goal, goal_status=status)

    def set_conversation_goal_status(self, conversation_id: str, status: str) -> ConversationStateRecord:
        if status not in {"active", "paused"}:
            raise StoreValidationError("goal status is invalid")
        state = self.get_conversation_state(conversation_id)
        if state is None or state.goal is None:
            raise StoreValidationError("no goal is set for this conversation")
        return self._write_conversation_state(conversation_id, goal_status=status)

    def clear_conversation_goal(self, conversation_id: str) -> ConversationStateRecord:
        return self._write_conversation_state(conversation_id, goal=None, goal_status="active")

    def replace_conversation_todos(
        self, conversation_id: str, todos: Sequence[Mapping[str, Any]]
    ) -> ConversationStateRecord:
        """Whole-list replacement for the chat checklist (Q32); no partial updates."""
        if isinstance(todos, (str, bytes)) or not isinstance(todos, Sequence):
            raise StoreValidationError("todos must be a sequence of items")
        if len(todos) > 100:
            raise StoreValidationError("a chat checklist is limited to 100 items")
        normalized: list[dict[str, str]] = []
        for index, item in enumerate(todos):
            if not isinstance(item, Mapping):
                raise StoreValidationError(f"todo item {index} must be an object")
            todo_id = _ensure_identifier(str(item.get("id", "")), f"todo item {index} id")
            title = _ensure_non_empty(str(item.get("title", "")), f"todo item {index} title", 512)
            status = str(item.get("status", "pending"))
            if status not in {"pending", "in_progress", "completed"}:
                raise StoreValidationError(f"todo item {index} status is invalid")
            normalized.append({"id": todo_id, "title": title, "status": status})
        _assert_no_credentials(normalized, "todos")
        return self._write_conversation_state(conversation_id, todos_json=_json(normalized))

    def set_conversation_plan(
        self,
        conversation_id: str,
        markdown: str,
        *,
        state: str = "draft",
        goal: str | None = None,
    ) -> ConversationStateRecord:
        """Persist one plan document for review (C14)."""
        markdown = _ensure_non_empty(markdown, "plan markdown", 200_000)
        _assert_no_credentials(markdown, "plan")
        if state not in {"draft", "approved", "dismissed"}:
            raise StoreValidationError("plan state is invalid")
        plan: dict[str, Any] = {"markdown": markdown, "state": state}
        if goal is not None:
            plan["goal"] = _ensure_non_empty(goal, "plan goal", 4_000)
        return self._write_conversation_state(conversation_id, plan_json=_json(plan))

    def set_conversation_plan_state(self, conversation_id: str, state: str) -> ConversationStateRecord:
        if state not in {"draft", "approved", "dismissed"}:
            raise StoreValidationError("plan state is invalid")
        existing = self.get_conversation_state(conversation_id)
        if existing is None or existing.plan is None:
            raise StoreValidationError("no plan is stored for this conversation")
        plan = dict(existing.plan)
        plan["state"] = state
        return self._write_conversation_state(conversation_id, plan_json=_json(plan))

    def clear_conversation_plan(self, conversation_id: str) -> ConversationStateRecord:
        return self._write_conversation_state(conversation_id, plan_json=None)

    def set_conversation_tool_policy(self, conversation_id: str, policy: Mapping[str, str]) -> ConversationStateRecord:
        """Replace one chat's per-category tool permissions (C09)."""
        if not isinstance(policy, Mapping):
            raise StoreValidationError("tool policy must be an object of category decisions")
        normalized: dict[str, str] = {}
        for category, decision in policy.items():
            name = _ensure_identifier(str(category), "tool policy category")
            if str(decision) not in {"allow", "ask", "deny"}:
                raise StoreValidationError("tool policy decisions must be allow, ask, or deny")
            normalized[name] = str(decision)
        return self._write_conversation_state(conversation_id, tool_policy_json=_json(normalized))

    def record_pending_approval(
        self,
        approval_id: str,
        conversation_id: str,
        block: Mapping[str, Any],
        expires_at: datetime,
    ) -> PendingApprovalRecord:
        """Persist one structured question so it survives a restart (C10)."""
        approval_id = _ensure_identifier(approval_id, "approval_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if not isinstance(block, Mapping) or not str(block.get("id", "")).strip():
            raise StoreValidationError("pending approval block must include an id")
        _assert_no_credentials(block, "pending_approval")
        timestamp = _now()
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            connection.execute(
                "INSERT INTO pending_approvals(approval_id, conversation_id, block_json, state, "
                "created_at, expires_at) VALUES (?, ?, ?, 'pending', ?, ?)",
                (approval_id, conversation_id, _json(dict(block)), _to_text(timestamp), _to_text(expires_at)),
            )
        return PendingApprovalRecord(approval_id, conversation_id, dict(block), "pending", timestamp, expires_at)

    def list_pending_approvals(self, conversation_id: str) -> tuple[PendingApprovalRecord, ...]:
        """Pending, unexpired approvals; expired rows are closed as a side effect."""
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        now_text = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "UPDATE pending_approvals SET state = 'expired' WHERE state = 'pending' "
                "AND expires_at <= ?",
                (now_text,),
            )
            rows = connection.execute(
                "SELECT * FROM pending_approvals WHERE conversation_id = ? AND state = 'pending' "
                "ORDER BY created_at, approval_id",
                (conversation_id,),
            ).fetchall()
        return tuple(self._pending_approval_from_row(row) for row in rows)

    def close_pending_approval(self, approval_id: str, *, state: str = "answered") -> None:
        if state not in {"answered", "expired"}:
            raise StoreValidationError("pending approval state is invalid")
        approval_id = _ensure_identifier(approval_id, "approval_id")
        with self.transaction() as connection:
            row = connection.execute("SELECT 1 FROM pending_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if row is None:
                raise StoreValidationError("pending approval does not exist")
            connection.execute("UPDATE pending_approvals SET state = ? WHERE approval_id = ?", (state, approval_id))

    def expire_pending_approvals(self) -> int:
        """Close every pending approval whose deadline has passed; returns the count."""
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE pending_approvals SET state = 'expired' WHERE state = 'pending' AND expires_at <= ?",
                (_to_text(_now()),),
            )
        return int(cursor.rowcount or 0)

    def search_messages(
        self, query: str, *, conversation_id: str | None = None, limit: int = 20
    ) -> tuple[MessageSearchHit, ...]:
        """Keyword search across or within conversations (C27); FTS5 with a LIKE fallback."""
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise StoreValidationError("search query must be 1-200 characters")
        if conversation_id is not None:
            conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise StoreValidationError("search limit must be between 1 and 100")
        with self._lock:
            fts_available = (
                self._connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages_fts'"
                ).fetchone()
                is not None
            )
            if fts_available:
                tokens = [token.replace('"', "") for token in re.findall(r"[^\s\"]+", query)]
                tokens = [token for token in tokens if token]
                if not tokens:
                    raise StoreValidationError("search query must contain searchable text")
                sql = (
                    "SELECT m.message_id, m.conversation_id, m.role, m.sequence, m.created_at, "
                    "snippet(messages_fts, 0, '[', ']', '\u2026', 12) AS snippet "
                    "FROM messages_fts JOIN messages m ON m.message_id = messages_fts.message_id "
                    "WHERE messages_fts MATCH ?"
                )
                params: list[Any] = [" ".join(f'"{token}"' for token in tokens)]
                if conversation_id is not None:
                    sql += " AND m.conversation_id = ?"
                    params.append(conversation_id)
                sql += " ORDER BY rank LIMIT ?"
                params.append(limit)
                rows = self._connection.execute(sql, params).fetchall()
            else:
                escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                sql = (
                    "SELECT message_id, conversation_id, role, sequence, created_at, "
                    "substr(content, 1, 240) AS snippet "
                    "FROM messages WHERE content LIKE ? ESCAPE '\\'"
                )
                params = [f"%{escaped}%"]
                if conversation_id is not None:
                    sql += " AND conversation_id = ?"
                    params.append(conversation_id)
                sql += " ORDER BY created_at DESC LIMIT ?"
                params.append(limit)
                rows = self._connection.execute(sql, params).fetchall()
        return tuple(self._message_search_hit_from_row(row) for row in rows)

    def verify_integrity(self) -> None:
        with self._lock:
            row = self._connection.execute("PRAGMA integrity_check").fetchone()
        result = str(row[0]) if row else "missing result"
        if result.lower() != "ok":
            raise StoreIntegrityError(f"SQLite integrity check failed: {result}")

    def backup_to(self, destination: str | Path) -> Path:
        """Create an integrity-checked atomic backup using a unique private temporary file."""
        raw_target = Path(destination).expanduser()
        if raw_target.is_symlink():
            raise StoreIntegrityError("refusing to replace a symbolic-link backup destination")
        target = raw_target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        temporary = Path(temporary_name)
        os.close(descriptor)
        try:
            _restrict_owner_permissions(temporary, 0o600)
            with self._lock:
                backup = sqlite3.connect(temporary)
                try:
                    self._connection.backup(backup)
                    row = backup.execute("PRAGMA integrity_check").fetchone()
                    if not row or str(row[0]).lower() != "ok":
                        raise StoreIntegrityError("backup integrity check failed")
                finally:
                    backup.close()
            os.replace(temporary, target)
            _restrict_owner_permissions(target, 0o600)
            return target
        except (OSError, sqlite3.DatabaseError) as exc:
            temporary.unlink(missing_ok=True)
            if isinstance(exc, StoreIntegrityError):
                raise
            raise StoreIntegrityError("could not create atomic local-store backup") from exc

    def _validated_restore_candidate(self, source: str | Path) -> Path:
        """Copy and migrate a candidate backup privately before it can affect live state."""
        candidate = Path(source).expanduser()
        if not candidate.exists() or not candidate.is_file() or candidate.is_symlink():
            raise StoreValidationError("restore source must be a regular local database file")
        resolved_candidate = candidate.resolve(strict=True)
        if resolved_candidate == self.path:
            raise StoreValidationError("restore source must not be the active local database")

        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{self.path.name}.restore-", suffix=".tmp", dir=self.path.parent)
        temporary = Path(temporary_name)
        os.close(descriptor)
        source_connection: sqlite3.Connection | None = None
        copied_connection: sqlite3.Connection | None = None
        try:
            _restrict_owner_permissions(temporary, 0o600)
            source_connection = sqlite3.connect(f"file:{resolved_candidate.as_posix()}?mode=ro", uri=True)
            copied_connection = sqlite3.connect(temporary)
            source_connection.backup(copied_connection)
            row = copied_connection.execute("PRAGMA integrity_check").fetchone()
            if not row or str(row[0]).lower() != "ok":
                raise StoreIntegrityError("restore source integrity check failed")
            copied_connection.close()
            copied_connection = None
            source_connection.close()
            source_connection = None

            # Validate schema compatibility and run migrations on the isolated copy first.
            with DesktopStore(temporary) as isolated_store:
                isolated_store.verify_integrity()
            _restrict_owner_permissions(temporary, 0o600)
            return temporary
        except (OSError, sqlite3.DatabaseError, DesktopStoreError) as exc:
            temporary.unlink(missing_ok=True)
            if isinstance(exc, DesktopStoreError):
                raise
            raise StoreIntegrityError("could not validate the requested local backup") from exc
        finally:
            if copied_connection is not None:
                copied_connection.close()
            if source_connection is not None:
                source_connection.close()

    def _replace_live_database(self, replacement: Path) -> None:
        """Replace the closed live database and stale sidecars with a validated private file."""
        self._remove_sqlite_sidecars()
        os.replace(replacement, self.path)
        _restrict_owner_permissions(self.path, 0o600)

    def restore_from(self, source: str | Path, *, create_safety_backup: bool = True) -> Path | None:
        """Restore an independently validated local backup, preserving a safety snapshot by default."""
        with self._lock:
            if getattr(self._local, "in_transaction", False):
                raise StoreConcurrencyError("local-store restore is not permitted inside a transaction")
            replacement = self._validated_restore_candidate(source)
            safety_backup: Path | None = None
            if create_safety_backup:
                recovery_dir = self.path.parent / "recovery"
                recovery_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                safety_backup = recovery_dir / f"pre-restore-{_now().strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex}.sqlite3"
                self.backup_to(safety_backup)

            try:
                self._connection.close()
                self._replace_live_database(replacement)
                self._reopen_connection()
                self.migrate()
                self.verify_integrity()
                self._secure_database_files()
                return safety_backup
            except (OSError, sqlite3.DatabaseError, DesktopStoreError) as exc:
                replacement.unlink(missing_ok=True)
                if safety_backup is None:
                    raise StoreIntegrityError("local backup restore failed after live state changed") from exc
                try:
                    rollback = self._validated_restore_candidate(safety_backup)
                    try:
                        self._connection.close()
                    except sqlite3.DatabaseError:
                        pass
                    self._replace_live_database(rollback)
                    self._reopen_connection()
                    self.migrate()
                    self.verify_integrity()
                    self._secure_database_files()
                except (OSError, sqlite3.DatabaseError, DesktopStoreError) as rollback_error:
                    raise StoreIntegrityError("local backup restore failed and safety recovery could not be completed") from rollback_error
                raise StoreIntegrityError("local backup restore failed; the prior local state was retained") from exc

    def set_setting(self, key: str, value: Any) -> SettingRecord:
        if not _SETTING_KEY_PATTERN.fullmatch(key):
            raise StoreValidationError("setting key must be a normalized dotted identifier")
        _assert_no_credentials(value, f"settings.{key}")
        encoded = _json(value)
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            current = connection.execute("SELECT revision FROM settings WHERE key = ?", (key,)).fetchone()
            revision = int(current["revision"]) + 1 if current else 1
            connection.execute(
                "INSERT INTO settings(key, value_json, revision, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, revision=excluded.revision, updated_at=excluded.updated_at",
                (key, encoded, revision, timestamp),
            )
        return SettingRecord(key=key, value=value, revision=revision, updated_at=_from_text(timestamp) or _now())

    def set_setting_if_revision(
        self,
        key: str,
        value: Any,
        *,
        expected_revision: int | None,
    ) -> SettingRecord | None:
        """Atomically persist *value* only if the current revision matches.

        ``expected_revision=None`` is an insert-only operation.  A ``None``
        return indicates a concurrent writer changed the setting first.
        """
        if not _SETTING_KEY_PATTERN.fullmatch(key):
            raise StoreValidationError("setting key must be a normalized dotted identifier")
        if expected_revision is not None and expected_revision < 1:
            raise StoreValidationError("expected setting revision must be positive or absent")
        _assert_no_credentials(value, f"settings.{key}")
        encoded = _json(value)
        timestamp = _to_text(_now())
        revision = 1 if expected_revision is None else expected_revision + 1
        with self.transaction() as connection:
            if expected_revision is None:
                cursor = connection.execute(
                    "INSERT INTO settings(key, value_json, revision, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (key, encoded, revision, timestamp),
                )
            else:
                cursor = connection.execute(
                    "UPDATE settings SET value_json = ?, revision = ?, updated_at = ? "
                    "WHERE key = ? AND revision = ?",
                    (encoded, revision, timestamp, key, expected_revision),
                )
            if cursor.rowcount != 1:
                return None
        return SettingRecord(key=key, value=value, revision=revision, updated_at=_from_text(timestamp) or _now())

    def get_setting(self, key: str) -> SettingRecord | None:
        with self._lock:
            row = self._connection.execute("SELECT * FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        return SettingRecord(row["key"], _decode(row["value_json"]), int(row["revision"]), _from_text(row["updated_at"]) or _now())

    def list_settings(self, prefix: str = "") -> tuple[SettingRecord, ...]:
        if prefix and not _SETTING_KEY_PATTERN.fullmatch(prefix.rstrip(".")):
            raise StoreValidationError("setting prefix must be normalized")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM settings WHERE key LIKE ? ORDER BY key", (f"{prefix}%",)
            ).fetchall()
        return tuple(SettingRecord(row["key"], _decode(row["value_json"]), int(row["revision"]), _from_text(row["updated_at"]) or _now()) for row in rows)

    def delete_setting(self, key: str) -> bool:
        """Remove one saved setting; False when the key did not exist (C25)."""
        if not _SETTING_KEY_PATTERN.fullmatch(key):
            raise StoreValidationError("setting key must be a normalized dotted identifier")
        with self.transaction() as connection:
            cursor = connection.execute("DELETE FROM settings WHERE key = ?", (key,))
        return bool(cursor.rowcount)

    def upsert_scheduled_task(
        self,
        task_id: str,
        name: str,
        interval_seconds: int,
        state: str,
        next_run_at: datetime,
        payload: Mapping[str, Any] | None = None,
    ) -> ScheduledTaskRecord:
        task_id = _ensure_identifier(task_id, "task_id")
        if not 1 <= interval_seconds <= 31_536_000:
            raise StoreValidationError("scheduled task interval_seconds must be between 1 second and one year")
        if state not in {"disabled", "enabled", "paused"}:
            raise StoreValidationError("scheduled task state is invalid")
        _assert_no_credentials(dict(payload or {}), "scheduled_task.payload")
        _assert_no_credentials(name, "scheduled_task.name")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            existing = connection.execute("SELECT created_at FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
            connection.execute(
                "INSERT INTO scheduled_tasks(task_id, name, interval_seconds, state, next_run_at, payload_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET name=excluded.name, interval_seconds=excluded.interval_seconds, state=excluded.state, next_run_at=excluded.next_run_at, payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (task_id, _ensure_non_empty(name, "name", 256), interval_seconds, state, _to_text(next_run_at), _json(dict(payload or {})), existing["created_at"] if existing else timestamp, timestamp),
            )
            row = connection.execute("SELECT * FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._scheduled_task_from_row(row)

    def get_scheduled_task(self, task_id: str) -> ScheduledTaskRecord | None:
        task_id = _ensure_identifier(task_id, "task_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._scheduled_task_from_row(row) if row else None

    def list_scheduled_tasks(self) -> tuple[ScheduledTaskRecord, ...]:
        """Return every scheduled task ordered by next due time."""
        with self._lock:
            rows = self._connection.execute("SELECT * FROM scheduled_tasks ORDER BY next_run_at, task_id").fetchall()
        return tuple(self._scheduled_task_from_row(row) for row in rows)

    def delete_scheduled_task(self, task_id: str) -> bool:
        """Remove one scheduled task; returns whether a row was deleted."""
        task_id = _ensure_identifier(task_id, "task_id")
        with self.transaction() as connection:
            cursor = connection.execute("DELETE FROM scheduled_tasks WHERE task_id = ?", (task_id,))
        return cursor.rowcount > 0

    def due_scheduled_tasks(self, now: datetime | None = None) -> tuple[ScheduledTaskRecord, ...]:
        moment = _to_text(now or _now())
        with self._lock:
            rows = self._connection.execute("SELECT * FROM scheduled_tasks WHERE state = 'enabled' AND next_run_at <= ? ORDER BY next_run_at, task_id", (moment,)).fetchall()
        return tuple(self._scheduled_task_from_row(row) for row in rows)

    def upsert_workspace(self, workspace_id: str, root_path: str | Path, display_name: str) -> WorkspaceRecord:
        workspace_id = _ensure_identifier(workspace_id, "workspace_id")
        _assert_no_credentials(display_name, "workspace.display_name")
        root = Path(root_path).expanduser().resolve()
        name = _ensure_non_empty(display_name, "display_name", 256)
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            existing = connection.execute("SELECT created_at FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
            connection.execute(
                "INSERT INTO workspaces(workspace_id, root_path, display_name, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(workspace_id) DO UPDATE SET root_path=excluded.root_path, display_name=excluded.display_name, updated_at=excluded.updated_at",
                (workspace_id, str(root), name, existing["created_at"] if existing else timestamp, timestamp),
            )
        return WorkspaceRecord(workspace_id, str(root), name, _from_text(existing["created_at"] if existing else timestamp) or _now(), _from_text(timestamp) or _now())

    def create_workspace_change(
        self,
        change_id: str,
        workspace_id: str,
        relative_path: str,
        before_content: bytes | None,
        after_content: bytes,
        before_digest: str | None,
        after_digest: str,
        diff: str,
    ) -> WorkspaceChangeRecord:
        change_id = _ensure_identifier(change_id, "change_id")
        workspace_id = _ensure_identifier(workspace_id, "workspace_id")
        path = Path(relative_path)
        if not relative_path or path.is_absolute() or ".." in path.parts:
            raise StoreValidationError("workspace change path must be a contained relative path")
        if not isinstance(after_content, bytes) or len(after_content) > 10_000_000:
            raise StoreValidationError("workspace change after_content must be bytes up to 10 MB")
        if before_content is not None and (not isinstance(before_content, bytes) or len(before_content) > 10_000_000):
            raise StoreValidationError("workspace change before_content must be bytes up to 10 MB")
        for field, content in (("before_content", before_content), ("after_content", after_content)):
            if content is None:
                continue
            try:
                decoded = content.decode("utf-8")
            except UnicodeDecodeError:
                continue
            _assert_no_credentials(decoded, f"workspace_change.{field}")
        _assert_no_credentials(diff, "workspace_change.diff")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            workspace = connection.execute("SELECT 1 FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
            if not workspace:
                raise StoreValidationError("workspace does not exist")
            connection.execute(
                "INSERT INTO workspace_changes(change_id, workspace_id, relative_path, before_content, after_content, before_digest, after_digest, diff, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?)",
                (change_id, workspace_id, relative_path, before_content, after_content, before_digest, _ensure_non_empty(after_digest, "after_digest", 256), diff, timestamp, timestamp),
            )
            row = connection.execute("SELECT * FROM workspace_changes WHERE change_id = ?", (change_id,)).fetchone()
        return self._workspace_change_from_row(row)

    def get_workspace_change(self, change_id: str) -> WorkspaceChangeRecord | None:
        change_id = _ensure_identifier(change_id, "change_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM workspace_changes WHERE change_id = ?", (change_id,)).fetchone()
        return self._workspace_change_from_row(row) if row else None

    def list_workspace_changes(self, workspace_id: str, state: str | None = None) -> tuple[WorkspaceChangeRecord, ...]:
        workspace_id = _ensure_identifier(workspace_id, "workspace_id")
        if state is not None and state not in {"staged", "applied", "reverted"}:
            raise StoreValidationError("workspace change state is invalid")
        query = "SELECT * FROM workspace_changes WHERE workspace_id = ?"
        params: tuple[Any, ...] = (workspace_id,)
        if state is not None:
            query += " AND state = ?"
            params = (workspace_id, state)
        query += " ORDER BY created_at, change_id"
        with self._lock:
            rows = self._connection.execute(query, params).fetchall()
        return tuple(self._workspace_change_from_row(row) for row in rows)

    def update_workspace_change_state(self, change_id: str, state: str) -> WorkspaceChangeRecord:
        change_id = _ensure_identifier(change_id, "change_id")
        if state not in {"applied", "reverted"}:
            raise StoreValidationError("workspace change state must be applied or reverted")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM workspace_changes WHERE change_id = ?", (change_id,)).fetchone()
            if not row:
                raise StoreValidationError("workspace change does not exist")
            connection.execute("UPDATE workspace_changes SET state = ?, updated_at = ? WHERE change_id = ?", (state, timestamp, change_id))
            updated = connection.execute("SELECT * FROM workspace_changes WHERE change_id = ?", (change_id,)).fetchone()
        return self._workspace_change_from_row(updated)

    def create_conversation(self, conversation_id: str, title: str, workspace_id: str | None = None, pinned_model_id: str | None = None) -> ConversationRecord:
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        _assert_no_credentials(title, "conversation.title")
        if workspace_id is not None:
            workspace_id = _ensure_identifier(workspace_id, "workspace_id")
        if pinned_model_id is not None:
            pinned_model_id = _ensure_model_id(pinned_model_id, "pinned_model_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO conversations(conversation_id, title, workspace_id, pinned_model_id, created_at, updated_at, archived_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (conversation_id, _ensure_non_empty(title, "title", 512), workspace_id, pinned_model_id, timestamp, timestamp),
            )
        return ConversationRecord(conversation_id, title, workspace_id, pinned_model_id, _from_text(timestamp) or _now(), _from_text(timestamp) or _now(), None)

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None:
        with self._lock:
            row = self._connection.execute("SELECT * FROM conversations WHERE conversation_id = ?", (conversation_id,)).fetchone()
        return self._conversation_from_row(row) if row else None

    def list_conversations(self, include_archived: bool = False) -> tuple[ConversationRecord, ...]:
        query = "SELECT * FROM conversations"
        if not include_archived:
            query += " WHERE archived_at IS NULL"
        query += " ORDER BY updated_at DESC, conversation_id"
        with self._lock:
            rows = self._connection.execute(query).fetchall()
        return tuple(self._conversation_from_row(row) for row in rows)

    def update_conversation(self, conversation_id: str, *, title: str | None = None, pinned_model_id: str | None = None, archived: bool | None = None) -> ConversationRecord:
        existing = self.get_conversation(conversation_id)
        if existing is None:
            raise StoreValidationError("conversation does not exist")
        if pinned_model_id is not None:
            pinned_model_id = _ensure_model_id(pinned_model_id, "pinned_model_id")
        if title is not None:
            _assert_no_credentials(title, "conversation.title")
        next_title = _ensure_non_empty(title, "title", 512) if title is not None else existing.title
        next_model = pinned_model_id if pinned_model_id is not None else existing.pinned_model_id
        archived_at = existing.archived_at
        if archived is not None:
            archived_at = _now() if archived else None
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "UPDATE conversations SET title = ?, pinned_model_id = ?, archived_at = ?, updated_at = ? WHERE conversation_id = ?",
                (next_title, next_model, _to_text(archived_at) if archived_at else None, timestamp, conversation_id),
            )
        return ConversationRecord(
            conversation_id,
            next_title,
            existing.workspace_id,
            next_model,
            existing.created_at,
            _from_text(timestamp) or _now(),
            archived_at,
            existing.active_parent_message_id,
        )

    def list_message_branches(self, message_id: str) -> tuple[MessageRecord, ...]:
        """Return sibling replies sharing one parent, oldest first.

        The parent itself is not included; an empty result means the parent has
        no children yet. Includes archived-branch replies so the UI can render
        every alternative once.
        """
        message = self.get_message(message_id)
        if message is None:
            raise StoreValidationError("message does not exist")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND parent_message_id = ? ORDER BY sequence",
                (message.conversation_id, message_id),
            ).fetchall()
        return tuple(
            MessageRecord(
                row["message_id"],
                row["conversation_id"],
                row["role"],
                row["content"],
                int(row["sequence"]),
                row["status"],
                row["failure_code"],
                _from_text(row["created_at"]) or _now(),
                row["parent_message_id"],
                _from_text(row["archived_at"]) if row["archived_at"] is not None else None,
                row["model"],
            )
            for row in rows
        )

    def set_active_branch(self, conversation_id: str, parent_message_id: str) -> ConversationRecord:
        """Switch the active branch at one user message to another existing reply."""
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        parent_message_id = _ensure_identifier(parent_message_id, "parent_message_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            exists = connection.execute("SELECT 1 FROM conversations WHERE conversation_id = ?", (conversation_id,)).fetchone()
            if not exists:
                raise StoreValidationError("conversation does not exist")
            child = connection.execute(
                "SELECT 1 FROM messages WHERE message_id = ? AND conversation_id = ?",
                (parent_message_id, conversation_id),
            ).fetchone()
            if child is None:
                raise StoreValidationError("branch reply does not exist in this conversation")
            connection.execute(
                "UPDATE conversations SET active_parent_message_id = ?, updated_at = ? WHERE conversation_id = ?",
                (parent_message_id, timestamp, conversation_id),
            )
        record = self.get_conversation(conversation_id)
        assert record is not None
        return record

    def archive_branch(self, conversation_id: str, root_message_id: str) -> int:
        """Archive one descendant subtree by root message identifier.

        Returns the number of archived messages; archived messages are excluded
        from transcript listings until restored. Refuses to archive the
        conversation's active branch.
        """
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        root_message_id = _ensure_identifier(root_message_id, "root_message_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM messages WHERE message_id = ? AND conversation_id = ?",
                (root_message_id, conversation_id),
            ).fetchone()
            if row is None:
                raise StoreValidationError("message does not exist in this conversation")
            active = connection.execute(
                "SELECT active_parent_message_id FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            ids: list[str] = []
            frontier = [root_message_id]
            while frontier:
                batch = frontier
                frontier = []
                marks = ",".join("?" for _ in batch)
                for found in connection.execute(
                    f"SELECT message_id FROM messages WHERE conversation_id = ? AND parent_message_id IN ({marks})",
                    (conversation_id, *batch),
                ):
                    frontier.append(str(found["message_id"]))
                ids.extend(batch)
            if active is not None and active["active_parent_message_id"] in ids:
                raise StoreValidationError("cannot archive the conversation's active branch")
            marks = ",".join("?" for _ in ids)
            cursor = connection.execute(
                f"UPDATE messages SET archived_at = ? WHERE message_id IN ({marks})",
                (timestamp, *ids),
            )
            connection.execute("UPDATE conversations SET updated_at = ? WHERE conversation_id = ?", (timestamp, conversation_id))
        return cursor.rowcount

    def restore_branch(self, conversation_id: str, root_message_id: str) -> int:
        """Un-archive one descendant subtree by root message identifier.

        Returns the number of restored messages. Restoring only makes
        transcript content visible again, so no active-branch guard applies.
        """
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        root_message_id = _ensure_identifier(root_message_id, "root_message_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT 1 FROM messages WHERE message_id = ? AND conversation_id = ?",
                (root_message_id, conversation_id),
            ).fetchone()
            if row is None:
                raise StoreValidationError("message does not exist in this conversation")
            ids: list[str] = []
            frontier = [root_message_id]
            while frontier:
                batch = frontier
                frontier = []
                marks = ",".join("?" for _ in batch)
                for found in connection.execute(
                    f"SELECT message_id FROM messages WHERE conversation_id = ? AND parent_message_id IN ({marks})",
                    (conversation_id, *batch),
                ):
                    frontier.append(str(found["message_id"]))
                ids.extend(batch)
            marks = ",".join("?" for _ in ids)
            cursor = connection.execute(
                f"UPDATE messages SET archived_at = NULL WHERE message_id IN ({marks})",
                tuple(ids),
            )
            connection.execute("UPDATE conversations SET updated_at = ? WHERE conversation_id = ?", (timestamp, conversation_id))
        return cursor.rowcount

    def append_message(
        self,
        message_id: str,
        conversation_id: str,
        role: str,
        content: str,
        status: str = "complete",
        failure_code: str | None = None,
        parent_message_id: str | None = None,
    ) -> MessageRecord:
        message_id = _ensure_identifier(message_id, "message_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if role not in {"user", "assistant", "system", "tool"}:
            raise StoreValidationError("message role is invalid")
        if status not in {"pending", "streaming", "complete", "failed", "cancelled"}:
            raise StoreValidationError("message status is invalid")
        if not isinstance(content, str) or len(content) > 10_000_000:
            raise StoreValidationError("message content must be text up to 10 MB")
        if not content.strip() and status != "streaming":
            raise StoreValidationError("only a streaming message may begin empty")
        if failure_code is not None and (not isinstance(failure_code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", failure_code)):
            raise StoreValidationError("failure_code must be a normalized public error code")
        _assert_no_credentials(content, "messages.content")
        if parent_message_id is not None:
            parent_message_id = _ensure_identifier(parent_message_id, "parent_message_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            exists = connection.execute("SELECT 1 FROM conversations WHERE conversation_id = ?", (conversation_id,)).fetchone()
            if not exists:
                raise StoreValidationError("conversation does not exist")
            if parent_message_id is not None:
                parent = connection.execute(
                    "SELECT 1 FROM messages WHERE message_id = ? AND conversation_id = ?",
                    (parent_message_id, conversation_id),
                ).fetchone()
                if parent is None:
                    raise StoreValidationError("parent message does not exist in this conversation")
            row = connection.execute("SELECT COALESCE(MAX(sequence), 0) AS sequence FROM messages WHERE conversation_id = ?", (conversation_id,)).fetchone()
            sequence = int(row["sequence"]) + 1
            connection.execute(
                "INSERT INTO messages(message_id, conversation_id, role, content, sequence, status, "
                "failure_code, created_at, parent_message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id,
                    conversation_id,
                    role,
                    content,
                    sequence,
                    status,
                    failure_code,
                    timestamp,
                    parent_message_id,
                ),
            )
            connection.execute("UPDATE conversations SET updated_at = ? WHERE conversation_id = ?", (timestamp, conversation_id))
        return MessageRecord(
            message_id,
            conversation_id,
            role,
            content,
            sequence,
            status,
            failure_code,
            _from_text(timestamp) or _now(),
            parent_message_id,
        )

    def update_message(
        self,
        message_id: str,
        content: str,
        status: str,
        failure_code: str | None = None,
    ) -> MessageRecord:
        """Replace one persisted message's stream content and lifecycle status."""
        message_id = _ensure_identifier(message_id, "message_id")
        if not isinstance(content, str) or len(content) > 10_000_000:
            raise StoreValidationError("message content must be text up to 10 MB")
        if status not in {"pending", "streaming", "complete", "failed", "cancelled"}:
            raise StoreValidationError("message status is invalid")
        if failure_code is not None and (not isinstance(failure_code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", failure_code)):
            raise StoreValidationError("failure_code must be a normalized public error code")
        _assert_no_credentials(content, "messages.content")
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
            if not row:
                raise StoreValidationError("message does not exist")
            connection.execute("UPDATE messages SET content = ?, status = ?, failure_code = ? WHERE message_id = ?", (content, status, failure_code, message_id))
            updated = connection.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
        return MessageRecord(
            updated["message_id"],
            updated["conversation_id"],
            updated["role"],
            updated["content"],
            int(updated["sequence"]),
            updated["status"],
            updated["failure_code"],
            _from_text(updated["created_at"]) or _now(),
            updated["parent_message_id"],
            _from_text(updated["archived_at"]) if updated["archived_at"] is not None else None,
            updated["model"],
        )

    def get_message(self, message_id: str) -> MessageRecord | None:
        message_id = _ensure_identifier(message_id, "message_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
        if row is None:
            return None
        return MessageRecord(
            row["message_id"],
            row["conversation_id"],
            row["role"],
            row["content"],
            int(row["sequence"]),
            row["status"],
            row["failure_code"],
            _from_text(row["created_at"]) or _now(),
            row["parent_message_id"],
            _from_text(row["archived_at"]) if row["archived_at"] is not None else None,
            row["model"],
        )

    def record_message_model(self, message_id: str, model: str) -> MessageRecord:
        """Record which provider/model answered this message.

        Written once, when the run completes, from the provider's own usage
        ledger, so every surface (the desktop window, a bot's /status, an
        export) answers "which model replied?" from the message itself instead
        of keeping a private note of it.
        """
        message_id = _ensure_identifier(message_id, "message_id")
        if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}", model):
            raise StoreValidationError("model must be a provider/model reference")
        with self.transaction() as connection:
            row = connection.execute("SELECT 1 FROM messages WHERE message_id = ?", (message_id,)).fetchone()
            if row is None:
                raise StoreValidationError("message does not exist")
            connection.execute("UPDATE messages SET model = ? WHERE message_id = ?", (model, message_id))
        record = self.get_message(message_id)
        if record is None:
            raise StoreValidationError("message does not exist")
        return record

    def list_messages(
        self,
        conversation_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
        parent_message_id: str | None = None,
        include_archived: bool = False,
    ) -> tuple[MessageRecord, ...]:
        """Return messages after an exclusive sequence cursor, optionally bounded.

        With ``parent_message_id`` set, only messages on that branch are
        returned; with it ``None``, all messages regardless of lineage are
        returned (the pre-branching behavior). Archived messages are excluded
        unless ``include_archived`` is set.
        """
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if isinstance(after_sequence, bool) or not isinstance(after_sequence, int) or after_sequence < 0:
            raise StoreValidationError("message cursor must be a non-negative integer")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1_000):
            raise StoreValidationError("message page limit must be between 1 and 1,000")
        query = "SELECT * FROM messages WHERE conversation_id = ? AND sequence > ?"
        if not include_archived:
            query += " AND archived_at IS NULL"
        params: list[Any] = [conversation_id, after_sequence]
        if parent_message_id is not None:
            parent_message_id = _ensure_identifier(parent_message_id, "parent_message_id")
            query += " AND parent_message_id = ?"
            params.append(parent_message_id)
        query += " ORDER BY sequence"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(
            MessageRecord(
                row["message_id"],
                row["conversation_id"],
                row["role"],
                row["content"],
                int(row["sequence"]),
                row["status"],
                row["failure_code"],
                _from_text(row["created_at"]) or _now(),
                row["parent_message_id"],
                _from_text(row["archived_at"]) if row["archived_at"] is not None else None,
                row["model"],
            )
            for row in rows
        )

    def create_or_get_run(self, run_id: str, conversation_id: str, idempotency_key: str, status: str = "queued") -> RunRecord:
        run_id = _ensure_identifier(run_id, "run_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        idempotency_key = _ensure_identifier(idempotency_key, "idempotency_key")
        if status not in {"queued", "running", "interrupted", "completed", "failed", "cancelled"}:
            raise StoreValidationError("run status is invalid")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            existing = connection.execute("SELECT * FROM runs WHERE conversation_id = ? AND idempotency_key = ?", (conversation_id, idempotency_key)).fetchone()
            if existing:
                return self._run_from_row(existing)
            connection.execute(
                "INSERT INTO runs(run_id, conversation_id, status, idempotency_key, started_at, updated_at, interrupted_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (run_id, conversation_id, status, idempotency_key, timestamp, timestamp),
            )
        return RunRecord(run_id, conversation_id, status, idempotency_key, _from_text(timestamp) or _now(), _from_text(timestamp) or _now(), None)

    def get_run(self, run_id: str) -> RunRecord | None:
        run_id = _ensure_identifier(run_id, "run_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._run_from_row(row) if row else None

    def update_run_status(self, run_id: str, status: str) -> RunRecord:
        if status not in {"queued", "running", "interrupted", "completed", "failed", "cancelled"}:
            raise StoreValidationError("run status is invalid")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                raise StoreValidationError("run does not exist")
            interrupted = timestamp if status == "interrupted" else row["interrupted_at"]
            connection.execute("UPDATE runs SET status = ?, updated_at = ?, interrupted_at = ? WHERE run_id = ?", (status, timestamp, interrupted, run_id))
            updated = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._run_from_row(updated)

    def upsert_conversation_task(
        self,
        task_id: str,
        run_id: str,
        title: str,
        state: str,
        step_count: int,
        max_subagents: int,
        max_steps: int,
        parent_task_id: str | None = None,
    ) -> ConversationTaskRecord:
        """Create or update one normalized task belonging to an existing conversation run."""
        task_id = _ensure_identifier(task_id, "task_id")
        run_id = _ensure_identifier(run_id, "run_id")
        if parent_task_id is not None:
            parent_task_id = _ensure_identifier(parent_task_id, "parent_task_id")
            if parent_task_id == task_id:
                raise StoreValidationError("a conversation task cannot be its own parent")
        if state not in {"running", "completed", "failed", "cancelled"}:
            raise StoreValidationError("conversation task state is invalid")
        if not isinstance(step_count, int) or step_count < 0:
            raise StoreValidationError("conversation task step_count must be a non-negative integer")
        if not isinstance(max_subagents, int) or max_subagents < 0:
            raise StoreValidationError("conversation task max_subagents must be a non-negative integer")
        if not isinstance(max_steps, int) or max_steps < 1:
            raise StoreValidationError("conversation task max_steps must be a positive integer")
        if step_count > max_steps:
            raise StoreValidationError("conversation task step_count exceeds its max_steps budget")
        normalized_title = _ensure_non_empty(title, "conversation task title", 512)
        _assert_no_credentials(normalized_title, "conversation_task.title")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            run = connection.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None:
                raise StoreValidationError("conversation task run does not exist")
            if parent_task_id is not None:
                parent = connection.execute("SELECT run_id FROM conversation_tasks WHERE task_id = ?", (parent_task_id,)).fetchone()
                if parent is None or parent["run_id"] != run_id:
                    raise StoreValidationError("conversation task parent must belong to the same run")
            existing = connection.execute("SELECT created_at FROM conversation_tasks WHERE task_id = ?", (task_id,)).fetchone()
            connection.execute(
                "INSERT INTO conversation_tasks(task_id, run_id, parent_task_id, title, state, step_count, max_subagents, max_steps, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET run_id=excluded.run_id, parent_task_id=excluded.parent_task_id, title=excluded.title, state=excluded.state, step_count=excluded.step_count, max_subagents=excluded.max_subagents, max_steps=excluded.max_steps, updated_at=excluded.updated_at",
                (task_id, run_id, parent_task_id, normalized_title, state, step_count, max_subagents, max_steps, existing["created_at"] if existing else timestamp, timestamp),
            )
            row = connection.execute("SELECT * FROM conversation_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._conversation_task_from_row(row)

    def get_conversation_task(self, task_id: str) -> ConversationTaskRecord | None:
        task_id = _ensure_identifier(task_id, "task_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM conversation_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._conversation_task_from_row(row) if row else None

    def list_conversation_tasks_for_run(self, run_id: str) -> tuple[ConversationTaskRecord, ...]:
        run_id = _ensure_identifier(run_id, "run_id")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM conversation_tasks WHERE run_id = ? ORDER BY created_at, task_id", (run_id,)
            ).fetchall()
        return tuple(self._conversation_task_from_row(row) for row in rows)

    def list_recoverable_conversation_tasks(self) -> tuple[ConversationTaskRecord, ...]:
        """Return tasks only for queued, running, or interrupted runs after a restart."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT task.* FROM conversation_tasks AS task "
                "JOIN runs AS run ON run.run_id = task.run_id "
                "WHERE run.status IN ('queued', 'running', 'interrupted') "
                "ORDER BY task.created_at, task.task_id"
            ).fetchall()
        return tuple(self._conversation_task_from_row(row) for row in rows)

    def append_activity(self, event_id: str, run_id: str, conversation_id: str, event_type: str, status: str, summary: str, payload: Mapping[str, Any] | None = None, occurred_at: datetime | None = None) -> ActivityRecord:
        event_id = _ensure_identifier(event_id, "event_id")
        run_id = _ensure_identifier(run_id, "run_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        _assert_no_credentials(summary, "activity.summary")
        _assert_no_credentials(dict(payload or {}), "activity.payload")
        when = occurred_at or _now()
        encoded = _json(dict(payload or {}))
        with self.transaction() as connection:
            run = connection.execute("SELECT conversation_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not run or run["conversation_id"] != conversation_id:
                raise StoreValidationError("activity run does not belong to conversation")
            row = connection.execute("SELECT COALESCE(MAX(sequence), 0) AS sequence FROM activity_events WHERE run_id = ?", (run_id,)).fetchone()
            sequence = int(row["sequence"]) + 1
            connection.execute(
                "INSERT INTO activity_events(event_id, run_id, conversation_id, sequence, event_type, status, summary, payload_json, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, run_id, conversation_id, sequence, _ensure_non_empty(event_type, "event_type", 128), _ensure_non_empty(status, "status", 64), _ensure_non_empty(summary, "summary", 4096), encoded, _to_text(when)),
            )
        return ActivityRecord(event_id, run_id, conversation_id, sequence, event_type, status, summary, dict(payload or {}), when)

    def list_activity(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[ActivityRecord, ...]:
        """Return activity after an exclusive sequence cursor, optionally bounded."""
        run_id = _ensure_identifier(run_id, "run_id")
        if isinstance(after_sequence, bool) or not isinstance(after_sequence, int) or after_sequence < 0:
            raise StoreValidationError("activity cursor must be a non-negative integer")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1_000):
            raise StoreValidationError("activity page limit must be between 1 and 1,000")
        query = "SELECT * FROM activity_events WHERE run_id = ? AND sequence > ? ORDER BY sequence"
        params: tuple[Any, ...] = (run_id, after_sequence)
        if limit is not None:
            query += " LIMIT ?"
            params = (run_id, after_sequence, limit)
        with self._lock:
            rows = self._connection.execute(query, params).fetchall()
        return tuple(
            ActivityRecord(
                row["event_id"],
                row["run_id"],
                row["conversation_id"],
                int(row["sequence"]),
                row["event_type"],
                row["status"],
                row["summary"],
                _decode(row["payload_json"]),
                _from_text(row["occurred_at"]) or _now(),
            )
            for row in rows
        )

    def record_attachment(self, attachment_id: str, conversation_id: str, relative_path: str, media_type: str, digest: str, size_bytes: int) -> AttachmentRecord:
        attachment_id = _ensure_identifier(attachment_id, "attachment_id")
        _assert_no_credentials({"relative_path": relative_path, "media_type": media_type}, "attachment")
        if Path(relative_path).is_absolute() or ".." in Path(relative_path).parts:
            raise StoreValidationError("attachment path must be a contained relative path")
        if size_bytes < 0:
            raise StoreValidationError("attachment size cannot be negative")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute("INSERT INTO attachments(attachment_id, conversation_id, relative_path, media_type, digest, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (attachment_id, conversation_id, relative_path, _ensure_non_empty(media_type, "media_type", 256), _ensure_non_empty(digest, "digest", 256), size_bytes, timestamp))
        return AttachmentRecord(attachment_id, conversation_id, relative_path, media_type, digest, size_bytes, _from_text(timestamp) or _now())

    def get_attachment(self, attachment_id: str) -> AttachmentRecord | None:
        """Return one durable contained attachment or artifact record by identifier."""
        attachment_id = _ensure_identifier(attachment_id, "attachment_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM attachments WHERE attachment_id = ?", (attachment_id,)).fetchone()
        if row is None:
            return None
        return AttachmentRecord(
            row["attachment_id"], row["conversation_id"], row["relative_path"], row["media_type"],
            row["digest"], int(row["size_bytes"]), _from_text(row["created_at"]) or _now(),
        )

    def list_attachments(self, conversation_id: str) -> tuple[AttachmentRecord, ...]:
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM attachments WHERE conversation_id = ? ORDER BY created_at, attachment_id", (conversation_id,)
            ).fetchall()
        return tuple(
            AttachmentRecord(
                row["attachment_id"], row["conversation_id"], row["relative_path"], row["media_type"],
                row["digest"], int(row["size_bytes"]), _from_text(row["created_at"]) or _now(),
            )
            for row in rows
        )

    def record_approval(self, approval_id: str, conversation_id: str, capability: str, scope: str, decision: str, expires_at: datetime | None = None) -> ApprovalRecord:
        approval_id = _ensure_identifier(approval_id, "approval_id")
        _assert_no_credentials({"capability": capability, "scope": scope}, "approval")
        if decision not in {"allow", "deny", "revoke"}:
            raise StoreValidationError("approval decision is invalid")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute("INSERT INTO approvals(approval_id, conversation_id, capability, scope, decision, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (approval_id, conversation_id, _ensure_non_empty(capability, "capability", 128), _ensure_non_empty(scope, "scope", 512), decision, _to_text(expires_at) if expires_at else None, timestamp))
        return ApprovalRecord(approval_id, conversation_id, capability, scope, decision, expires_at, _from_text(timestamp) or _now())

    def list_approvals(self, conversation_id: str, *, capability: str | None = None) -> tuple[ApprovalRecord, ...]:
        """Every unexpired approval decision for one conversation (C25).

        Rows are ordered oldest first so a caller that keeps the last value per
        ``(capability, scope)`` sees the newest decision win. ``None`` expiry
        means the decision never lapses.
        """
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if capability is not None:
            capability = _ensure_non_empty(capability, "capability", 128)
        params: list[Any] = [conversation_id, _to_text(_now())]
        sql = "SELECT * FROM approvals WHERE conversation_id = ? AND (expires_at IS NULL OR expires_at > ?)"
        if capability is not None:
            sql += " AND capability = ?"
            params.append(capability)
        sql += " ORDER BY created_at, approval_id"
        with self._lock:
            rows = self._connection.execute(sql, params).fetchall()
        return tuple(
            ApprovalRecord(
                row["approval_id"], row["conversation_id"], row["capability"], row["scope"], row["decision"],
                _from_text(row["expires_at"]) if row["expires_at"] is not None else None,
                _from_text(row["created_at"]) or _now(),
            )
            for row in rows
        )

    def upsert_provider_profile(
        self,
        provider_id: str,
        display_name: str,
        credential_reference: str,
        configuration: Mapping[str, Any] | None = None,
    ) -> ProviderProfileRecord:
        provider_id = _ensure_identifier(provider_id, "provider_id")
        _assert_no_credentials(display_name, "provider.display_name")
        if not credential_reference.startswith(("keyring://", "secret://", "env://")):
            raise CredentialBoundaryError("provider credentials must be an approved external credential reference")
        normalized_configuration = dict(configuration or {})
        _assert_no_credentials(normalized_configuration, "provider.configuration")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT created_at FROM provider_profiles WHERE provider_id = ?", (provider_id,)).fetchone()
            connection.execute(
                "INSERT INTO provider_profiles(provider_id, display_name, credential_reference, configuration_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(provider_id) DO UPDATE SET display_name=excluded.display_name, credential_reference=excluded.credential_reference, configuration_json=excluded.configuration_json, updated_at=excluded.updated_at",
                (provider_id, _ensure_non_empty(display_name, "display_name", 256), credential_reference, _json(normalized_configuration), row["created_at"] if row else timestamp, timestamp),
            )
            stored = connection.execute("SELECT * FROM provider_profiles WHERE provider_id = ?", (provider_id,)).fetchone()
        return self._provider_profile_from_row(stored)

    def get_provider_profile(self, provider_id: str) -> ProviderProfileRecord | None:
        provider_id = _ensure_identifier(provider_id, "provider_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM provider_profiles WHERE provider_id = ?", (provider_id,)).fetchone()
        return self._provider_profile_from_row(row) if row else None

    def list_provider_profiles(self) -> tuple[ProviderProfileRecord, ...]:
        with self._lock:
            rows = self._connection.execute("SELECT * FROM provider_profiles ORDER BY provider_id").fetchall()
        return tuple(self._provider_profile_from_row(row) for row in rows)

    def delete_provider_profile(self, provider_id: str) -> bool:
        """Remove one durable provider profile without touching its external keyring entry."""
        provider_id = _ensure_identifier(provider_id, "provider_id")
        with self.transaction() as connection:
            deleted = connection.execute("DELETE FROM provider_profiles WHERE provider_id = ?", (provider_id,)).rowcount
        return deleted == 1

    def record_provider_route(self, route_id: str, conversation_id: str, provider_id: str, model_id: str, reason: str) -> ProviderRouteRecord:
        route_id = _ensure_identifier(route_id, "route_id")
        _assert_no_credentials(reason, "provider_route.reason")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT COALESCE(MAX(route_sequence), 0) AS route_sequence FROM provider_routes WHERE conversation_id = ?", (conversation_id,)).fetchone()
            sequence = int(row["route_sequence"]) + 1
            connection.execute("INSERT INTO provider_routes(route_id, conversation_id, provider_id, model_id, reason, route_sequence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (route_id, conversation_id, _ensure_identifier(provider_id, "provider_id"), _ensure_model_id(model_id, "model_id"), _ensure_non_empty(reason, "reason", 1024), sequence, timestamp))
        return ProviderRouteRecord(route_id, conversation_id, provider_id, model_id, reason, sequence, _from_text(timestamp) or _now())

    def record_provider_usage(
        self,
        usage_id: str,
        conversation_id: str,
        provider_id: str,
        model_id: str,
        input_tokens: int | None,
        output_tokens: int | None,
        certainty: str,
        details: Mapping[str, Any] | None = None,
        recorded_at: datetime | None = None,
    ) -> ProviderUsageRecord:
        """Append one credential-safe normalized provider usage observation."""
        usage_id = _ensure_identifier(usage_id, "usage_id")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        provider_id = _ensure_identifier(provider_id, "provider_id")
        model_id = _ensure_model_id(model_id, "model_id")
        if certainty not in {"reported", "error_confirmed", "estimated"}:
            raise StoreValidationError("provider usage certainty is invalid")
        for field, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1_000_000_000):
                raise StoreValidationError(f"provider usage {field} must be a non-negative bounded integer or null")
        normalized_details = dict(details or {})
        _assert_no_credentials(normalized_details, "provider_usage.details")
        encoded_details = _json(normalized_details)
        if len(encoded_details) > 16_384:
            raise StoreValidationError("provider usage details exceed the 16 KiB safety limit")
        when = recorded_at or _now()
        timestamp = _to_text(when)
        with self.transaction() as connection:
            conversation = connection.execute("SELECT 1 FROM conversations WHERE conversation_id = ?", (conversation_id,)).fetchone()
            if conversation is None:
                raise StoreValidationError("provider usage conversation does not exist")
            connection.execute(
                "INSERT INTO provider_usage(usage_id, conversation_id, provider_id, model_id, input_tokens, output_tokens, certainty, details_json, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (usage_id, conversation_id, provider_id, model_id, input_tokens, output_tokens, certainty, encoded_details, timestamp),
            )
            row = connection.execute("SELECT * FROM provider_usage WHERE usage_id = ?", (usage_id,)).fetchone()
        return self._provider_usage_from_row(row)

    def list_provider_usage(
        self,
        provider_id: str | None = None,
        conversation_id: str | None = None,
    ) -> tuple[ProviderUsageRecord, ...]:
        if provider_id is not None:
            provider_id = _ensure_identifier(provider_id, "provider_id")
        if conversation_id is not None:
            conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        clauses: list[str] = []
        params: list[str] = []
        if provider_id is not None:
            clauses.append("provider_id = ?")
            params.append(provider_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        query = "SELECT * FROM provider_usage"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY recorded_at, usage_id"
        with self._lock:
            rows = self._connection.execute(query, tuple(params)).fetchall()
        return tuple(self._provider_usage_from_row(row) for row in rows)

    def create_memory_node(
        self,
        node_id: str,
        path: str,
        scope: str,
        kind: str,
        content: str = "",
        metadata: Mapping[str, Any] | None = None,
        consent_state: str = "proposed",
        parent_id: str | None = None,
        author: str = "user",
    ) -> MemoryNodeRecord:
        node_id = _ensure_identifier(node_id, "node_id")
        _assert_no_credentials(author, "memory.author")
        normalized_path = _normalize_memory_path(path)
        if parent_id is not None:
            parent_id = _ensure_identifier(parent_id, "parent_id")
        if consent_state not in {"proposed", "approved", "automatic"}:
            raise StoreValidationError("memory consent_state is invalid")
        if not isinstance(content, str) or len(content) > 1_000_000:
            raise StoreValidationError("memory content must be text up to 1,000,000 characters")
        payload = dict(metadata or {})
        _assert_no_credentials(payload, "memory.metadata")
        _assert_no_credentials(content, "memory.content")
        timestamp = _to_text(_now())
        name = normalized_path.rsplit("/", 1)[1]
        with self.transaction() as connection:
            if parent_id is not None:
                parent = connection.execute("SELECT path, deleted_at FROM memory_nodes WHERE node_id = ?", (parent_id,)).fetchone()
                if not parent or parent["deleted_at"] is not None:
                    raise StoreValidationError("memory parent does not exist or is deleted")
                if normalized_path.rsplit("/", 1)[0] != parent["path"]:
                    raise StoreValidationError("memory path must be a direct child of the selected parent")
            connection.execute(
                "INSERT INTO memory_nodes(node_id, parent_id, path, name, scope, kind, content, metadata_json, consent_state, revision, created_at, updated_at, deleted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)",
                (node_id, parent_id, normalized_path, name, _ensure_non_empty(scope, "scope", 256), _ensure_non_empty(kind, "kind", 128), content, _json(payload), consent_state, timestamp, timestamp),
            )
            connection.execute(
                "INSERT INTO memory_revisions(revision_id, node_id, revision, content, metadata_json, author, created_at) VALUES (?, ?, 1, ?, ?, ?, ?)",
                (new_identifier("memory-revision"), node_id, content, _json(payload), _ensure_non_empty(author, "author", 256), timestamp),
            )
            connection.execute("INSERT INTO memory_fts(node_id, path, name, content) VALUES (?, ?, ?, ?)", (node_id, normalized_path, name, content))
        return MemoryNodeRecord(node_id, parent_id, normalized_path, name, scope, kind, content, payload, consent_state, 1, _from_text(timestamp) or _now(), _from_text(timestamp) or _now(), None)

    def get_memory_node(self, node_id: str, include_deleted: bool = False) -> MemoryNodeRecord | None:
        with self._lock:
            query = "SELECT * FROM memory_nodes WHERE node_id = ?"
            if not include_deleted:
                query += " AND deleted_at IS NULL"
            row = self._connection.execute(query, (node_id,)).fetchone()
        return self._memory_node_from_row(row) if row else None

    def get_memory_node_by_path(self, path: str, include_deleted: bool = False) -> MemoryNodeRecord | None:
        normalized_path = _normalize_memory_path(path)
        with self._lock:
            query = "SELECT * FROM memory_nodes WHERE path = ?"
            if not include_deleted:
                query += " AND deleted_at IS NULL"
            row = self._connection.execute(query, (normalized_path,)).fetchone()
        return self._memory_node_from_row(row) if row else None

    def list_memory_children(self, parent_id: str | None, include_deleted: bool = False) -> tuple[MemoryNodeRecord, ...]:
        with self._lock:
            query = "SELECT * FROM memory_nodes WHERE parent_id IS ?"
            if not include_deleted:
                query += " AND deleted_at IS NULL"
            query += " ORDER BY name, node_id"
            rows = self._connection.execute(query, (parent_id,)).fetchall()
        return tuple(self._memory_node_from_row(row) for row in rows)

    def revise_memory_node(
        self,
        node_id: str,
        *,
        content: str,
        metadata: Mapping[str, Any] | None = None,
        consent_state: str | None = None,
        author: str = "user",
    ) -> MemoryNodeRecord:
        if not isinstance(content, str) or len(content) > 1_000_000:
            raise StoreValidationError("memory content must be text up to 1,000,000 characters")
        _assert_no_credentials(content, "memory.content")
        _assert_no_credentials(author, "memory.author")
        if consent_state is not None and consent_state not in {"proposed", "approved", "automatic"}:
            raise StoreValidationError("memory consent_state is invalid")
        payload = dict(metadata or {})
        _assert_no_credentials(payload, "memory.metadata")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ? AND deleted_at IS NULL", (node_id,)).fetchone()
            if not row:
                raise StoreValidationError("active memory node does not exist")
            revision = int(row["revision"]) + 1
            next_consent = consent_state or row["consent_state"]
            connection.execute("UPDATE memory_nodes SET content = ?, metadata_json = ?, consent_state = ?, revision = ?, updated_at = ? WHERE node_id = ?", (content, _json(payload), next_consent, revision, timestamp, node_id))
            connection.execute("INSERT INTO memory_revisions(revision_id, node_id, revision, content, metadata_json, author, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (new_identifier("memory-revision"), node_id, revision, content, _json(payload), _ensure_non_empty(author, "author", 256), timestamp))
            connection.execute("DELETE FROM memory_fts WHERE node_id = ?", (node_id,))
            connection.execute("INSERT INTO memory_fts(node_id, path, name, content) VALUES (?, ?, ?, ?)", (node_id, row["path"], row["name"], content))
            updated = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ?", (node_id,)).fetchone()
        return self._memory_node_from_row(updated)

    def list_memory_revisions(self, node_id: str) -> tuple[MemoryRevisionRecord, ...]:
        with self._lock:
            rows = self._connection.execute("SELECT * FROM memory_revisions WHERE node_id = ? ORDER BY revision DESC", (node_id,)).fetchall()
        return tuple(MemoryRevisionRecord(row["revision_id"], row["node_id"], int(row["revision"]), row["content"], _decode(row["metadata_json"]), row["author"], _from_text(row["created_at"]) or _now()) for row in rows)

    def soft_delete_memory_node(self, node_id: str) -> MemoryNodeRecord:
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ? AND deleted_at IS NULL", (node_id,)).fetchone()
            if not row:
                raise StoreValidationError("active memory node does not exist")
            descendant = connection.execute("SELECT 1 FROM memory_nodes WHERE parent_id = ? AND deleted_at IS NULL LIMIT 1", (node_id,)).fetchone()
            if descendant:
                raise StoreValidationError("memory nodes with active children must be deleted from leaves upward")
            connection.execute("UPDATE memory_nodes SET deleted_at = ?, updated_at = ? WHERE node_id = ?", (timestamp, timestamp, node_id))
            connection.execute("DELETE FROM memory_fts WHERE node_id = ?", (node_id,))
            updated = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ?", (node_id,)).fetchone()
        return self._memory_node_from_row(updated)

    def purge_memory_subtree(self, path: str) -> int:
        """Delete a memory directory and everything under it, for good.

        This is for a tree that belongs to something which no longer exists, such
        as a bot that was deleted: nothing can reach those notes again, so leaving
        them as soft-deleted rows only keeps them on disk forever. The rows are
        removed leaves first, because ``memory_nodes.parent_id`` is RESTRICT and a
        parent cannot go before its children. Returns how many nodes were removed.
        """
        root = _normalize_memory_path(path)
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT node_id, path FROM memory_nodes WHERE path = ? OR path LIKE ? ORDER BY length(path) DESC",
                (root, f"{root}/%"),
            ).fetchall()
            for row in rows:
                connection.execute("DELETE FROM memory_fts WHERE node_id = ?", (row["node_id"],))
                connection.execute("DELETE FROM memory_embeddings WHERE node_id = ?", (row["node_id"],))
                connection.execute("DELETE FROM memory_nodes WHERE node_id = ?", (row["node_id"],))
        return len(rows)

    def restore_memory_node(self, node_id: str) -> MemoryNodeRecord:
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if not row or row["deleted_at"] is None:
                raise StoreValidationError("deleted memory node does not exist")
            if row["parent_id"] is not None:
                parent = connection.execute("SELECT deleted_at FROM memory_nodes WHERE node_id = ?", (row["parent_id"],)).fetchone()
                if not parent or parent["deleted_at"] is not None:
                    raise StoreValidationError("cannot restore a node whose parent is absent or deleted")
            connection.execute("UPDATE memory_nodes SET deleted_at = NULL, updated_at = ? WHERE node_id = ?", (timestamp, node_id))
            connection.execute("INSERT INTO memory_fts(node_id, path, name, content) VALUES (?, ?, ?, ?)", (node_id, row["path"], row["name"], row["content"]))
            updated = connection.execute("SELECT * FROM memory_nodes WHERE node_id = ?", (node_id,)).fetchone()
        return self._memory_node_from_row(updated)

    def search_memory(self, query: str, *, scope: str | None = None, limit: int = 25) -> tuple[MemoryNodeRecord, ...]:
        text = _ensure_non_empty(query, "memory query", 512)
        if not 1 <= limit <= 100:
            raise StoreValidationError("memory search limit must be between 1 and 100")
        if scope is not None:
            scope = _ensure_non_empty(scope, "scope", 256)
        try:
            with self._lock:
                statement = "SELECT n.* FROM memory_fts JOIN memory_nodes AS n ON n.node_id = memory_fts.node_id WHERE memory_fts MATCH ? AND n.deleted_at IS NULL"
                parameters: list[Any] = [text]
                if scope is not None:
                    statement += " AND n.scope = ?"
                    parameters.append(scope)
                statement += " ORDER BY bm25(memory_fts), n.path LIMIT ?"
                parameters.append(limit)
                rows = self._connection.execute(statement, tuple(parameters)).fetchall()
        except sqlite3.OperationalError as exc:
            raise StoreValidationError("memory search query is not valid FTS syntax") from exc
        return tuple(self._memory_node_from_row(row) for row in rows)

    # -- memory embeddings ---------------------------------------------------

    def put_memory_embedding(
        self,
        node_id: str,
        model_id: str,
        revision: int,
        vector: Sequence[float],
        content_sha256: str,
    ) -> MemoryEmbeddingRecord:
        """Store one node revision's vector for one model, replacing an older one.

        The key is ``(node_id, model_id)``: a node has one current vector per
        model, and re-indexing the same text is idempotent. A vector that came
        from a different revision replaces the row, which is what makes a
        revised note stop matching its old meaning.
        """
        node_id = _ensure_identifier(node_id, "node_id")
        model = _ensure_non_empty(model_id, "model_id", 128)
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise StoreValidationError("memory embedding revision must be a positive integer")
        values = tuple(float(value) for value in vector)
        if not values or len(values) > 8192:
            raise StoreValidationError("memory embedding must have between 1 and 8192 dimensions")
        digest = str(content_sha256 or "")
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise StoreValidationError("memory embedding content digest must be a lowercase sha256 hex digest")
        payload = array("f", values).tobytes()
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            node = connection.execute("SELECT revision FROM memory_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if node is None:
                raise StoreValidationError("memory node does not exist")
            existing = connection.execute(
                "SELECT created_at FROM memory_embeddings WHERE node_id = ? AND model_id = ?", (node_id, model)
            ).fetchone()
            connection.execute(
                "INSERT INTO memory_embeddings(node_id, model_id, revision, dimensions, vector, content_sha256, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(node_id, model_id) DO UPDATE SET revision=excluded.revision, dimensions=excluded.dimensions, "
                "vector=excluded.vector, content_sha256=excluded.content_sha256, updated_at=excluded.updated_at",
                (
                    node_id,
                    model,
                    revision,
                    len(values),
                    payload,
                    digest,
                    existing["created_at"] if existing else timestamp,
                    timestamp,
                ),
            )
            row = connection.execute(
                "SELECT * FROM memory_embeddings WHERE node_id = ? AND model_id = ?", (node_id, model)
            ).fetchone()
        return self._memory_embedding_from_row(row)

    def get_memory_embedding(self, node_id: str, model_id: str) -> MemoryEmbeddingRecord | None:
        node_id = _ensure_identifier(node_id, "node_id")
        model = _ensure_non_empty(model_id, "model_id", 128)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM memory_embeddings WHERE node_id = ? AND model_id = ?", (node_id, model)
            ).fetchone()
        return self._memory_embedding_from_row(row) if row else None

    def list_memory_embeddings(
        self, *, model_id: str | None = None, limit: int = 5_000
    ) -> tuple[MemoryEmbeddingRecord, ...]:
        """Every stored vector for one model, for a recall pass over the whole set."""
        if not 1 <= limit <= 100_000:
            raise StoreValidationError("memory embedding limit must be between 1 and 100000")
        statement = "SELECT * FROM memory_embeddings"
        parameters: list[Any] = []
        if model_id is not None:
            statement += " WHERE model_id = ?"
            parameters.append(_ensure_non_empty(model_id, "model_id", 128))
        statement += " ORDER BY node_id LIMIT ?"
        parameters.append(limit)
        with self._lock:
            rows = self._connection.execute(statement, tuple(parameters)).fetchall()
        return tuple(self._memory_embedding_from_row(row) for row in rows)

    def delete_memory_embedding(self, node_id: str, model_id: str | None = None) -> int:
        """Drop a node's vectors, for one model or all of them."""
        node_id = _ensure_identifier(node_id, "node_id")
        with self.transaction() as connection:
            if model_id is None:
                cursor = connection.execute("DELETE FROM memory_embeddings WHERE node_id = ?", (node_id,))
            else:
                cursor = connection.execute(
                    "DELETE FROM memory_embeddings WHERE node_id = ? AND model_id = ?",
                    (node_id, _ensure_non_empty(model_id, "model_id", 128)),
                )
        return int(cursor.rowcount or 0)

    def enqueue_retry(self, operation_id: str, operation_type: str, payload: Mapping[str, Any], idempotency_key: str, next_attempt_at: datetime, expires_at: datetime | None = None) -> RetryQueueRecord:
        operation_id = _ensure_identifier(operation_id, "operation_id")
        idempotency_key = _ensure_identifier(idempotency_key, "idempotency_key")
        _assert_no_credentials(dict(payload), "retry.payload")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            same_operation = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
            if same_operation:
                if same_operation["idempotency_key"] != idempotency_key:
                    raise StoreValidationError("operation_id is already bound to a different idempotency key")
                return self._retry_from_row(same_operation)
            same_key = connection.execute("SELECT * FROM retry_queue WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if same_key:
                return self._retry_from_row(same_key)
            connection.execute("INSERT INTO retry_queue(operation_id, operation_type, payload_json, idempotency_key, attempt_count, next_attempt_at, expires_at, state, lease_owner, lease_expires_at, created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?, 'pending', NULL, NULL, ?, ?)", (operation_id, _ensure_non_empty(operation_type, "operation_type", 128), _json(dict(payload)), idempotency_key, _to_text(next_attempt_at), _to_text(expires_at) if expires_at else None, timestamp, timestamp))
        return RetryQueueRecord(operation_id, operation_type, dict(payload), idempotency_key, 0, next_attempt_at, expires_at, "pending", None, None, _from_text(timestamp) or _now(), _from_text(timestamp) or _now())

    def get_retry(self, operation_id: str) -> RetryQueueRecord | None:
        operation_id = _ensure_identifier(operation_id, "operation_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
        return self._retry_from_row(row) if row is not None else None

    def list_retries(self, states: tuple[str, ...] | None = None, *, limit: int = 200) -> tuple[RetryQueueRecord, ...]:
        """Every durable background job, newest first, for the jobs panel (C22)."""
        if not 1 <= limit <= 1000:
            raise StoreValidationError("retry list limit must be between 1 and 1000")
        selected = tuple(dict.fromkeys(str(state) for state in states)) if states else ()
        for state in selected:
            if state not in {"pending", "running", "succeeded", "failed", "cancelled", "expired"}:
                raise StoreValidationError("retry state filter is invalid")
        statement = "SELECT * FROM retry_queue"
        parameters: list[Any] = []
        if selected:
            statement += f" WHERE state IN ({', '.join('?' for _ in selected)})"
            parameters.extend(selected)
        statement += " ORDER BY updated_at DESC, operation_id LIMIT ?"
        parameters.append(limit)
        with self._lock:
            rows = self._connection.execute(statement, tuple(parameters)).fetchall()
        return tuple(self._retry_from_row(row) for row in rows)

    def due_retries(self, now: datetime | None = None) -> tuple[RetryQueueRecord, ...]:
        moment = _to_text(now or _now())
        with self._lock:
            rows = self._connection.execute("SELECT * FROM retry_queue WHERE state = 'pending' AND next_attempt_at <= ? AND (expires_at IS NULL OR expires_at > ?) ORDER BY next_attempt_at, operation_id", (moment, moment)).fetchall()
        return tuple(self._retry_from_row(row) for row in rows)

    def claim_due_retries(
        self,
        worker_id: str,
        *,
        now: datetime | None = None,
        lease_seconds: int = 60,
        limit: int = 10,
    ) -> tuple[RetryQueueRecord, ...]:
        """Atomically claim eligible retry records for exactly one worker."""
        worker_id = _ensure_identifier(worker_id, "worker_id")
        if not 1 <= lease_seconds <= 3600:
            raise StoreValidationError("retry lease_seconds must be between 1 and 3600")
        if not 1 <= limit <= 100:
            raise StoreValidationError("retry claim limit must be between 1 and 100")
        moment_value = now or _now()
        moment = _to_text(moment_value)
        lease_until = _to_text(moment_value + timedelta(seconds=lease_seconds))
        claimed: list[RetryQueueRecord] = []
        with self.transaction() as connection:
            connection.execute("UPDATE retry_queue SET state = 'pending', lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE state = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?", (moment, moment))
            connection.execute("UPDATE retry_queue SET state = 'expired', lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE state IN ('pending', 'running') AND expires_at IS NOT NULL AND expires_at <= ?", (moment, moment))
            rows = connection.execute("SELECT operation_id FROM retry_queue WHERE state = 'pending' AND next_attempt_at <= ? AND (expires_at IS NULL OR expires_at > ?) ORDER BY next_attempt_at, operation_id LIMIT ?", (moment, moment, limit)).fetchall()
            for row in rows:
                cursor = connection.execute("UPDATE retry_queue SET state = 'running', lease_owner = ?, lease_expires_at = ?, attempt_count = attempt_count + 1, updated_at = ? WHERE operation_id = ? AND state = 'pending'", (worker_id, lease_until, moment, row["operation_id"]))
                if cursor.rowcount != 1:
                    continue
                updated = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (row["operation_id"],)).fetchone()
                claimed.append(self._retry_from_row(updated))
        return tuple(claimed)

    def finish_claimed_retry(
        self,
        operation_id: str,
        worker_id: str,
        *,
        state: str,
        next_attempt_at: datetime | None = None,
    ) -> RetryQueueRecord:
        """Finish or reschedule an operation currently leased by ``worker_id``."""
        if state not in {"pending", "succeeded", "failed", "cancelled", "expired"}:
            raise StoreValidationError("claimed retry can only be rescheduled, succeeded, cancelled, or expired")
        worker_id = _ensure_identifier(worker_id, "worker_id")
        if state == "pending" and next_attempt_at is None:
            raise StoreValidationError("rescheduled retry requires next_attempt_at")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
            if not row or row["state"] != "running" or row["lease_owner"] != worker_id:
                raise StoreValidationError("retry operation is not claimed by this worker")
            if row["lease_expires_at"] is not None and row["lease_expires_at"] <= timestamp:
                raise StoreValidationError("retry lease expired before completion")
            scheduled = _to_text(next_attempt_at) if next_attempt_at else row["next_attempt_at"]
            connection.execute("UPDATE retry_queue SET state = ?, next_attempt_at = ?, lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE operation_id = ?", (state, scheduled, timestamp, operation_id))
            updated = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
        return self._retry_from_row(updated)

    def cancel_retry(self, operation_id: str) -> RetryQueueRecord:
        """Durably cancel pending or leased retry work without incrementing attempts."""
        operation_id = _ensure_identifier(operation_id, "operation_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
            if not row:
                raise StoreValidationError("retry operation does not exist")
            if row["state"] in {"pending", "running"}:
                connection.execute(
                    "UPDATE retry_queue SET state = 'cancelled', lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE operation_id = ?",
                    (timestamp, operation_id),
                )
                row = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
        return self._retry_from_row(row)

    def mark_retry_attempt(self, operation_id: str, *, next_attempt_at: datetime | None = None, state: str = "pending") -> RetryQueueRecord:
        if state not in {"pending", "running", "cancelled", "succeeded", "failed", "expired"}:
            raise StoreValidationError("retry state is invalid")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
            if not row:
                raise StoreValidationError("retry operation does not exist")
            attempt_count = int(row["attempt_count"]) + 1
            scheduled = _to_text(next_attempt_at) if next_attempt_at else row["next_attempt_at"]
            connection.execute("UPDATE retry_queue SET attempt_count = ?, next_attempt_at = ?, state = ?, lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE operation_id = ?", (attempt_count, scheduled, state, timestamp, operation_id))
            updated = connection.execute("SELECT * FROM retry_queue WHERE operation_id = ?", (operation_id,)).fetchone()
        return self._retry_from_row(updated)

    def export_safe_snapshot(self) -> dict[str, Any]:
        """Return non-secret local state for user-controlled export and diagnostics."""
        with self._lock:
            tables = (
                "settings",
                "workspaces",
                "conversations",
                "messages",
                "runs",
                "conversation_tasks",
                "activity_events",
                "attachments",
                "approvals",
                "conversation_state",
                "pending_approvals",
                "citations",
                "provider_routes",
                "provider_usage",
                "retry_queue",
                "memory_links",
            )
            snapshot: dict[str, Any] = {"schema_version": _SCHEMA_VERSION, "exported_at": _to_text(_now())}
            for table in tables:
                rows = self._connection.execute(f"SELECT * FROM {table}").fetchall()
                normalized_rows: list[dict[str, Any]] = []
                for row in rows:
                    item = dict(row)
                    for key in tuple(item):
                        if key.endswith("_json") and isinstance(item[key], str):
                            item[key] = _decode(item[key])
                    normalized_rows.append(item)
                snapshot[table] = normalized_rows
        _assert_no_credentials(snapshot, "safe_export")
        return snapshot

    @staticmethod
    def _provider_usage_from_row(row: sqlite3.Row) -> ProviderUsageRecord:
        return ProviderUsageRecord(
            row["usage_id"],
            row["conversation_id"],
            row["provider_id"],
            row["model_id"],
            int(row["input_tokens"]) if row["input_tokens"] is not None else None,
            int(row["output_tokens"]) if row["output_tokens"] is not None else None,
            row["certainty"],
            _decode(row["details_json"]),
            _from_text(row["recorded_at"]) or _now(),
        )

    @staticmethod
    def _conversation_state_from_row(row: sqlite3.Row) -> ConversationStateRecord:
        return ConversationStateRecord(
            row["conversation_id"],
            row["goal"],
            row["goal_status"],
            tuple(_decode(row["todos_json"])),
            _decode(row["plan_json"]) if row["plan_json"] is not None else None,
            _decode(row["tool_policy_json"]),
            _from_text(row["updated_at"]) or _now(),
        )

    @staticmethod
    def _pending_approval_from_row(row: sqlite3.Row) -> PendingApprovalRecord:
        return PendingApprovalRecord(
            row["approval_id"],
            row["conversation_id"],
            _decode(row["block_json"]),
            row["state"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["expires_at"]) or _now(),
        )

    @staticmethod
    def _message_search_hit_from_row(row: sqlite3.Row) -> MessageSearchHit:
        return MessageSearchHit(
            row["message_id"],
            row["conversation_id"],
            row["role"],
            int(row["sequence"]),
            str(row["snippet"] or ""),
            _from_text(row["created_at"]) or _now(),
        )

    @staticmethod
    def _conversation_task_from_row(row: sqlite3.Row) -> ConversationTaskRecord:
        return ConversationTaskRecord(
            row["task_id"],
            row["run_id"],
            row["parent_task_id"],
            row["title"],
            row["state"],
            int(row["step_count"]),
            int(row["max_subagents"]),
            int(row["max_steps"]),
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    @staticmethod
    def _scheduled_task_from_row(row: sqlite3.Row) -> ScheduledTaskRecord:
        return ScheduledTaskRecord(
            row["task_id"],
            row["name"],
            int(row["interval_seconds"]),
            row["state"],
            _from_text(row["next_run_at"]) or _now(),
            _decode(row["payload_json"]),
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    @staticmethod
    def _workspace_change_from_row(row: sqlite3.Row) -> WorkspaceChangeRecord:
        return WorkspaceChangeRecord(
            row["change_id"],
            row["workspace_id"],
            row["relative_path"],
            bytes(row["before_content"]) if row["before_content"] is not None else None,
            bytes(row["after_content"]),
            row["before_digest"],
            row["after_digest"],
            row["diff"],
            row["state"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    @staticmethod
    def _provider_profile_from_row(row: sqlite3.Row) -> ProviderProfileRecord:
        return ProviderProfileRecord(
            row["provider_id"],
            row["display_name"],
            row["credential_reference"],
            _decode(row["configuration_json"]),
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    # -- projects -----------------------------------------------------------

    def create_project(self, project_id: str, name: str, instruction: str = "", memory: str = "") -> ProjectRecord:
        project_id = _ensure_identifier(project_id, "project_id")
        _assert_no_credentials(instruction, "project.instruction")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO projects(project_id, name, instruction, memory, created_at, updated_at, archived_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (project_id, _ensure_non_empty(name, "name", 200), instruction, memory, timestamp, timestamp),
            )
        return ProjectRecord(project_id, name, instruction, memory, _from_text(timestamp) or _now(), _from_text(timestamp) or _now(), None)

    def create_prompt(self, prompt_id: str, name: str, body: str) -> PromptPresetRecord:
        prompt_id = _ensure_identifier(prompt_id, "prompt_id")
        _assert_no_credentials(body, "prompt.body")
        if len(body) > 20_000:
            raise DesktopStoreError("A saved prompt must be at most 20000 characters.")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO prompt_presets(prompt_id, name, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (prompt_id, _ensure_non_empty(name, "name", 200), body, timestamp, timestamp),
            )
        return PromptPresetRecord(
            prompt_id, name, body, _from_text(timestamp) or _now(), _from_text(timestamp) or _now()
        )

    def list_prompts(self) -> tuple[PromptPresetRecord, ...]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM prompt_presets ORDER BY updated_at DESC, prompt_id"
            ).fetchall()
        return tuple(self._prompt_from_row(row) for row in rows)

    def get_prompt(self, prompt_id: str) -> PromptPresetRecord | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM prompt_presets WHERE prompt_id = ?", (prompt_id,)
            ).fetchone()
        return self._prompt_from_row(row) if row is not None else None

    def update_prompt(self, prompt_id: str, *, name: str | None = None, body: str | None = None) -> PromptPresetRecord:
        current = self.get_prompt(prompt_id)
        if current is None:
            raise DesktopStoreError("That saved prompt does not exist.")
        next_name = current.name if name is None else _ensure_non_empty(name, "name", 200)
        next_body = current.body if body is None else body
        _assert_no_credentials(next_body, "prompt.body")
        if len(next_body) > 20_000:
            raise DesktopStoreError("A saved prompt must be at most 20000 characters.")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "UPDATE prompt_presets SET name = ?, body = ?, updated_at = ? WHERE prompt_id = ?",
                (next_name, next_body, timestamp, prompt_id),
            )
        return PromptPresetRecord(
            prompt_id, next_name, next_body, current.created_at, _from_text(timestamp) or _now()
        )

    def delete_prompt(self, prompt_id: str) -> None:
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute("DELETE FROM prompt_presets WHERE prompt_id = ?", (prompt_id,))
            # A chat that pointed at the prompt falls back to the default rather than
            # keeping a reference to something that no longer exists.
            connection.execute(
                "UPDATE conversations SET prompt_id = NULL, updated_at = ? WHERE prompt_id = ?",
                (timestamp, prompt_id),
            )

    def set_conversation_prompt(self, conversation_id: str, prompt_id: str | None) -> None:
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if prompt_id is not None and self.get_prompt(prompt_id) is None:
            raise DesktopStoreError("That saved prompt does not exist.")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            updated = connection.execute(
                "UPDATE conversations SET prompt_id = ?, updated_at = ? WHERE conversation_id = ?",
                (prompt_id, timestamp, conversation_id),
            ).rowcount
        if not updated:
            raise DesktopStoreError("That conversation does not exist.")

    @staticmethod
    def _prompt_from_row(row: sqlite3.Row) -> PromptPresetRecord:
        return PromptPresetRecord(
            row["prompt_id"],
            row["name"],
            row["body"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    def list_projects(self, include_archived: bool = False) -> tuple[ProjectRecord, ...]:
        query = "SELECT * FROM projects"
        if not include_archived:
            query += " WHERE archived_at IS NULL"
        query += " ORDER BY updated_at DESC, project_id"
        with self._lock:
            rows = self._connection.execute(query).fetchall()
        return tuple(self._project_from_row(row) for row in rows)

    def get_project(self, project_id: str) -> ProjectRecord | None:
        project_id = _ensure_identifier(project_id, "project_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        return self._project_from_row(row) if row is not None else None

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        instruction: str | None = None,
        memory: str | None = None,
        archived: bool | None = None,
    ) -> ProjectRecord:
        existing = self.get_project(project_id)
        if existing is None:
            raise StoreValidationError("project does not exist")
        if instruction is not None:
            _assert_no_credentials(instruction, "project.instruction")
        next_name = _ensure_non_empty(name, "name", 200) if name is not None else existing.name
        next_instruction = instruction if instruction is not None else existing.instruction
        next_memory = memory if memory is not None else existing.memory
        archived_at = existing.archived_at
        if archived is not None:
            archived_at = _now() if archived else None
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "UPDATE projects SET name = ?, instruction = ?, memory = ?, updated_at = ?, archived_at = ? WHERE project_id = ?",
                (next_name, next_instruction, next_memory, timestamp, _to_text(archived_at) if archived_at else None, project_id),
            )
        return ProjectRecord(project_id, next_name, next_instruction, next_memory, existing.created_at, _from_text(timestamp) or _now(), archived_at)

    def delete_project(self, project_id: str) -> None:
        project_id = _ensure_identifier(project_id, "project_id")
        with self.transaction() as connection:
            if connection.execute("SELECT 1 FROM projects WHERE project_id = ?", (project_id,)).fetchone() is None:
                raise StoreValidationError("project does not exist")
            # The conversations survive; they simply stop belonging to a project.
            connection.execute("UPDATE conversations SET project_id = NULL, folder_id = NULL WHERE project_id = ?", (project_id,))
            connection.execute("DELETE FROM project_folders WHERE project_id = ?", (project_id,))
            connection.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))

    def assign_conversation(self, conversation_id: str, project_id: str | None, folder_id: str | None = None) -> None:
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        if project_id is not None:
            project_id = _ensure_identifier(project_id, "project_id")
            if self.get_project(project_id) is None:
                raise StoreValidationError("project does not exist")
        if folder_id is not None:
            folder_id = _ensure_identifier(folder_id, "folder_id")
            folder = self.get_project_folder(folder_id)
            if folder is None or folder.project_id != project_id:
                raise StoreValidationError("folder does not belong to that project")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            connection.execute(
                "UPDATE conversations SET project_id = ?, folder_id = ?, updated_at = ? WHERE conversation_id = ?",
                (project_id, folder_id, timestamp, conversation_id),
            )

    def set_memory_scope(self, conversation_id: str, scope: str) -> None:
        if scope not in {"none", "project"}:
            raise StoreValidationError("memory scope must be none or project")
        conversation_id = _ensure_identifier(conversation_id, "conversation_id")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            if connection.execute(_CONVERSATION_EXISTS_SQL, (conversation_id,)).fetchone() is None:
                raise StoreValidationError("conversation does not exist")
            connection.execute(
                "UPDATE conversations SET memory_scope = ?, updated_at = ? WHERE conversation_id = ?",
                (scope, timestamp, conversation_id),
            )

    def list_project_conversations(self, project_id: str) -> tuple[ConversationRecord, ...]:
        project_id = _ensure_identifier(project_id, "project_id")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM conversations WHERE project_id = ? AND archived_at IS NULL ORDER BY updated_at DESC, conversation_id",
                (project_id,),
            ).fetchall()
        return tuple(self._conversation_from_row(row) for row in rows)

    def create_project_folder(self, folder_id: str, project_id: str, name: str, parent_id: str | None = None) -> ProjectFolderRecord:
        folder_id = _ensure_identifier(folder_id, "folder_id")
        project_id = _ensure_identifier(project_id, "project_id")
        if self.get_project(project_id) is None:
            raise StoreValidationError("project does not exist")
        if parent_id is not None:
            parent_id = _ensure_identifier(parent_id, "parent_id")
            parent = self.get_project_folder(parent_id)
            if parent is None or parent.project_id != project_id:
                raise StoreValidationError("parent folder does not belong to that project")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO project_folders(folder_id, project_id, name, parent_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (folder_id, project_id, _ensure_non_empty(name, "name", 200), parent_id, timestamp),
            )
        return ProjectFolderRecord(folder_id, project_id, name, parent_id, _from_text(timestamp) or _now())

    def get_project_folder(self, folder_id: str) -> ProjectFolderRecord | None:
        folder_id = _ensure_identifier(folder_id, "folder_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM project_folders WHERE folder_id = ?", (folder_id,)).fetchone()
        return self._folder_from_row(row) if row is not None else None

    def list_project_folders(self, project_id: str) -> tuple[ProjectFolderRecord, ...]:
        project_id = _ensure_identifier(project_id, "project_id")
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM project_folders WHERE project_id = ? ORDER BY created_at, folder_id", (project_id,)
            ).fetchall()
        return tuple(self._folder_from_row(row) for row in rows)

    def rename_project_folder(self, folder_id: str, name: str) -> ProjectFolderRecord:
        existing = self.get_project_folder(folder_id)
        if existing is None:
            raise StoreValidationError("folder does not exist")
        with self.transaction() as connection:
            connection.execute("UPDATE project_folders SET name = ? WHERE folder_id = ?", (_ensure_non_empty(name, "name", 200), folder_id))
        return ProjectFolderRecord(existing.folder_id, existing.project_id, name, existing.parent_id, existing.created_at)

    def delete_project_folder(self, folder_id: str) -> None:
        existing = self.get_project_folder(folder_id)
        if existing is None:
            raise StoreValidationError("folder does not exist")
        with self.transaction() as connection:
            # Chats in the folder move up to the project root rather than vanishing.
            connection.execute("UPDATE conversations SET folder_id = NULL WHERE folder_id = ?", (folder_id,))
            connection.execute("UPDATE project_folders SET parent_id = ? WHERE parent_id = ?", (existing.parent_id, folder_id))
            connection.execute("DELETE FROM project_folders WHERE folder_id = ?", (folder_id,))

    @staticmethod
    def _project_from_row(row: sqlite3.Row) -> ProjectRecord:
        return ProjectRecord(
            row["project_id"],
            row["name"],
            row["instruction"],
            row["memory"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
            _from_text(row["archived_at"]),
        )

    @staticmethod
    def _folder_from_row(row: sqlite3.Row) -> ProjectFolderRecord:
        return ProjectFolderRecord(
            row["folder_id"],
            row["project_id"],
            row["name"],
            row["parent_id"],
            _from_text(row["created_at"]) or _now(),
        )

    # -- bots ---------------------------------------------------------------
    def upsert_bot(
        self,
        bot_id: str,
        *,
        name: str,
        username: str,
        token_reference: str,
        transport: str = "telegram-polling",
        agent_name: str = "Aira",
        instruction: str = "",
        skill_ids: Sequence[str] = (),
        owner_ids: Sequence[int] = (),
        enabled: bool = True,
        group_reply_mode: str = "addressed",
        memory_mode: str | None = None,
    ) -> BotRegistrationRecord:
        """Create or update one bot registration, keeping its created_at."""
        bot_id = _ensure_identifier(bot_id, "bot_id")
        _assert_no_credentials(name, "bot.name")
        _assert_no_credentials(instruction, "bot.instruction")
        name = _ensure_non_empty(name, "bot.name", 64)
        if not _BOT_USERNAME_PATTERN.fullmatch(username or ""):
            raise StoreValidationError("bot.username must be a Telegram bot username")
        if transport not in _BOT_TRANSPORTS:
            raise StoreValidationError("bot.transport is not supported")
        if group_reply_mode not in _BOT_GROUP_REPLY_MODES:
            raise StoreValidationError("bot.group_reply_mode is not supported")
        # None means "leave it as it is": a surface that has not learned about the
        # switch yet must not quietly put a bot back on the shared memory.
        if memory_mode is not None and memory_mode not in _BOT_MEMORY_MODES:
            raise StoreValidationError("bot.memory_mode is not supported")
        if not isinstance(token_reference, str) or not token_reference.startswith(("keyring://", "secret://", "env://")):
            raise CredentialBoundaryError("bot.token_reference must be an external credential reference")
        if _BOT_TOKEN_PATTERN.search(token_reference):
            raise CredentialBoundaryError("a raw bot token is not permitted in bot.token_reference")
        agent_name = _ensure_non_empty(agent_name, "bot.agent_name", 32)
        if len(instruction) > 4000:
            raise StoreValidationError("bot.instruction must be at most 4000 characters")
        skills = tuple(_ensure_identifier(str(item), "skill_id") for item in skill_ids)
        owners = tuple(int(item) for item in owner_ids)
        if any(owner <= 0 for owner in owners):
            raise StoreValidationError("bot.owner_ids must be positive Telegram user ids")
        timestamp = _to_text(_now())
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT created_at, memory_mode FROM bots WHERE bot_id = ?", (bot_id,)
            ).fetchone()
            created_at = existing["created_at"] if existing is not None else timestamp
            if memory_mode is None:
                memory_mode = existing["memory_mode"] if existing is not None else "shared"
            connection.execute(
                "INSERT INTO bots(bot_id, name, username, transport, token_reference, agent_name, instruction, "
                "skill_ids_json, owner_ids_json, enabled, group_reply_mode, memory_mode, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(bot_id) DO UPDATE SET name = excluded.name, username = excluded.username, "
                "transport = excluded.transport, token_reference = excluded.token_reference, "
                "agent_name = excluded.agent_name, instruction = excluded.instruction, "
                "skill_ids_json = excluded.skill_ids_json, owner_ids_json = excluded.owner_ids_json, "
                "enabled = excluded.enabled, group_reply_mode = excluded.group_reply_mode, "
                "memory_mode = excluded.memory_mode, "
                "updated_at = excluded.updated_at",
                (
                    bot_id,
                    name,
                    username,
                    transport,
                    token_reference,
                    agent_name,
                    instruction,
                    _json(list(skills)),
                    _json(list(owners)),
                    1 if enabled else 0,
                    group_reply_mode,
                    memory_mode,
                    created_at,
                    timestamp,
                ),
            )
            row = connection.execute("SELECT * FROM bots WHERE bot_id = ?", (bot_id,)).fetchone()
        return self._bot_from_row(row)

    def get_bot(self, bot_id: str) -> BotRegistrationRecord | None:
        bot_id = _ensure_identifier(bot_id, "bot_id")
        with self._lock:
            row = self._connection.execute("SELECT * FROM bots WHERE bot_id = ?", (bot_id,)).fetchone()
        return self._bot_from_row(row) if row else None

    def list_bots(self) -> tuple[BotRegistrationRecord, ...]:
        with self._lock:
            rows = self._connection.execute("SELECT * FROM bots ORDER BY created_at, bot_id").fetchall()
        return tuple(self._bot_from_row(row) for row in rows)

    def delete_bot(self, bot_id: str) -> bool:
        """Remove one bot and its console log; returns whether a row was deleted."""
        bot_id = _ensure_identifier(bot_id, "bot_id")
        with self.transaction() as connection:
            connection.execute("DELETE FROM bot_logs WHERE bot_id = ?", (bot_id,))
            cursor = connection.execute("DELETE FROM bots WHERE bot_id = ?", (bot_id,))
        return cursor.rowcount > 0

    def mark_bot_conversations_dead(self, bot_id: str) -> int:
        """Mark the conversations a deleted bot left behind, and return how many.

        The conversations stay: they are what was said. What they lose is the
        bot that could answer in them, so the row remembers which bot is gone.
        """
        bot_id = _ensure_identifier(bot_id, "bot_id")
        prefix = f"bot-{bot_id}-"
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE conversations SET dead_bot_id = ?, updated_at = ? "
                "WHERE conversation_id LIKE ? AND dead_bot_id IS NULL",
                (bot_id, _to_text(_now()), f"{prefix}%"),
            )
        return cursor.rowcount

    def append_bot_log(
        self,
        log_id: str,
        bot_id: str,
        direction: str,
        method: str,
        payload: dict[str, Any],
        at: datetime | None = None,
    ) -> BotLogRecord:
        """Record one inbound update or outbound message for a bot."""
        bot_id = _ensure_identifier(bot_id, "bot_id")
        log_id = _ensure_identifier(log_id or new_identifier("log"), "log_id")
        if direction not in {"in", "out"}:
            raise StoreValidationError("bot log direction must be in or out")
        method = _ensure_non_empty(method, "bot log method", 64)
        moment = _to_text(at or _now())
        with self.transaction() as connection:
            if connection.execute("SELECT 1 FROM bots WHERE bot_id = ?", (bot_id,)).fetchone() is None:
                raise StoreValidationError("bot does not exist")
            connection.execute(
                "INSERT INTO bot_logs(log_id, bot_id, direction, method, payload_json, at) VALUES (?, ?, ?, ?, ?, ?)",
                (log_id, bot_id, direction, method, _json(dict(payload or {})), moment),
            )
        return BotLogRecord(log_id, bot_id, direction, method, dict(payload or {}), _from_text(moment) or _now())

    def list_bot_logs(self, bot_id: str, *, limit: int = 100) -> tuple[BotLogRecord, ...]:
        bot_id = _ensure_identifier(bot_id, "bot_id")
        capped = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM bot_logs WHERE bot_id = ? ORDER BY at DESC, log_id DESC LIMIT ?", (bot_id, capped)
            ).fetchall()
        return tuple(self._bot_log_from_row(row) for row in reversed(rows))

    def count_bot_messages(self, bot_id: str, *, since: datetime | None = None) -> dict[str, int]:
        """Inbound message counts for one bot, used by the bot list."""
        bot_id = _ensure_identifier(bot_id, "bot_id")
        with self._lock:
            total = self._connection.execute(
                "SELECT COUNT(*) AS count FROM bot_logs WHERE bot_id = ? AND direction = 'in'", (bot_id,)
            ).fetchone()
            recent = self._connection.execute(
                "SELECT COUNT(*) AS count FROM bot_logs WHERE bot_id = ? AND direction = 'in' AND at >= ?",
                (bot_id, _to_text(since or (_now() - timedelta(hours=24)))),
            ).fetchone()
        return {"last24h": int(recent["count"] if recent else 0), "total": int(total["count"] if total else 0)}

    @staticmethod
    def _bot_from_row(row: sqlite3.Row) -> BotRegistrationRecord:
        return BotRegistrationRecord(
            row["bot_id"],
            row["name"],
            row["username"],
            row["transport"],
            row["token_reference"],
            row["agent_name"],
            row["instruction"],
            tuple(_decode(row["skill_ids_json"])),
            tuple(int(item) for item in _decode(row["owner_ids_json"])),
            bool(row["enabled"]),
            str(row["group_reply_mode"]),
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
            str(row["memory_mode"]),
        )

    @staticmethod
    def _bot_log_from_row(row: sqlite3.Row) -> BotLogRecord:
        return BotLogRecord(
            row["log_id"],
            row["bot_id"],
            row["direction"],
            row["method"],
            _decode(row["payload_json"]),
            _from_text(row["at"]) or _now(),
        )

    @staticmethod
    def _conversation_from_row(row: sqlite3.Row) -> ConversationRecord:
        return ConversationRecord(
            row["conversation_id"],
            row["title"],
            row["workspace_id"],
            row["pinned_model_id"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
            _from_text(row["archived_at"]),
            row["active_parent_message_id"],
            row["project_id"] if "project_id" in row.keys() else None,
            row["folder_id"] if "folder_id" in row.keys() else None,
            row["memory_scope"] if "memory_scope" in row.keys() else "none",
            row["prompt_id"] if "prompt_id" in row.keys() else None,
            row["dead_bot_id"] if "dead_bot_id" in row.keys() else None,
        )

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> RunRecord:
        return RunRecord(row["run_id"], row["conversation_id"], row["status"], row["idempotency_key"], _from_text(row["started_at"]) or _now(), _from_text(row["updated_at"]) or _now(), _from_text(row["interrupted_at"]))

    @staticmethod
    def _memory_node_from_row(row: sqlite3.Row) -> MemoryNodeRecord:
        return MemoryNodeRecord(row["node_id"], row["parent_id"], row["path"], row["name"], row["scope"], row["kind"], row["content"], _decode(row["metadata_json"]), row["consent_state"], int(row["revision"]), _from_text(row["created_at"]) or _now(), _from_text(row["updated_at"]) or _now(), _from_text(row["deleted_at"]))

    @staticmethod
    def _memory_embedding_from_row(row: sqlite3.Row) -> MemoryEmbeddingRecord:
        stored = array("f")
        stored.frombytes(row["vector"])
        return MemoryEmbeddingRecord(
            row["node_id"],
            row["model_id"],
            int(row["revision"]),
            int(row["dimensions"]),
            tuple(float(value) for value in stored),
            row["content_sha256"],
            _from_text(row["created_at"]) or _now(),
            _from_text(row["updated_at"]) or _now(),
        )

    @staticmethod
    def _retry_from_row(row: sqlite3.Row) -> RetryQueueRecord:
        return RetryQueueRecord(row["operation_id"], row["operation_type"], _decode(row["payload_json"]), row["idempotency_key"], int(row["attempt_count"]), _from_text(row["next_attempt_at"]) or _now(), _from_text(row["expires_at"]), row["state"], row["lease_owner"], _from_text(row["lease_expires_at"]), _from_text(row["created_at"]) or _now(), _from_text(row["updated_at"]) or _now())


def new_identifier(prefix: str) -> str:
    """Create a normalized opaque public identifier for callers that need one."""
    if not _SETTING_KEY_PATTERN.fullmatch(prefix):
        raise StoreValidationError("identifier prefix must be normalized")
    return f"{prefix}-{uuid4().hex}"
