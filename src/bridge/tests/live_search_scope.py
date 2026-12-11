#!/usr/bin/env python3
"""Live proof that the conversation search scope setting decides what can be read.

The scope is the privacy-relevant part of conversation search: "current" means the
model may read this chat, "project" the chats that share this chat's project, and
"all" every conversation. A scope that is stored and ignored is worse than no
setting at all, because the person was told what it does.

So this suite puts a marker in two chats that share a project, and reads the tool
result the model is given under each scope.

    python3 src/bridge/tests/live_search_scope.py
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

MARKER = "zeppelin"


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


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
                if frame.get("type") == "block":
                    block = frame.get("block") or {}
                    await client.send(json.dumps({
                        "type": "block_answer",
                        "block_id": str(block.get("id") or ""),
                        "answer": {"decision": "approved"},
                    }))
                if frame.get("type") in {"message_complete", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def _search_output(bridge, chat_id: str) -> str:
    """Run one agent turn that calls conversation_search and return what it found."""
    bridge_process._ProviderHandler.tool_call = {"name": "conversation_search", "arguments": {"query": MARKER}}
    try:
        frames = _turn(bridge, chat_id, f"/agent search my chats for {MARKER}")
    finally:
        bridge_process._ProviderHandler.tool_call = None
    return " ".join(str(frame.get("output") or "") for frame in frames if frame.get("type") == "tool_result")


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-scope-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])

            project_id = str(((bridge.post("/api/projects", {"name": "Tea"})[1] or {}).get("project") or {}).get("id") or "")
            check("a project exists to share", bool(project_id), project_id)
            first = _conversation(bridge, "Scope A")
            second = _conversation(bridge, "Scope B")
            for chat_id in (first, second):
                bridge.post(f"/api/projects/{project_id}/conversations", {"conversation_id": chat_id})

            # One marker in each chat, so a hit names the chat it came from.
            _turn(bridge, first, f"{MARKER} note from chat A")
            _turn(bridge, second, f"{MARKER} note from chat B")

            bridge.put(
                "/api/settings",
                {"values": {"tools.conversation_search": True, "tools.conversation_search_scope": "current"}},
            )
            current = _search_output(bridge, second)
            check("the search ran under the current scope", bool(current), current[:200])
            check(
                "the current scope reads this chat",
                "chat B" in current,
                current[:300],
            )
            check(
                "the current scope does not read another chat in the same project",
                "chat A" not in current,
                current[:300],
            )

            bridge.put("/api/settings", {"values": {"tools.conversation_search_scope": "project"}})
            project = _search_output(bridge, second)
            check(
                "the project scope reaches the other chat in the project",
                "chat A" in project and "chat B" in project,
                project[:300],
            )

            bridge.put("/api/settings", {"values": {"tools.conversation_search_scope": "all"}})
            everywhere = _search_output(bridge, second)
            check(
                "the all scope still reads both chats",
                "chat A" in everywhere and "chat B" in everywhere,
                everywhere[:300],
            )

            # A scope the setting does not recognise must be refused, and the value
            # that was working must stay: silently widening to everything would be
            # the worst reading of a typo.
            status, payload = bridge.put(
                "/api/settings", {"values": {"tools.conversation_search_scope": "everything-please"}}
            )
            check(
                "an unrecognised scope is refused",
                status == 400,
                f"{status} {str(payload)[:200]}",
            )
            bridge.put("/api/settings", {"values": {"tools.conversation_search_scope": "current"}})
            narrow = _search_output(bridge, second)
            check(
                "back on the current scope, the other chat is out of reach again",
                "chat B" in narrow and "chat A" not in narrow,
                narrow[:300],
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
