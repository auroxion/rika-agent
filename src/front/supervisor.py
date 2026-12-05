"""Worker supervisor: lifecycle, queueing, limits, cancellation, stall detection.

A worker is any coroutine factory. The supervisor never looks inside it. It
enforces three limits (depth, fan-out per parent, concurrent workers per
user), keeps an Outcome for each worker, and cancels a whole tree on request.
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Dict, List, Optional

from src.front.outcomes import Outcome, OutcomeStore
from src.utils.logger import logger

Runner = Callable[["WorkerContext"], Awaitable[Optional[str]]]
Notifier = Callable[[Outcome], Awaitable[None]]


class LimitError(Exception):
    """Raised when a submit would break a depth or fan-out limit."""


class WorkerContext:
    """Handed to a runner so it can report liveness and check for cancellation."""

    def __init__(self, outcome: Outcome, supervisor: "Supervisor") -> None:
        self.outcome = outcome
        self._sup = supervisor
        self.last_beat = time.monotonic()

    def heartbeat(self) -> None:
        self.last_beat = time.monotonic()

    async def spawn(self, goal: str, runner: Runner) -> Outcome:
        """Start a child worker. Depth and fan-out limits apply."""
        return await self._sup.submit(
            self.outcome.user_id, self.outcome.chat_id, goal, runner,
            parent_id=self.outcome.id,
        )


class Supervisor:
    def __init__(
        self,
        store: Optional[OutcomeStore] = None,
        notifier: Optional[Notifier] = None,
        max_depth: int = 2,
        max_children: int = 4,
        max_concurrent_per_user: int = 1,
        stall_seconds: float = 300.0,
    ) -> None:
        self.store = store or OutcomeStore()
        self.notifier = notifier
        self.max_depth = max_depth
        self.max_children = max_children
        self.max_concurrent = max_concurrent_per_user
        self.stall_seconds = stall_seconds
        self._tasks: Dict[str, asyncio.Task] = {}
        self._ctx: Dict[str, WorkerContext] = {}
        self._children: Dict[str, List[str]] = {}
        self._slots: Dict[int, asyncio.Semaphore] = {}
        self._cancelled: set = set()

    # ---- submit -------------------------------------------------------
    async def submit(self, user_id: int, chat_id: int, goal: str, runner: Runner,
                     parent_id: Optional[str] = None) -> Outcome:
        depth = 0
        if parent_id:
            parent = self._ctx.get(parent_id)
            if parent is None:
                raise LimitError("parent worker is not running")
            depth = parent.outcome.depth + 1
            if depth >= self.max_depth:
                raise LimitError(f"max worker depth {self.max_depth} reached")
            if len(self._children.get(parent_id, [])) >= self.max_children:
                raise LimitError(f"max {self.max_children} children per worker reached")

        outcome = await self.store.create(user_id, chat_id, goal, parent_id, depth)
        ctx = WorkerContext(outcome, self)
        self._ctx[outcome.id] = ctx
        if parent_id:
            self._children.setdefault(parent_id, []).append(outcome.id)
        self._tasks[outcome.id] = asyncio.create_task(self._run(ctx, runner))
        return outcome

    def queued_ahead(self, user_id: int) -> int:
        return sum(1 for c in self._ctx.values()
                   if c.outcome.user_id == user_id and c.outcome.status == "queued")

    async def _run(self, ctx: WorkerContext, runner: Runner) -> None:
        o = ctx.outcome
        sem = self._slots.setdefault(o.user_id, asyncio.Semaphore(self.max_concurrent))
        # Child workers run under their parent's slot, so they skip the queue.
        slot = sem if o.parent_id is None else None
        try:
            if slot:
                await slot.acquire()
            try:
                o.status = "running"
                ctx.heartbeat()
                await self.store.set_status(o.id, "running")
                result = await runner(ctx)
                o.status, o.result = "done", result
                await self.store.set_status(o.id, "done", result=result)
            finally:
                if slot:
                    slot.release()
        except asyncio.CancelledError:
            o.status = "cancelled"
            await self.store.set_status(o.id, "cancelled")
        except Exception as exc:  # worker failure must not crash the supervisor
            logger.error("worker_failed", outcome=o.id, error=str(exc))
            o.status, o.error = "failed", str(exc)
            await self.store.set_status(o.id, "failed", error=str(exc))
        finally:
            self._tasks.pop(o.id, None)
            self._ctx.pop(o.id, None)
            if self.notifier and o.parent_id is None:
                try:
                    await self.notifier(o)
                except Exception as exc:
                    logger.error("notify_failed", outcome=o.id, error=str(exc))

    # ---- control ------------------------------------------------------
    def _tree(self, outcome_id: str) -> List[str]:
        ids = [outcome_id]
        for c in self._children.get(outcome_id, []):
            ids.extend(self._tree(c))
        return ids

    def cancel(self, outcome_id: str) -> int:
        """Cancel a worker and all its descendants. Returns how many were cancelled."""
        n = 0
        for oid in reversed(self._tree(outcome_id)):
            t = self._tasks.get(oid)
            if t and not t.done():
                t.cancel()
                n += 1
        return n

    def cancel_user(self, user_id: int) -> int:
        roots = [c.outcome.id for c in self._ctx.values()
                 if c.outcome.user_id == user_id and c.outcome.parent_id is None]
        return sum(self.cancel(r) for r in roots)

    def stalled(self) -> List[Outcome]:
        now = time.monotonic()
        return [c.outcome for c in self._ctx.values()
                if c.outcome.status == "running" and now - c.last_beat > self.stall_seconds]

    def active_for(self, user_id: int) -> List[Outcome]:
        return [c.outcome for c in self._ctx.values() if c.outcome.user_id == user_id]

    async def wait(self, outcome_id: str) -> None:
        t = self._tasks.get(outcome_id)
        if t:
            await asyncio.gather(t, return_exceptions=True)

    async def recover_after_restart(self) -> List[Outcome]:
        """Mark work left open by a previous process as interrupted and return it."""
        return await self.store.interrupt_open()
