"""Typed agent-lens work-surface descriptors."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping


class SurfaceKind(StrEnum):
    IDLE = "idle"
    TERMINAL = "terminal"
    CODE = "code"
    FILE = "file"
    GUI = "gui"
    TOOL = "tool"


@dataclass(frozen=True, slots=True)
class SurfaceFrame:
    sequence: int
    occurred_at: datetime
    kind: SurfaceKind
    title: str
    content: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class WorkSurface:
    run_id: str
    conversation_id: str
    live: SurfaceFrame | None
    timeline: tuple[SurfaceFrame, ...]
