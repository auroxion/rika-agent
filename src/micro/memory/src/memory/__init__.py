from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone

@dataclass(frozen=True)
class MemoryEntry:
    task_id: str
    key: str
    value: str
    created_at: datetime

class TaskMemory:
    def __init__(self) -> None:
        self._entries: dict[str, list[MemoryEntry]] = {}
    def remember(self, task_id: str, key: str, value: str) -> MemoryEntry:
        entry = MemoryEntry(task_id, key, value, datetime.now(timezone.utc))
        self._entries.setdefault(task_id, []).append(entry)
        return entry
    def recall(self, task_id: str) -> tuple[MemoryEntry, ...]:
        return tuple(self._entries.get(task_id, ()))
