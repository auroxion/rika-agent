"""Contained workspace editing and Git inspection for Aira Desktop."""

from .models import ChangeState, FileSnapshot, GitFileState, GitStatus, StagedChange, WorkspaceSelection
from .service import WorkspaceService

__all__ = [
    "ChangeState",
    "FileSnapshot",
    "GitFileState",
    "GitStatus",
    "StagedChange",
    "WorkspaceSelection",
    "WorkspaceService",
]
