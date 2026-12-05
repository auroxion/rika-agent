"""Front agent: the only thing that talks to the user.

It answers plain chat itself, hands real work to the supervisor, acknowledges
immediately, and reports every outcome as a new message.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from src.front.outcomes import Outcome, summarize
from src.front.router import DIRECT, STATUS, STOP, WORKER, route_message
from src.front.supervisor import Runner, Supervisor

Send = Callable[[int, str], Awaitable[None]]   # (chat_id, text)


class FrontAgent:
    def __init__(self, supervisor: Supervisor, send: Send,
                 is_complex: Callable[[int, str], Awaitable[bool]]) -> None:
        self.sup = supervisor
        self.send = send
        self.is_complex = is_complex

    async def handle(self, user_id: int, chat_id: int, text: str,
                     direct_reply: Callable[[], Awaitable[None]],
                     make_runner: Callable[[], Runner]) -> str:
        """Route one message. Returns the route kind (useful for tests)."""
        route = await route_message(text, lambda t: self.is_complex(user_id, t))
        if route.kind == STOP:
            n = self.sup.cancel_user(user_id)
            await self.send(chat_id, f"Stopped {n} task(s)." if n else "Nothing to stop.")
        elif route.kind == STATUS:
            await self.send(chat_id, await self.status_text(user_id))
        elif route.kind == WORKER:
            ahead = self.sup.queued_ahead(user_id) + len(
                [o for o in self.sup.active_for(user_id) if o.status == "running"])
            o = await self.sup.submit(user_id, chat_id, text, make_runner())
            await self.send(chat_id, self.ack_text(o, ahead))
        else:
            await direct_reply()
        return route.kind

    @staticmethod
    def ack_text(o: Outcome, ahead: int) -> str:
        if ahead:
            return f"Queued [{o.id}]. {ahead} task(s) ahead of it. Send 'status' any time."
        return f"On it [{o.id}]. I'll message you when it's done. Send 'status' any time."

    async def status_text(self, user_id: int) -> str:
        open_now = self.sup.active_for(user_id)
        recent = await self.sup.store.list_for_user(user_id, limit=5)
        parts = ["Running:\n" + summarize(open_now) if open_now else "Nothing running."]
        done = [o for o in recent if not o.is_open]
        if done:
            parts.append("Recent:\n" + summarize(done))
        return "\n\n".join(parts)

    async def deliver(self, o: Outcome) -> None:
        """Supervisor notifier: report a finished worker as a new message."""
        if o.status == "done":
            body = (o.result or "").strip()
            text = body or f"[{o.id}] done. The result is in the working message above."
        elif o.status == "cancelled":
            text = f"[{o.id}] cancelled."
        elif o.status == "interrupted":
            text = f"[{o.id}] was interrupted by a restart. Ask again to rerun it: {o.goal[:80]}"
        else:
            text = f"[{o.id}] failed: {(o.error or 'unknown error')[:300]}"
        await self.send(o.chat_id, text)

    async def report_interrupted(self) -> int:
        """After a restart, tell each user about work that was cut off."""
        lost = await self.sup.recover_after_restart()
        for o in lost:
            await self.deliver(o)
        return len(lost)
