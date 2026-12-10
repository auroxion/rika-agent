"""Persistence contracts for bot hosts, plus an in-memory store for tests."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol
from uuid import uuid4

from .models import BotLogEntry, BotRecord


class BotStore(Protocol):
    """The durable operations a bot host needs. The bridge backs this with the desktop store."""

    def list_bots(self) -> tuple[BotRecord, ...]: ...

    def get_bot(self, bot_id: str) -> BotRecord | None: ...

    def upsert_bot(self, record: BotRecord) -> BotRecord: ...

    def delete_bot(self, bot_id: str) -> bool: ...

    def append_bot_log(self, entry: BotLogEntry) -> BotLogEntry: ...

    def list_bot_logs(self, bot_id: str, *, limit: int = 100) -> tuple[BotLogEntry, ...]: ...

    def count_bot_messages(self, bot_id: str, *, since: datetime | None = None) -> dict[str, int]: ...


class InMemoryBotStore:
    """A deterministic store for tests and for hosts that only need a session."""

    def __init__(self) -> None:
        self._bots: dict[str, BotRecord] = {}
        self._logs: list[BotLogEntry] = []

    def list_bots(self) -> tuple[BotRecord, ...]:
        return tuple(self._bots.values())

    def get_bot(self, bot_id: str) -> BotRecord | None:
        return self._bots.get(bot_id)

    def upsert_bot(self, record: BotRecord) -> BotRecord:
        self._bots[record.bot_id] = record
        return record

    def delete_bot(self, bot_id: str) -> bool:
        return self._bots.pop(bot_id, None) is not None

    def append_bot_log(self, entry: BotLogEntry) -> BotLogEntry:
        stored = entry if entry.log_id else BotLogEntry(
            log_id=f"log-{uuid4().hex}",
            bot_id=entry.bot_id,
            direction=entry.direction,
            method=entry.method,
            payload=dict(entry.payload),
            at=entry.at,
        )
        self._logs.append(stored)
        return stored

    def list_bot_logs(self, bot_id: str, *, limit: int = 100) -> tuple[BotLogEntry, ...]:
        rows = [entry for entry in self._logs if entry.bot_id == bot_id]
        return tuple(rows[-limit:])

    def count_bot_messages(self, bot_id: str, *, since: datetime | None = None) -> dict[str, int]:
        rows = [entry for entry in self._logs if entry.bot_id == bot_id]
        incoming = [entry for entry in rows if entry.direction == "in"]
        if since is not None:
            incoming = [entry for entry in incoming if entry.at >= since]
        return {"last24h": len(incoming), "total": len([e for e in rows if e.direction == "in"])}


def payload_preview(value: Any, limit: int = 200) -> str:
    """A short, safe preview used by consoles that only show one line per entry."""
    text = str(value)
    return text if len(text) <= limit else f"{text[: limit - 1]}…"
