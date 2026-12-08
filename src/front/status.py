"""Live worker status. Replaces the work progress card.

Nothing here edits a Telegram message. Workers write their phase, current tool
and sub-agent notes into a WorkerStatus. /status and the front agent's "status"
answer read the same registry, so there is one source of truth.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

_REGISTRY: Dict[str, "WorkerStatus"] = {}


class WorkerStatus:
    """Drop-in for the old bubble: update(key, text) is all callers use."""

    def __init__(self, worker_id: str = "") -> None:
        self.worker_id = worker_id
        self.started = time.monotonic()
        self.phase = "starting"
        self.detail = ""
        self.turn = 0
        self.notes: Dict[str, str] = {}   # sub-agent id -> latest note
        if worker_id:
            _REGISTRY[worker_id] = self

    def update(self, key: str, text: str) -> None:
        if key in ("Thinking", "Tool"):
            self.phase, self.detail = key.lower(), text
            if key == "Thinking" and text.startswith("turn "):
                try:
                    self.turn = int(text.split()[1])
                except (IndexError, ValueError):
                    pass
        else:
            self.notes[key] = text

    def close(self) -> None:
        _REGISTRY.pop(self.worker_id, None)

    def line(self) -> str:
        secs = int(time.monotonic() - self.started)
        parts = [f"turn {self.turn}" if self.turn else "starting"]
        if self.phase == "tool" and self.detail:
            parts.append(self.detail)
        elif self.phase == "thinking":
            parts.append("thinking")
        if self.notes:
            parts.append(f"{len(self.notes)} sub-agent(s)")
        return f"{secs}s, " + ", ".join(parts)


def get(worker_id: str) -> Optional[WorkerStatus]:
    return _REGISTRY.get(worker_id)


def detail_for(worker_id: str) -> str:
    st = _REGISTRY.get(worker_id)
    return st.line() if st else ""


def all_lines() -> List[str]:
    return [f"[{wid}] {st.line()}" for wid, st in _REGISTRY.items()]
