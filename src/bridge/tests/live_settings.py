#!/usr/bin/env python3
"""Live proof that a setting does what its label says.

A settings screen is a promise. The failure that matters is a switch that flips in
the store and changes nothing in the work: the person turns something on, nothing
happens, and no error tells them why. The way to catch that is to look at what the
model is actually offered, not at the stored value.

`tools.conversation_search` is the case here: it is opt-in, and its whole effect
is whether the model is handed that tool. The provider is the witness, because
the tools list it receives is exactly what the turn can use.

    python3 src/bridge/tests/live_settings.py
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

SEARCH_TOOL = "conversation_search"


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _agent_turn(bridge, chat_id: str, text: str = "/agent what did we decide about tea?") -> list[dict]:
    """One agentic turn over the socket, read until it ends."""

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
                if frame.get("type") == "message_complete" or frame.get("type") == "message_failed":
                    break
        return frames

    return asyncio.run(run())


def _offered_tools() -> list[str]:
    """The tool names the provider was offered on the last request it received."""
    requests = bridge_process._ProviderHandler.requests
    if not requests:
        return []
    return [str((item.get("function") or {}).get("name")) for item in (requests[-1].get("tools") or [])]


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-settings-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])
            chat_id = _conversation(bridge, "Settings")
            check("a conversation exists to run in", bool(chat_id), chat_id)

            # --- the default: off means the model is not offered the tool
            frames = _agent_turn(bridge, chat_id)
            check("a turn completes before the setting is touched", any(frame.get("type") == "message_complete" for frame in frames), str([f.get("type") for f in frames])[-200:])
            check(
                "conversation search is off by default, so the model is not offered it",
                SEARCH_TOOL not in _offered_tools(),
                str(_offered_tools())[:300],
            )

            # --- turning it on has to change what the model is offered
            status, payload = bridge.put("/api/settings", {"values": {"tools.conversation_search": True}})
            check("the setting can be turned on", status == 200, f"{status} {payload}"[:200])
            frames = _agent_turn(bridge, chat_id)
            check("the turn after the change completes", any(frame.get("type") == "message_complete" for frame in frames), str([f.get("type") for f in frames])[-200:])
            check(
                "turning conversation search on offers the tool to the model",
                SEARCH_TOOL in _offered_tools(),
                str(_offered_tools())[:300],
            )

            # --- and turning it off has to take it away again
            status, payload = bridge.put("/api/settings", {"values": {"tools.conversation_search": False}})
            check("the setting can be turned off", status == 200, f"{status} {payload}"[:200])
            frames = _agent_turn(bridge, chat_id)
            check("the turn after turning it off completes", any(frame.get("type") == "message_complete" for frame in frames), str([f.get("type") for f in frames])[-200:])
            check(
                "turning conversation search off takes the tool away again",
                SEARCH_TOOL not in _offered_tools(),
                str(_offered_tools())[:300],
            )

            # --- a stored value the tool cannot use falls back instead of breaking
            status, payload = bridge.put("/api/settings", {"values": {"tools.conversation_search": True, "tools.conversation_search_max_results": 99}})
            check("an out-of-range result cap is accepted or refused cleanly", status in {200, 400}, f"{status} {payload}"[:200])
            if status == 200:
                frames = _agent_turn(bridge, chat_id)
                check(
                    "an out-of-range cap still leaves a working turn",
                    any(frame.get("type") == "message_complete" for frame in frames),
                    str([f.get("type") for f in frames])[-200:],
                )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
