"""Projection of durable activity events into live and historical agent-lens frames."""

from __future__ import annotations

from typing import Any

from desktop_store import DesktopStore

from .models import SurfaceFrame, SurfaceKind, WorkSurface


class WorkSurfaceProjection:
    def __init__(self, store: DesktopStore) -> None:
        self._store = store

    def project(self, run_id: str) -> WorkSurface:
        events = self._store.list_activity(run_id)
        if not events:
            return WorkSurface(run_id, "", None, ())
        frames = tuple(self._frame(event.sequence, event.occurred_at, event.event_type, event.summary, event.payload) for event in events)
        live = next((frame for frame in reversed(frames) if frame.kind is not SurfaceKind.IDLE), None)
        return WorkSurface(run_id, events[0].conversation_id, live, frames)

    @staticmethod
    def _frame(sequence: int, occurred_at: object, event_type: str, summary: str, payload: dict[str, Any]) -> SurfaceFrame:
        kind = SurfaceKind.TOOL
        lowered = event_type.lower()
        if "terminal" in lowered or "shell" in lowered:
            kind = SurfaceKind.TERMINAL
        elif "code" in lowered or "write" in lowered or "edit" in lowered:
            kind = SurfaceKind.CODE
        elif "file" in lowered or "read" in lowered:
            kind = SurfaceKind.FILE
        elif "computer" in lowered or "gui" in lowered or "screenshot" in lowered:
            kind = SurfaceKind.GUI
        elif event_type in {"run_completed", "run_failed", "run_cancelled"}:
            kind = SurfaceKind.IDLE
        return SurfaceFrame(sequence, occurred_at, kind, summary, dict(payload))
