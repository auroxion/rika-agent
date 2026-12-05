"""Outcomes: one durable record per piece of work the user asked for.

Every request that goes to a worker gets an Outcome. It moves through
queued -> running -> done | failed | cancelled | interrupted. On restart,
anything still queued or running is marked interrupted so the user can be told.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from src.db.connection import get_db

OPEN_STATES = ("queued", "running")
FINAL_STATES = ("done", "failed", "cancelled", "interrupted")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outcomes (
    id          TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    chat_id     INTEGER NOT NULL,
    parent_id   TEXT,
    depth       INTEGER NOT NULL DEFAULT 0,
    goal        TEXT NOT NULL,
    status      TEXT NOT NULL,
    result      TEXT,
    error       TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
)
"""


@dataclass
class Outcome:
    id: str
    user_id: int
    chat_id: int
    goal: str
    status: str = "queued"
    parent_id: Optional[str] = None
    depth: int = 0
    result: Optional[str] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATES


_COLS = "id, user_id, chat_id, parent_id, depth, goal, status, result, error, created_at, updated_at"


def _row(r) -> Outcome:
    return Outcome(
        id=r[0], user_id=r[1], chat_id=r[2], parent_id=r[3], depth=r[4], goal=r[5],
        status=r[6], result=r[7], error=r[8], created_at=r[9], updated_at=r[10],
    )


class OutcomeStore:
    def __init__(self) -> None:
        self._ready = False

    async def _ensure(self) -> None:
        if self._ready:
            return
        async with get_db() as db:
            await db.execute(_SCHEMA)
            await db.commit()
        self._ready = True

    async def create(self, user_id: int, chat_id: int, goal: str,
                     parent_id: Optional[str] = None, depth: int = 0) -> Outcome:
        await self._ensure()
        o = Outcome(id=uuid.uuid4().hex[:10], user_id=user_id, chat_id=chat_id,
                    goal=goal, parent_id=parent_id, depth=depth)
        async with get_db() as db:
            await db.execute(
                f"INSERT INTO outcomes ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (o.id, o.user_id, o.chat_id, o.parent_id, o.depth, o.goal, o.status,
                 o.result, o.error, o.created_at, o.updated_at),
            )
            await db.commit()
        return o

    async def set_status(self, outcome_id: str, status: str,
                         result: Optional[str] = None, error: Optional[str] = None) -> None:
        await self._ensure()
        async with get_db() as db:
            await db.execute(
                "UPDATE outcomes SET status=?, result=COALESCE(?, result), "
                "error=COALESCE(?, error), updated_at=? WHERE id=?",
                (status, result, error, time.time(), outcome_id),
            )
            await db.commit()

    async def get(self, outcome_id: str) -> Optional[Outcome]:
        await self._ensure()
        async with get_db() as db:
            cur = await db.execute(f"SELECT {_COLS} FROM outcomes WHERE id=?", (outcome_id,))
            r = await cur.fetchone()
        return _row(r) if r else None

    async def list_for_user(self, user_id: int, limit: int = 10,
                            only_open: bool = False) -> List[Outcome]:
        await self._ensure()
        q = f"SELECT {_COLS} FROM outcomes WHERE user_id=?"
        if only_open:
            q += " AND status IN ('queued','running')"
        q += " ORDER BY created_at DESC LIMIT ?"
        async with get_db() as db:
            cur = await db.execute(q, (user_id, limit))
            rows = await cur.fetchall()
        return [_row(r) for r in rows]

    async def interrupt_open(self) -> List[Outcome]:
        """Called once at startup: open work belongs to a dead process."""
        await self._ensure()
        async with get_db() as db:
            cur = await db.execute(
                f"SELECT {_COLS} FROM outcomes WHERE status IN ('queued','running')")
            rows = await cur.fetchall()
            await db.execute(
                "UPDATE outcomes SET status='interrupted', updated_at=? "
                "WHERE status IN ('queued','running')", (time.time(),))
            await db.commit()
        out = [_row(r) for r in rows]
        for o in out:
            o.status = "interrupted"
        return out


def summarize(outcomes: List[Outcome], detail=None) -> str:
    """Plain-text status snapshot, shared by /status and the front agent."""
    if not outcomes:
        return "Nothing running."
    now = time.time()
    lines: List[str] = []
    for o in outcomes:
        age = int(now - o.created_at)
        goal = o.goal.strip().replace("\n", " ")
        if len(goal) > 70:
            goal = goal[:67] + "..."
        extra = detail(o.id) if (detail and o.is_open) else ""
        tail = f" | {extra}" if extra else ""
        lines.append(f"[{o.id}] {o.status} ({age}s) {goal}{tail}")
    return "\n".join(lines)
