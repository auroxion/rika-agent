"""Structured per-machine diagnostics and artifact storage."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, cast

_DEFAULT_REDACTIONS = (
    re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key|auth[_-]?token)\s*[=:]\s*)([^\s\"']+)"),
    re.compile(r"(?i)(authorization:\s*bearer\s+)([^\s]+)"),
    re.compile(r"(?i)(authorization:\s*basic\s+)([^\s]+)"),
    re.compile(r"(?i)(ssh://[^/\s@:]+:)([^@\s]+)(@)"),
)


def redact_text(value: str) -> str:
    """Redact common inline credential shapes before persisting diagnostics."""
    result = value
    for pattern in _DEFAULT_REDACTIONS:
        result = pattern.sub(_redact_match, result)
    return result


def _redact_match(match: re.Match[str]) -> str:
    """Keep the identifying prefix groups, replace the secret group."""
    groups = match.groups()
    if groups and groups[0] and groups[0].startswith("ssh://"):
        # user:password@host -> user:[REDACTED]@host
        return f"{groups[0]}[REDACTED]{groups[2] or ''}"
    return f"{groups[0] or ''}[REDACTED]"


class ArtifactStore:
    """Persist small structured VM diagnostics below an owned working directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def write_json(self, name: str, data: Any) -> Path:
        """Write redacted JSON data using an atomic replacement."""
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(self._sanitize(data), indent=2, sort_keys=True, default=str)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(serialized + "\n", encoding="utf-8")
        temporary.replace(target)
        return target

    def append_event(self, event: str, **fields: Any) -> Path:
        """Append a line-delimited, redacted event record."""
        target = self.root / "events.jsonl"
        payload = {"timestamp": time.time(), "event": event, **fields}
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self._sanitize(payload), sort_keys=True, default=str) + "\n")
        return target

    def write_bytes(self, name: str, data: bytes) -> Path:
        """Atomically write a binary artifact such as a screenshot."""
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_bytes(data)
        temporary.replace(target)
        return target

    @classmethod
    def _sanitize(cls, value: Any) -> Any:
        if is_dataclass(value) and not isinstance(value, type):
            return cls._sanitize(asdict(cast(Any, value)))
        if isinstance(value, str):
            return redact_text(value)
        if isinstance(value, dict):
            return {str(key): cls._sanitize(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [cls._sanitize(item) for item in value]
        return value
