#!/usr/bin/env python3
"""Live proof that automatic conversation titles obey their settings.

Naming a chat costs a provider call on the first reply, so the person is offered
a switch, a word limit and a prompt. A switch that is stored and ignored is the
worst version of that: the tokens are still spent and the chat is still renamed.

This suite drives real turns and reads the rename frame and the stored title.

    python3 src/bridge/tests/live_titles.py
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


def _conversation(bridge, title: str | None = None) -> str:
    """A chat id. With no title, the chat is left to be created by its first message,
    which is how the app makes one and what automatic naming depends on."""
    if title is not None:
        status, payload = bridge.post("/api/conversations", {"title": title})
        return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")
    return f"chat-title-{int(time.time() * 1_000_000)}"


def _turn(bridge, chat_id: str, text: str) -> list[dict]:
    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + 45
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") == "conversation_renamed":
                    break
                if frame.get("type") in {"message_complete", "message_failed"}:
                    # Naming runs as a task after the turn completes, so the rename
                    # frame arrives later. Closing the socket here would drop it.
                    linger = time.time() + 4
                    while time.time() < linger:
                        try:
                            later = json.loads(await asyncio.wait_for(client.recv(), timeout=linger - time.time()))
                        except (asyncio.TimeoutError, ValueError):
                            break
                        frames.append(later)
                        if later.get("type") == "conversation_renamed":
                            break
                    break
        return frames

    return asyncio.run(run())


def _title(bridge, chat_id: str) -> str:
    status, payload = bridge.get("/api/conversations")
    for item in (payload or {}).get("conversations") or []:
        if item.get("id") == chat_id:
            return str(item.get("title") or "")
    return ""


def _renames(frames: list[dict]) -> list[dict]:
    return [frame for frame in frames if frame.get("type") == "conversation_renamed"]


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-titles-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])

            # Default: titles are on, and the first reply renames the chat.
            chat_id = _conversation(bridge)
            frames = _turn(bridge, chat_id, "what should I cook tonight")
            renames = _renames(frames)
            check("a first turn renames the chat by default", bool(renames), [f.get("type") for f in frames][-6:])
            generated = _title(bridge, chat_id)
            check("the stored title changed with the rename", bool(generated), generated)
            check(
                "the title the window is told is the one that is stored",
                bool(renames) and str(((renames[0].get("conversation") or {}).get("title")) or "") == generated,
                f"{renames[:1]} stored={generated!r}",
            )
            check(
                "the generated title is short enough to be a title",
                0 < len(generated.split()) <= 12,
                generated,
            )

            # The word limit is a real limit, not a hint in the prompt.
            bridge.put("/api/settings", {"values": {"titles.max_words": 2}})
            limited_chat = _conversation(bridge)
            _turn(bridge, limited_chat, "plan a weekend in Lisbon with two small children")
            limited = _title(bridge, limited_chat)
            check("a two word limit produces a title of two words or fewer", 0 < len(limited.split()) <= 2, limited)

            # Switched off: no rename, no provider call for naming, title stays derived.
            bridge.put("/api/settings", {"values": {"titles.max_words": 6, "titles.enabled": False}})
            off_chat = _conversation(bridge, "Kitchen plans")
            bridge_process._ProviderHandler.requests.clear()
            frames = _turn(bridge, off_chat, "and what about breakfast")
            check("with titles off nothing renames the chat", not _renames(frames), [f.get("type") for f in frames][-6:])
            check(
                "with titles off the chat keeps the title it had",
                _title(bridge, off_chat) == "Kitchen plans",
                _title(bridge, off_chat),
            )
            naming_calls = [
                body
                for body in bridge_process._ProviderHandler.requests
                if isinstance(body, dict) and "conversation title" in json.dumps(body).lower()
            ]
            check("with titles off no title request is made at all", not naming_calls, str(len(naming_calls)))

            # Back on: naming resumes, so the switch is a switch and not a one-way door.
            bridge.put("/api/settings", {"values": {"titles.enabled": True}})
            on_chat = _conversation(bridge)
            frames = _turn(bridge, on_chat, "how do I poach an egg")
            check("turning titles back on renames the next chat", bool(_renames(frames)), [f.get("type") for f in frames][-6:])

            # A prompt that can never work is refused when it is saved, not silently
            # swallowed at naming time.
            status, payload = bridge.put("/api/settings", {"values": {"titles.prompt": "Name this chat."}})
            check(
                "a title prompt without {conversation} is refused when it is saved",
                status == 400,
                f"{status} {str(payload)[:200]}",
            )
            status, payload = bridge.put("/api/settings", {"values": {"titles.max_words": 40}})
            check("an out of range word limit is refused", status == 400, f"{status} {str(payload)[:200]}")
            # Naming still works after the refusals, so a rejected value left the
            # working configuration in place instead of breaking it.
            after_chat = _conversation(bridge)
            frames = _turn(bridge, after_chat, "how long do I boil an egg")
            check(
                "naming still works after the refusals",
                bool(_renames(frames)) and bool(_title(bridge, after_chat)),
                [f.get("type") for f in frames][-6:],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
