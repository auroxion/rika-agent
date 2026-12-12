"""Filesystem-like global memory built on the Aira Desktop Store public API."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from desktop_store import DesktopStore, MemoryNodeRecord, StoreValidationError, new_identifier

from .models import MemoryCapture, MemoryRecall, MemoryTreeEntry


class GlobalMemoryError(RuntimeError):
    """Base class for expected global-memory domain failures."""


class MemoryScopeError(GlobalMemoryError, ValueError):
    """Raised when a memory path crosses a prohibited scope boundary."""


class MemoryConsentError(GlobalMemoryError):
    """Raised when a proposed or deleted node is used without its required action."""


_ROOTS = {"profile", "workspaces", "chats", "skills", "connections", "tasks", "bots", "archive"}
#: What the user's own Aira sees. A bot with independent memory lives under
#: ``/bots/<bot_id>`` and is left out of this view, so the wall holds in both
#: directions: the bot's notes never surface here, and ``recall`` without a bot
#: scope never reaches into them.
_MAIN_ROOTS = _ROOTS - {"archive", "bots"}
#: Scope and path prefixes for a bot that keeps its own memory.
_BOT_SCOPE_PREFIX = "bot:"
_BOT_ROOT = "/bots"
_KINDS = {"directory", "note", "fact", "summary", "artifact", "skill", "connection", "task"}


class GlobalMemory:
    """Consent-aware durable memory organized as a virtual local filesystem."""

    def __init__(self, store: DesktopStore) -> None:
        self._store = store

    @staticmethod
    def scope_root(scope: str) -> str:
        """Return the virtual root allowed for a scope, rejecting ambiguous scopes."""
        if scope == "profile":
            return "/profile"
        for prefix, root in (
            ("workspace:", "/workspaces/"),
            ("chat:", "/chats/"),
            ("skill:", "/skills/"),
            ("connection:", "/connections/"),
            ("task:", "/tasks/"),
            (_BOT_SCOPE_PREFIX, _BOT_ROOT + "/"),
        ):
            if scope.startswith(prefix):
                identifier = scope.removeprefix(prefix)
                if not identifier:
                    break
                if any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-" for character in identifier):
                    break
                return root + identifier
        raise MemoryScopeError(
            "memory scope must be profile or a normalized workspace/chat/skill/connection/task/bot scope"
        )

    @staticmethod
    def bot_scope(bot_id: str) -> str:
        """The memory scope of one bot that keeps a memory of its own."""
        return _BOT_SCOPE_PREFIX + GlobalMemory._identifier(bot_id)

    @staticmethod
    def bot_root(bot_id: str) -> str:
        """The virtual directory one bot's independent memory lives under."""
        return _BOT_ROOT + "/" + GlobalMemory._identifier(bot_id)

    @staticmethod
    def _identifier(value: str) -> str:
        identifier = str(value or "").strip()
        if not identifier or any(
            character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-"
            for character in identifier
        ):
            raise MemoryScopeError("a bot memory scope needs a normalized bot identifier")
        return identifier

    def capture(
        self,
        path: str,
        scope: str,
        kind: str,
        content: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        consent_state: str = "proposed",
        author: str = "user",
    ) -> MemoryCapture:
        """Create or revise one scoped memory node with an immutable new revision."""
        if kind not in _KINDS:
            raise GlobalMemoryError("memory kind is not supported")
        root = self.scope_root(scope)
        normalized_path = self._validate_scoped_path(path, root)
        if kind != "directory" and not content.strip():
            raise GlobalMemoryError("non-directory memory content cannot be empty")
        parent = self._ensure_parent_directories(normalized_path, scope, author)
        existing = self._store.get_memory_node_by_path(normalized_path, include_deleted=True)
        if existing and existing.deleted_at is not None:
            raise MemoryConsentError("restore the archived memory node before capturing at this path")
        if existing:
            revised = self._store.revise_memory_node(
                existing.node_id,
                content=content,
                metadata=dict(metadata or {}),
                consent_state=consent_state,
                author=author,
            )
            return self._capture_from_node(revised)
        node = self._store.create_memory_node(
            new_identifier("memory-node"),
            normalized_path,
            scope,
            kind,
            content,
            dict(metadata or {}),
            consent_state,
            parent_id=parent.node_id if parent else None,
            author=author,
        )
        return self._capture_from_node(node)

    def approve(self, node_id: str, *, author: str = "user") -> MemoryCapture:
        node = self._require_active_node(node_id)
        if node.consent_state == "approved":
            return self._capture_from_node(node)
        updated = self._store.revise_memory_node(
            node_id,
            content=node.content,
            metadata=node.metadata,
            consent_state="approved",
            author=author,
        )
        return self._capture_from_node(updated)

    def recall(
        self,
        query: str,
        *,
        scopes: Iterable[str] | None = None,
        include_proposed: bool = False,
        limit: int = 12,
        include_bot_memory: bool = False,
    ) -> tuple[MemoryRecall, ...]:
        """Return only allowed active memory, with scope and consent provenance.

        Without ``scopes`` this is the user's own Aira asking, so a bot's
        independent memory is left out unless ``include_bot_memory`` says
        otherwise. A bot asking passes its own scope and gets only that.
        """
        allowed_scopes = tuple(scopes) if scopes is not None else None
        if allowed_scopes is not None:
            for scope in allowed_scopes:
                self.scope_root(scope)
        candidates = self._store.search_memory(query, limit=100)
        result: list[MemoryRecall] = []
        for node in candidates:
            if allowed_scopes is not None and node.scope not in allowed_scopes:
                continue
            if allowed_scopes is None and not include_bot_memory and node.scope.startswith(_BOT_SCOPE_PREFIX):
                continue
            if node.consent_state == "proposed" and not include_proposed:
                continue
            result.append(
                MemoryRecall(
                    node_id=node.node_id,
                    path=node.path,
                    scope=node.scope,
                    kind=node.kind,
                    content=node.content,
                    metadata=node.metadata,
                    consent_state=node.consent_state,
                    revision=node.revision,
                    provenance=f"{node.path} revision {node.revision} ({node.consent_state})",
                    updated_at=node.updated_at,
                )
            )
            if len(result) >= limit:
                break
        return tuple(result)

    def history(self, node_id: str) -> tuple[dict[str, Any], ...]:
        node = self._require_any_node(node_id)
        return tuple(
            {
                "revision_id": revision.revision_id,
                "node_id": revision.node_id,
                "revision": revision.revision,
                "content": revision.content,
                "metadata": revision.metadata,
                "author": revision.author,
                "created_at": revision.created_at,
                "path": node.path,
            }
            for revision in self._store.list_memory_revisions(node_id)
        )

    def archive(self, node_id: str, *, within: str | None = None) -> MemoryCapture:
        """Archive one node, optionally only when it lives under a given root.

        ``within`` is the wall a caller holds itself to: a bot with its own memory
        may archive its own notes and nothing else, whatever id it was handed.
        """
        if within is not None:
            node = self._require_any_node(node_id)
            root = within.rstrip("/") or "/"
            if node.path != root and not node.path.startswith(root + "/"):
                raise MemoryScopeError("memory node is outside the scope this caller may change")
        node = self._store.soft_delete_memory_node(node_id)
        return self._capture_from_node(node)

    def drop_bot_memory(self, bot_id: str) -> int:
        """Remove a bot's own memory tree completely.

        A deleted bot leaves notes that nothing can reach: the tree is out of the
        user's view by design and no screen shows a bot that no longer exists, so
        archiving them would only keep them on disk with no way to see or remove
        them. Returns how many nodes were removed.
        """
        return self._store.purge_memory_subtree(self.bot_root(bot_id))

    def restore(self, node_id: str) -> MemoryCapture:
        try:
            node = self._store.restore_memory_node(node_id)
        except StoreValidationError as exc:
            raise MemoryConsentError("restore parent directories before restoring this memory node") from exc
        return self._capture_from_node(node)

    def bot_tree(self, bot_id: str, *, include_archived: bool = False) -> tuple[MemoryTreeEntry, ...]:
        """One bot's own memory, and nothing else."""
        root = self._store.get_memory_node_by_path(self.bot_root(bot_id), include_deleted=include_archived)
        return (self._tree_from_node(root, include_archived),) if root else ()

    def tree(self, *, include_archived: bool = False) -> tuple[MemoryTreeEntry, ...]:
        roots: list[MemoryTreeEntry] = []
        for root_name in sorted(_MAIN_ROOTS):
            root = self._store.get_memory_node_by_path(f"/{root_name}", include_deleted=include_archived)
            if root:
                roots.append(self._tree_from_node(root, include_archived))
        if include_archived:
            archived = self._archived_entries()
            roots.append(
                MemoryTreeEntry(
                    node_id="virtual-archive",
                    path="/archive",
                    name="archive",
                    scope="archive",
                    kind="directory",
                    revision=1,
                    deleted=False,
                    children=tuple(archived),
                )
            )
        return tuple(roots)

    def export_safe(self, *, include_archived: bool = False) -> dict[str, Any]:
        """Export inspectable memory state without credentials or hidden provenance."""
        def flatten(entries: Iterable[MemoryTreeEntry]) -> list[dict[str, Any]]:
            output: list[dict[str, Any]] = []
            for entry in entries:
                if entry.node_id != "virtual-archive":
                    node = self._store.get_memory_node(entry.node_id, include_deleted=True)
                    if node:
                        output.append(
                            {
                                "node_id": node.node_id,
                                "path": node.path,
                                "scope": node.scope,
                                "kind": node.kind,
                                "content": node.content,
                                "metadata": node.metadata,
                                "consent_state": node.consent_state,
                                "revision": node.revision,
                                "deleted_at": node.deleted_at.isoformat() if node.deleted_at else None,
                            }
                        )
                output.extend(flatten(entry.children))
            return output

        return {"roots": flatten(self.tree(include_archived=include_archived))}

    def _ensure_parent_directories(self, path: str, scope: str, author: str) -> MemoryNodeRecord | None:
        parts = path.strip("/").split("/")
        parent: MemoryNodeRecord | None = None
        for index in range(1, len(parts)):
            current_path = "/" + "/".join(parts[:index])
            current = self._store.get_memory_node_by_path(current_path, include_deleted=True)
            if current is not None and current.deleted_at is not None:
                raise MemoryConsentError("cannot capture under an archived memory directory")
            if current is None:
                current = self._store.create_memory_node(
                    new_identifier("memory-directory"),
                    current_path,
                    scope,
                    "directory",
                    "",
                    {"system_created": True},
                    "automatic",
                    parent_id=parent.node_id if parent else None,
                    author=author,
                )
            if current.kind != "directory":
                raise GlobalMemoryError("memory path has a non-directory parent")
            parent = current
        return parent

    @staticmethod
    def _capture_from_node(node: MemoryNodeRecord) -> MemoryCapture:
        return MemoryCapture(node.node_id, node.path, node.scope, node.kind, node.content, node.metadata, node.consent_state, node.revision, node.created_at)

    def _require_active_node(self, node_id: str) -> MemoryNodeRecord:
        node = self._store.get_memory_node(node_id)
        if node is None:
            raise MemoryConsentError("active memory node does not exist")
        return node

    def _require_any_node(self, node_id: str) -> MemoryNodeRecord:
        node = self._store.get_memory_node(node_id, include_deleted=True)
        if node is None:
            raise GlobalMemoryError("memory node does not exist")
        return node

    @staticmethod
    def _validate_scoped_path(path: str, root: str) -> str:
        if path == root or not path.startswith(root + "/"):
            raise MemoryScopeError("memory path must be inside its declared scope root")
        return path

    def _tree_from_node(self, node: MemoryNodeRecord, include_archived: bool) -> MemoryTreeEntry:
        children = self._store.list_memory_children(node.node_id, include_deleted=include_archived)
        return MemoryTreeEntry(
            node_id=node.node_id,
            path=node.path,
            name=node.name,
            scope=node.scope,
            kind=node.kind,
            revision=node.revision,
            deleted=node.deleted_at is not None,
            children=tuple(self._tree_from_node(child, include_archived) for child in children),
            consent_state=node.consent_state,
        )

    def _archived_entries(self) -> list[MemoryTreeEntry]:
        output: list[MemoryTreeEntry] = []

        def visit(node: MemoryNodeRecord) -> None:
            for child in self._store.list_memory_children(node.node_id, include_deleted=True):
                if child.deleted_at is not None:
                    output.append(self._tree_from_node(child, include_archived=True))
                visit(child)

        for root_name in sorted(_MAIN_ROOTS):
            root = self._store.get_memory_node_by_path(f"/{root_name}", include_deleted=True)
            if root:
                visit(root)
        return output
