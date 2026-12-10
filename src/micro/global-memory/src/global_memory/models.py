"""Public records for Aira Desktop global memory."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class MemoryCapture:
    node_id: str
    path: str
    scope: str
    kind: str
    content: str
    metadata: dict[str, Any]
    consent_state: str
    revision: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryRecall:
    node_id: str
    path: str
    scope: str
    kind: str
    content: str
    metadata: dict[str, Any]
    consent_state: str
    revision: int
    provenance: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MemoryTreeEntry:
    node_id: str
    path: str
    name: str
    scope: str
    kind: str
    revision: int
    deleted: bool
    children: tuple["MemoryTreeEntry", ...]
    #: Consent travels with the tree so a caller can show proposed nodes for
    #: approval instead of treating every stored node as approved (Q62).
    consent_state: str = "approved"
