"""Typed workspace service contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ChangeState(StrEnum):
    STAGED = "staged"
    APPLIED = "applied"
    REVERTED = "reverted"


@dataclass(frozen=True, slots=True)
class WorkspaceSelection:
    workspace_id: str
    root_path: str
    display_name: str


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    relative_path: str
    content: bytes
    media_type: str
    digest: str


@dataclass(frozen=True, slots=True)
class StagedChange:
    change_id: str
    workspace_id: str
    relative_path: str
    before_digest: str | None
    after_digest: str
    diff: str
    state: ChangeState


@dataclass(frozen=True, slots=True)
class GitFileState:
    path: str
    index_status: str
    worktree_status: str


@dataclass(frozen=True, slots=True)
class GitStatus:
    available: bool
    branch: str | None
    files: tuple[GitFileState, ...]
