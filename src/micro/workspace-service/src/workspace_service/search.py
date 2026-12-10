"""Bounded text search over a workspace.

The bridge's `search_docs` tool used to walk an entire directory tree with no
entry, depth, or time bound, so one call inside a repo with vendored trees could
pin the tool thread for minutes (report finding W13). This module makes the
budget explicit and the outcome reportable.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_IGNORED_DIRECTORIES = (
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "build",
    "dist",
    "target",
    ".tox",
    ".idea",
    ".cache",
)


@dataclass(frozen=True, slots=True)
class SearchPolicy:
    """Hard limits for one search call."""

    max_results: int = 20
    max_entries: int = 2_000
    max_depth: int = 12
    max_file_bytes: int = 200_000
    budget_seconds: float = 5.0
    snippet_radius: int = 160
    ignored_directories: tuple[str, ...] = DEFAULT_IGNORED_DIRECTORIES

    def __post_init__(self) -> None:
        for name in ("max_results", "max_entries", "max_depth", "max_file_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive whole number")
        if self.budget_seconds <= 0:
            raise ValueError("budget_seconds must be positive")
        if self.snippet_radius < 1:
            raise ValueError("snippet_radius must be positive")


@dataclass(frozen=True, slots=True)
class SearchMatch:
    relative_path: str
    line_number: int
    snippet: str


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    """Matches plus why the walk stopped, so callers can report it honestly."""

    matches: tuple[SearchMatch, ...] = ()
    scanned_entries: int = 0
    skipped_files: int = 0
    stopped_early: bool = False
    stop_reason: str = ""
    elapsed_seconds: float = 0.0
    notes: tuple[str, ...] = field(default_factory=tuple)

    def summary(self) -> str:
        if not self.stopped_early:
            return f"scanned {self.scanned_entries} entries"
        return f"scanned {self.scanned_entries} entries, stopped early ({self.stop_reason})"


def _snippet(line: str, needle: str, radius: int) -> str:
    position = line.lower().find(needle.lower())
    if position < 0:
        return line.strip()[: radius * 2]
    start = max(0, position - radius)
    end = min(len(line), position + len(needle) + radius)
    prefix = "\u2026" if start > 0 else ""
    suffix = "\u2026" if end < len(line) else ""
    return f"{prefix}{line[start:end].strip()}{suffix}"


def search_text_files(root: str | Path, query: str, *, policy: SearchPolicy | None = None) -> SearchOutcome:
    """Find `query` in text files under `root`, within an explicit budget."""
    needle = (query or "").strip()
    if not needle:
        raise ValueError("query must be non-empty")
    policy = policy or SearchPolicy()
    root_path = Path(root)
    if not root_path.is_dir():
        return SearchOutcome(stop_reason="root-missing")
    started = time.monotonic()
    ignored = set(policy.ignored_directories)
    matches: list[SearchMatch] = []
    scanned = 0
    skipped = 0
    stop_reason = ""
    deadline = started + policy.budget_seconds
    for current, directories, files in os.walk(root_path, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(name for name in directories if name not in ignored and not name.startswith("."))
        try:
            depth = len(current_path.relative_to(root_path).parts)
        except ValueError:
            depth = 0
        if depth >= policy.max_depth:
            directories[:] = []
        for name in sorted(files):
            if name.startswith("."):
                continue
            scanned += 1
            if scanned > policy.max_entries:
                stop_reason = "entry-budget"
                break
            if time.monotonic() > deadline:
                stop_reason = "time-budget"
                break
            path = current_path / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
            except OSError:
                skipped += 1
                continue
            if size > policy.max_file_bytes:
                skipped += 1
                continue
            try:
                with path.open("r", encoding="utf-8", errors="ignore") as handle:
                    for line_number, line in enumerate(handle, start=1):
                        if needle.lower() not in line.lower():
                            continue
                        try:
                            relative = str(path.relative_to(root_path))
                        except ValueError:
                            relative = str(path)
                        matches.append(
                            SearchMatch(relative, line_number, _snippet(line, needle, policy.snippet_radius))
                        )
                        break
            except OSError:
                skipped += 1
                continue
            if len(matches) >= policy.max_results:
                stop_reason = "result-limit"
                break
        if stop_reason:
            break
    outcome = SearchOutcome(
        matches=tuple(matches[: policy.max_results]),
        scanned_entries=scanned,
        skipped_files=skipped,
        stopped_early=bool(stop_reason),
        stop_reason=stop_reason,
        elapsed_seconds=round(time.monotonic() - started, 3),
    )
    return outcome
