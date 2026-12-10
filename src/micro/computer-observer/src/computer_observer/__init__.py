from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class GUIActionKind(StrEnum):
    CLICK = "gui_click"
    TYPE = "gui_type"
    SCROLL = "gui_scroll"
    OBSERVATION = "gui_observation"

@dataclass(frozen=True)
class GUIAction:
    kind: GUIActionKind
    summary: str
    checkpoint: str | None = None
    x: int | None = None
    y: int | None = None
    def __post_init__(self) -> None:
        if not self.summary:
            raise ValueError("GUI action summary is required")
        if (self.x is None) != (self.y is None):
            raise ValueError("GUI coordinates must be supplied together")
