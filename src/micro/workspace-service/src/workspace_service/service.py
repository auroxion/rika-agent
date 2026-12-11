"""Contained workspace access with durable staged writes and Git inspection."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import stat
import subprocess
import tempfile
from difflib import unified_diff
from pathlib import Path
from typing import Literal
from uuid import uuid4

from desktop_store import DesktopStore
from resilience_kit import AiraError, ErrorCode

from .models import ChangeState, FileSnapshot, GitFileState, GitStatus, StagedChange, WorkspaceSelection


#: Types this service reports by suffix. A snapshot's media type decides whether an
#: attachment is inlined as text, sent to a model as a picture or a recording, or
#: converted from a PDF, so a suffix missing here does not read as "unknown": it
#: reads as a file nothing can open. The rest is left to the system's own table.
_MEDIA_TYPES = {
    ".py": "text/x-python",
    ".md": "text/markdown",
    ".json": "application/json",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
}


class WorkspaceService:
    def __init__(self, store: DesktopStore) -> None:
        self._store = store

    def select(self, workspace_id: str, root_path: str | Path, display_name: str) -> WorkspaceSelection:
        root = Path(root_path).expanduser().resolve()
        if not root.is_dir():
            raise AiraError(ErrorCode.VALIDATION, "The selected workspace directory does not exist.", "workspace", False)
        record = self._store.upsert_workspace(workspace_id, root, display_name)
        self._store.set_setting("workspace.selected", {"workspace_id": record.workspace_id, "root_path": record.root_path})
        return WorkspaceSelection(record.workspace_id, record.root_path, record.display_name)

    def selected(self) -> WorkspaceSelection | None:
        setting = self._store.get_setting("workspace.selected")
        if setting is None or not isinstance(setting.value, dict):
            return None
        workspace_id = setting.value.get("workspace_id")
        root_path = setting.value.get("root_path")
        if not isinstance(workspace_id, str) or not isinstance(root_path, str):
            return None
        return WorkspaceSelection(workspace_id, root_path, Path(root_path).name)

    def read_file(self, workspace: WorkspaceSelection, relative_path: str) -> FileSnapshot:
        target = self._target(workspace, relative_path)
        if not target.is_file():
            raise AiraError(ErrorCode.VALIDATION, "The requested workspace file does not exist.", "workspace", False)
        with target.open("rb") as source:
            metadata = os.fstat(source.fileno())
            if metadata.st_size > 10_000_000:
                raise AiraError(ErrorCode.VALIDATION, "Workspace file exceeds the 10 MB read limit.", "workspace", False)
            content = source.read(10_000_001)
        if len(content) > 10_000_000:
            raise AiraError(ErrorCode.VALIDATION, "Workspace file exceeds the 10 MB read limit.", "workspace", False)
        return FileSnapshot(relative_path, content, self._media_type(target), self._digest(content))

    def stage_write(self, workspace: WorkspaceSelection, relative_path: str, content: bytes) -> StagedChange:
        if not isinstance(content, bytes) or len(content) > 10_000_000:
            raise AiraError(ErrorCode.VALIDATION, "Workspace write content must be bytes up to 10 MB.", "workspace", False)
        target = self._target(workspace, relative_path)
        before = target.read_bytes() if target.exists() else None
        before_digest = self._digest(before) if before is not None else None
        after_digest = self._digest(content)
        diff = self._diff(relative_path, before, content)
        record = self._store.create_workspace_change(
            f"change-{uuid4().hex}",
            workspace.workspace_id,
            relative_path,
            before,
            content,
            before_digest,
            after_digest,
            diff,
        )
        return StagedChange(record.change_id, record.workspace_id, record.relative_path, record.before_digest, record.after_digest, record.diff, ChangeState(record.state))

    def apply(self, workspace: WorkspaceSelection, change_id: str) -> StagedChange:
        change = self._require_change(workspace, change_id, "staged")
        target = self._target(workspace, change.relative_path)
        current = target.read_bytes() if target.exists() else None
        current_digest = self._digest(current) if current is not None else None
        if current_digest != change.before_digest:
            raise AiraError(ErrorCode.POLICY_DENIED, "Workspace file changed since this edit was staged; review it before applying.", "workspace", False)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_write(target, change.after_content)
        applied = self._store.update_workspace_change_state(change.change_id, "applied")
        return StagedChange(applied.change_id, applied.workspace_id, applied.relative_path, applied.before_digest, applied.after_digest, applied.diff, ChangeState(applied.state))

    def revert(self, workspace: WorkspaceSelection, change_id: str) -> StagedChange:
        change = self._require_change(workspace, change_id, "applied")
        target = self._target(workspace, change.relative_path)
        current = target.read_bytes() if target.exists() else None
        if current is None or self._digest(current) != change.after_digest:
            raise AiraError(ErrorCode.POLICY_DENIED, "Workspace file changed after apply; review it before reverting.", "workspace", False)
        if change.before_content is None:
            target.unlink()
        else:
            self._atomic_write(target, change.before_content)
        reverted = self._store.update_workspace_change_state(change.change_id, "reverted")
        return StagedChange(reverted.change_id, reverted.workspace_id, reverted.relative_path, reverted.before_digest, reverted.after_digest, reverted.diff, ChangeState(reverted.state))

    def attach_file(self, workspace: WorkspaceSelection, conversation_id: str, attachment_id: str, relative_path: str) -> FileSnapshot:
        snapshot = self.read_file(workspace, relative_path)
        self._store.record_attachment(attachment_id, conversation_id, relative_path, snapshot.media_type, snapshot.digest, len(snapshot.content))
        return snapshot

    def git_status(self, workspace: WorkspaceSelection) -> GitStatus:
        root = Path(workspace.root_path).resolve()
        try:
            completed = subprocess.run(
                ["git", "status", "--porcelain=v1", "--branch"],
                cwd=root,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return GitStatus(False, None, ())
        if completed.returncode != 0:
            return GitStatus(False, None, ())
        lines = completed.stdout.splitlines()
        branch = lines[0][3:] if lines and lines[0].startswith("## ") else None
        files = tuple(GitFileState(line[3:], line[0], line[1]) for line in lines[1:] if len(line) >= 4)
        return GitStatus(True, branch, files)

    def _require_change(self, workspace: WorkspaceSelection, change_id: str, expected: Literal["staged", "applied"]):
        change = self._store.get_workspace_change(change_id)
        if change is None or change.workspace_id != workspace.workspace_id:
            raise AiraError(ErrorCode.VALIDATION, "The workspace change does not exist.", "workspace", False)
        if change.state != expected:
            raise AiraError(ErrorCode.POLICY_DENIED, "Workspace change is not in the required lifecycle state.", "workspace", False)
        return change

    @staticmethod
    def _digest(content: bytes | None) -> str:
        return hashlib.sha256(content or b"").hexdigest()

    @staticmethod
    def _media_type(path: Path) -> str:
        suffix = path.suffix.lower()
        return _MEDIA_TYPES.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    @staticmethod
    def _diff(relative_path: str, before: bytes | None, after: bytes) -> str:
        try:
            old = (before or b"").decode("utf-8").splitlines(keepends=True)
            new = after.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            return "Binary content changed."
        return "".join(unified_diff(old, new, fromfile=f"a/{relative_path}", tofile=f"b/{relative_path}"))

    @staticmethod
    def _atomic_write(target: Path, content: bytes) -> None:
        # Preserve executable and custom permission bits across atomic replace.
        # New files are owner-only by default; callers can relax them explicitly.
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o600
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(content)
                temporary.flush()
                os.fchmod(temporary.fileno(), mode)
                os.fsync(temporary.fileno())
            os.replace(temporary_path, target)
            temporary_path = None
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _target(workspace: WorkspaceSelection, relative_path: str) -> Path:
        root = Path(workspace.root_path).resolve()
        candidate = root / relative_path
        if not relative_path or Path(relative_path).is_absolute():
            raise AiraError(ErrorCode.VALIDATION, "Workspace path must be relative.", "workspace", False)
        try:
            resolved = candidate.resolve(strict=False)
            resolved.relative_to(root)
        except ValueError as exc:
            raise AiraError(ErrorCode.POLICY_DENIED, "Workspace path escapes the selected root.", "workspace", False) from exc
        return resolved
