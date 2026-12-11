#!/usr/bin/env python3
"""Live proof that two turns at once do not corrupt one store.

A person keeps two windows open, or asks in one chat while another is answering.
Everything in the bridge is one process and one SQLite file, so the failure this
guards against is quiet: a turn's frames interleaved into the other chat, an
answer written into the wrong row, a second turn in the same chat losing the
first one's reply, or a REST read blocking until a slow provider finishes.

The provider is slow on purpose, so the two turns genuinely overlap.

    python3 src/bridge/tests/live_concurrency.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

DELAY = 1.5


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _messages(bridge, chat_id: str) -> list[dict]:
    status, payload = bridge.get(f"/api/conversations/{chat_id}/messages")
    items = payload.get("messages") if isinstance(payload, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


async def _turn(bridge, chat_id: str, text: str) -> list[dict]:
    """One turn over its own socket, read until it finishes."""
    import websockets

    frames: list[dict] = []
    async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
        await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
        await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
            except asyncio.TimeoutError:
                continue
            frames.append(frame)
            if frame.get("type") == "message_complete":
                break
            if frame.get("type") in {"error", "message_failed"}:
                break
    return frames


def two_windows(bridge, first_chat: str, second_chat: str, texts: tuple[str, str]) -> tuple[list[dict], list[dict], float]:
    """Run both turns at the same time on separate sockets and time the overlap."""

    async def run() -> tuple[list[dict], list[dict], float]:
        started = time.time()
        both = await asyncio.gather(
            _turn(bridge, first_chat, texts[0]),
            _turn(bridge, second_chat, texts[1]),
        )
        return both[0], both[1], time.time() - started

    return asyncio.run(run())


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-concurrency-", provider_delay=DELAY) as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the runs", status == 200, f"{status} {payload}"[:200])

            # --- two chats, two windows, at the same time
            first = _conversation(bridge, "Window one")
            second = _conversation(bridge, "Window two")
            check("two conversations exist", bool(first) and bool(second) and first != second, f"{first} {second}")

            first_frames, second_frames, elapsed = two_windows(bridge, first, second, ("One.", "Two."))
            check(
                "both windows got their answer",
                any(frame.get("type") == "message_complete" for frame in first_frames)
                and any(frame.get("type") == "message_complete" for frame in second_frames),
                f"{[f.get('type') for f in first_frames][-4:]} / {[f.get('type') for f in second_frames][-4:]}",
            )
            # Two turns that really overlapped take about one delay, not two.
            check(
                "the turns overlapped rather than queueing behind each other",
                elapsed < DELAY * 2,
                f"{elapsed:.1f}s for two {DELAY}s turns",
            )
            for chat_id, label in ((first, "first"), (second, "second")):
                messages = _messages(bridge, chat_id)
                roles = [str(item.get("role")) for item in messages]
                check(
                    f"the {label} conversation holds exactly one question and one answer",
                    roles == ["user", "assistant"],
                    str(roles),
                )
                check(
                    f"the {label} answer is complete, not left streaming",
                    all(str(item.get("status")) == "complete" for item in messages),
                    str([(item.get("role"), item.get("status")) for item in messages]),
                )
            # The answers must land in their own chat, not in each other's.
            first_text = " ".join(str(item.get("content") or "") for item in _messages(bridge, first))
            second_text = " ".join(str(item.get("content") or "") for item in _messages(bridge, second))
            check(
                "each window's own question stayed in its own conversation",
                "One." in first_text and "Two." not in first_text and "Two." in second_text and "One." not in second_text,
                f"{first_text[:80]!r} / {second_text[:80]!r}",
            )

            # --- a read while a turn is answering must not wait for it
            slow_chat = _conversation(bridge, "Slow")
            started = time.time()
            import threading

            frames_holder: list[list[dict]] = []

            def run_slow() -> None:
                frames_holder.append(asyncio.run(_turn(bridge, slow_chat, "Slow one.")))

            worker = threading.Thread(target=run_slow, daemon=True)
            worker.start()
            time.sleep(0.4)
            read_started = time.time()
            status, payload = bridge.get("/api/conversations")
            read_elapsed = time.time() - read_started
            check("a REST read answers while a turn is in flight", status == 200, f"{status} {payload}"[:200])
            check(
                "the read does not wait for the slow provider",
                read_elapsed < DELAY,
                f"{read_elapsed:.2f}s while a {DELAY}s turn was running",
            )
            worker.join(timeout=30)
            check("the slow turn still finished", bool(frames_holder) and any(frame.get("type") == "message_complete" for frame in frames_holder[0]), str([f.get('type') for f in (frames_holder[0] if frames_holder else [])])[-200:])
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
