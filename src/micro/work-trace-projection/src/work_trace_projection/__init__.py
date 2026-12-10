from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class WorkTraceProjection:
    sequence: int
    summary: str
    kind: str
    terminal_preview_available: bool

def compact(event: object) -> WorkTraceProjection:
    kind = getattr(event, "kind", "unknown")
    kind = getattr(kind, "value", str(kind))
    return WorkTraceProjection(
        sequence=int(event.sequence),
        summary=str(event.display_summary),
        kind=kind,
        terminal_preview_available=kind == "terminal_output",
    )
