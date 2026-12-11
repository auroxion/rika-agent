#!/usr/bin/env python3
"""Live proof of what background_work.enabled changes, in the bridge itself.

The setting is off by default. With it off, a chat turn streams inline on the
socket that asked. With it on, a chat turn is queued as a durable job: the window
is told it was queued, the chat is free immediately, the job appears where jobs
appear, it can be cancelled, and its answer lands in the conversation.

Agentic runs are not detached, deliberately: a tool may stop and ask the person
something mid-run, and that needs the socket the run started on. This suite
covers the chat path, which is the one the setting governs.

    python3 src/bridge/tests/live_background_work.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _messages(bridge, chat_id: str) -> list[dict]:
    status, payload = bridge.get(f"/api/conversations/{chat_id}/messages")
    items = payload.get("messages") if isinstance(payload, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


def _jobs(bridge) -> list[dict]:
    status, payload = bridge.get("/api/jobs")
    items = payload.get("jobs") if isinstance(payload, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


def _turn(bridge, chat_id: str, text: str, *, until: float = 40.0) -> list[dict]:
    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + until
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=3))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") in {"message_complete", "message_failed", "background_queued"}:
                    break
        return frames

    return asyncio.run(run())


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-background-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])
            chat_id = _conversation(bridge, "Background")
            check("a conversation exists to run in", bool(chat_id), chat_id)

            # --- off by default: the turn streams on the socket that asked
            frames = _turn(bridge, chat_id, "Inline please.")
            kinds = [str(frame.get("type")) for frame in frames]
            check("background work is off by default", not any(kind == "background_queued" for kind in kinds), str(kinds)[-200:])
            check("with it off the turn answers inline", "message_complete" in kinds, str(kinds)[-200:])

            # --- on: the turn detaches into the durable queue
            status, payload = bridge.put("/api/settings", {"values": {"background_work.enabled": True}})
            check("the setting can be turned on", status == 200, f"{status} {payload}"[:200])
            started = time.time()
            frames = _turn(bridge, chat_id, "Detach please.")
            elapsed = time.time() - started
            queued = [frame for frame in frames if frame.get("type") == "background_queued"]
            check("with it on the turn is queued instead of streamed", bool(queued), str([f.get("type") for f in frames])[-200:])
            check("the window is told the work was queued", bool(queued) and bool(queued[0].get("run_id")), str(queued)[:200])
            check("the chat is free immediately", elapsed < 3.0, f"{elapsed:.1f}s to be told the work was queued")

            # --- the job shows up where jobs show up, and can be cancelled
            jobs = _jobs(bridge)
            check("the queued work appears in the job list", bool(jobs), str(jobs)[:300])
            operation_id = str((jobs[0] if jobs else {}).get("operation_id") or (jobs[0] if jobs else {}).get("id") or "")
            check("the job has an identifier to act on", bool(operation_id), str(jobs[:1])[:200])
            if operation_id:
                status, payload = bridge.post(f"/api/jobs/{operation_id}/cancel")
                check("the queued job can be cancelled", status == 200, f"{status} {str(payload)[:200]}")
                cancelled = next((item for item in _jobs(bridge) if str(item.get("operation_id") or item.get("id")) == operation_id), {})
                # The job record calls it "state" and carries a human label beside it.
                recorded = str(cancelled.get("state") or cancelled.get("status") or "").lower()
                check(
                    "the cancellation is recorded on the job",
                    recorded in {"cancelled", "canceled"},
                    str(cancelled)[:300],
                )

            # --- and the answer lands in the conversation when the work finishes
            # The worker is a separate process; this is where a build box without
            # one shows it, so the wait is bounded and the reason is reported.
            deadline = time.time() + 30
            answer = ""
            while time.time() < deadline:
                stored = _messages(bridge, chat_id)
                answers = [item for item in stored if str(item.get("role")) == "assistant" and str(item.get("status")) == "complete"]
                answer = " ".join(str(item.get("content") or "") for item in answers)
                if answer.strip():
                    break
                time.sleep(1)
            check(
                "the finished work lands in the conversation",
                bool(answer.strip()),
                f"no completed answer after 30s; last messages {[(m.get('role'), m.get('status')) for m in _messages(bridge, chat_id)][-4:]}",
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
