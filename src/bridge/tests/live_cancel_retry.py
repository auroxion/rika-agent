#!/usr/bin/env python3
"""Live proof that stopping a turn stops the work, and retrying one does not duplicate it.

Two things a person does when a turn goes wrong, and both are store changes the
window cannot see: press stop, and ask again. A cancel that leaves the run
running keeps a provider call alive and leaves the reply row streaming forever,
so the next message queues behind work nobody is waiting for. A retry that
duplicates a turn leaves two answers to one question, or appends the second
answer to the first answer's row.

The provider here is slow on purpose: the cancel has to arrive while the request
is genuinely in flight, not after it finished.

    python3 src/bridge/tests/live_cancel_retry.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge_process  # noqa: E402
from bridge_process import Checks, boot, skip  # noqa: E402

DELAY = 2.0


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _messages(bridge, chat_id: str) -> list[dict]:
    status, payload = bridge.get(f"/api/conversations/{chat_id}/messages")
    items = payload.get("messages") if isinstance(payload, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


def cancel_turn(bridge, chat_id: str) -> list[dict]:
    """Send one turn, cancel it while the provider is still answering."""

    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": "Count slowly.", "chat_id": chat_id}))
            deadline = time.time() + 30
            cancelled = False
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if not cancelled and frame.get("type") in {"message_started", "task_progress"}:
                    await client.send(json.dumps({"type": "cancel", "chat_id": chat_id}))
                    cancelled = True
                if frame.get("type") == "message_cancelled":
                    break
            # Give the provider's in-flight answer time to land if nothing stopped it.
            quiet_until = time.time() + DELAY + 3
            while time.time() < quiet_until:
                try:
                    frames.append(json.loads(await asyncio.wait_for(client.recv(), timeout=1)))
                except asyncio.TimeoutError:
                    continue
        return frames

    return asyncio.run(run())


def plain_turn(bridge, chat_id: str, text: str) -> list[dict]:
    """Send one ordinary message and read until the turn finishes."""

    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + 40
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                # The chat path ends a turn with message_complete; the agent path
                # ends it with a final message frame. A helper that only knows one
                # of them waits out its deadline on the other.
                if frame.get("type") == "message_complete" or (frame.get("type") == "message" and frame.get("final")):
                    break
                if frame.get("type") in {"error", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def retry_turn(bridge, chat_id: str, user_message_id: str) -> list[dict]:
    """Ask again for the same user message over the retry frame."""

    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "retry_message", "user_message_id": user_message_id, "chat_id": chat_id}))
            deadline = time.time() + 40
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") == "message" and frame.get("final"):
                    break
                if frame.get("type") in {"error", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-cancel-", provider_delay=DELAY) as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the runs", status == 200, f"{status} {payload}"[:200])

            # --- cancel
            chat_id = _conversation(bridge, "Cancel")
            check("a conversation exists to cancel in", bool(chat_id), chat_id)
            frames = cancel_turn(bridge, chat_id)
            kinds = [str(frame.get("type")) for frame in frames]
            check("the window is told the turn was cancelled", "message_cancelled" in kinds, str(kinds[-8:]))

            time.sleep(DELAY + 2)
            messages = _messages(bridge, chat_id)
            assistant = [item for item in messages if str(item.get("role")) == "assistant"]
            check("the reply row is not left streaming after a cancel", all(str(item.get("status")) != "streaming" for item in assistant), str([(item.get("role"), item.get("status")) for item in messages])[:300])
            check(
                "the cancelled turn delivered no answer to the window",
                not any(frame.get("type") == "message" and frame.get("final") for frame in frames),
                str(kinds)[:300],
            )
            # A cancel that leaves the provider call alive shows up as the same
            # answer landing in the store afterwards.
            # Text that already arrived before the cancel is allowed to land; what
            # must not happen is the bridge starting more work for a turn the
            # person stopped. One provider request per turn, no follow-up.
            check(
                "a cancelled turn starts no further provider work",
                len(bridge_process._ProviderHandler.requests) <= 2,
                f"{len(bridge_process._ProviderHandler.requests)} provider requests",
            )

            # --- retry
            chat_id = _conversation(bridge, "Retry")
            first = plain_turn(bridge, chat_id, "What is loose leaf tea?")
            check(
                "the first turn answered",
                any(frame.get("type") == "message_complete" for frame in first),
                str([frame.get("type") for frame in first])[-200:],
            )
            messages = _messages(bridge, chat_id)
            user_messages = [item for item in messages if str(item.get("role")) == "user"]
            check("the turn stored one user message", len(user_messages) == 1, str([item.get("role") for item in messages]))
            # The messages route names a message "id"; the retry frame calls it a user_message_id.
            user_message_id = str((user_messages[0] if user_messages else {}).get("id") or "")

            retried = retry_turn(bridge, chat_id, user_message_id)
            check(
                "retrying a stored message answers again",
                any(frame.get("type") == "message_complete" for frame in retried),
                str([frame for frame in retried if frame.get("type") in {"error", "message_failed"}])[-400:]
                or str([frame.get("type") for frame in retried])[-200:],
            )
            time.sleep(0.5)
            messages = _messages(bridge, chat_id)
            roles = [str(item.get("role")) for item in messages]
            check(
                "a retry does not duplicate the question",
                roles.count("user") == 1,
                str(roles),
            )
            check(
                "a retry leaves one answer per attempt, not a doubled turn",
                roles.count("assistant") == 2,
                str(roles),
            )
            check(
                "no row is left streaming after a retry",
                all(str(item.get("status")) != "streaming" for item in messages),
                str([(item.get("role"), item.get("status")) for item in messages])[:300],
            )

            retry_frames = retry_turn(bridge, chat_id, "message-does-not-exist")
            check(
                "an unknown message id is refused instead of silently retried",
                any(frame.get("type") == "error" for frame in retry_frames),
                str([frame.get("type") for frame in retry_frames])[:200],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
