#!/usr/bin/env python3
"""Live proof that a conversation's tool policy decides what runs, server-side.

The policy is per category and has three states. Each one is a different promise
to the person who set it:

* allow: the tool runs, with no card in the way.
* deny: the tool does not run, and the model is told why.
* ask: the run pauses on a card, and the answer decides. Approving lets the tool
  run and remembers the decision for the conversation; refusing must leave the
  tool unrun and the policy asking.

All of this is enforced in the bridge, so a window that never draws the card, or
a bot driving the same socket, gets the same answer. That is what this proves: the
socket and the store, not a panel.

    python3 src/bridge/tests/live_tool_policy.py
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

CATEGORY = "memory"
TOOL_CALL = {
    "name": "memory_save",
    "arguments": {"path": "/profile/preferences/brew.md", "scope": "profile", "kind": "note", "content": "Brews at 80 degrees."},
}


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _policy(bridge, chat_id: str, decision: str) -> tuple[int, object]:
    return bridge.put(f"/api/conversations/{chat_id}/tool-policy", {"policy": {CATEGORY: decision}})


def _state_policy(bridge, chat_id: str) -> dict:
    status, payload = bridge.get(f"/api/conversations/{chat_id}/state")
    state = payload.get("state") if isinstance(payload, dict) else {}
    return dict((state or {}).get("tool_policy") or {})


def _turn(bridge, chat_id: str, decision: str | None) -> list[dict]:
    """One agentic turn, answering a policy card with `decision` when one appears."""

    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            await client.send(json.dumps({"type": "message", "text": "/agent remember how I brew tea", "chat_id": chat_id}))
            deadline = time.time() + 45
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") == "block":
                    block = frame.get("block") or {}
                    block_id = str(block.get("id") or "")
                    if block_id.startswith("tool-policy-"):
                        # The card under test. A window answers it; so does this.
                        await client.send(json.dumps({
                            "type": "block_answer",
                            "block_id": block_id,
                            "answer": {"decision": "approved" if decision == "approve" else "dismissed"},
                        }))
                    else:
                        # The memory consent card, which this suite is not testing.
                        await client.send(json.dumps({
                            "type": "block_answer",
                            "block_id": block_id,
                            "answer": {"decision": "approved"},
                        }))
                if frame.get("type") in {"message_complete", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def _tool_outputs(frames: list[dict]) -> str:
    return " ".join(str(frame.get("output") or "") for frame in frames if frame.get("type") == "tool_result")


def _policy_cards(frames: list[dict]) -> list[str]:
    return [
        str((frame.get("block") or {}).get("id"))
        for frame in frames
        if frame.get("type") == "block" and str((frame.get("block") or {}).get("id") or "").startswith("tool-policy-")
    ]


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-policy-", tool_call=TOOL_CALL) as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the runs", status == 200, f"{status} {payload}"[:200])
            bridge.put("/api/settings", {"values": {"memory.write_enabled": True}})
            chat_id = _conversation(bridge, "Policy")
            check("a conversation exists to run in", bool(chat_id), chat_id)

            # --- allow (the default): the tool runs, nothing asks
            check("the default policy is empty, so every category allows", _state_policy(bridge, chat_id) == {}, str(_state_policy(bridge, chat_id)))
            frames = _turn(bridge, chat_id, decision=None)
            check("with allow, no policy card is shown", not _policy_cards(frames), str(_policy_cards(frames)))
            check("with allow, the tool ran", "saved" in _tool_outputs(frames), _tool_outputs(frames)[:200])

            # --- deny: the tool does not run
            status, payload = _policy(bridge, chat_id, "deny")
            check("a deny decision is accepted", status == 200, f"{status} {payload}"[:200])
            check("the deny decision is stored", _state_policy(bridge, chat_id).get(CATEGORY) == "deny", str(_state_policy(bridge, chat_id)))
            frames = _turn(bridge, chat_id, decision=None)
            check("with deny, no card is shown either", not _policy_cards(frames), str(_policy_cards(frames)))
            denied = _tool_outputs(frames)
            check("with deny, the tool did not run", "saved" not in denied and "denied" in denied.lower(), denied[:300])

            # --- ask, answered yes: the tool runs and the decision is remembered
            status, payload = _policy(bridge, chat_id, "ask")
            check("an ask decision is accepted", status == 200, f"{status} {payload}"[:200])
            frames = _turn(bridge, chat_id, decision="approve")
            cards = _policy_cards(frames)
            check("with ask, the run pauses on a card", bool(cards), str([f.get("type") for f in frames])[-200:])
            check("approving the card lets the tool run", "saved" in _tool_outputs(frames), _tool_outputs(frames)[:300])
            check(
                "approving the card remembers the decision for this conversation",
                _state_policy(bridge, chat_id).get(CATEGORY) == "allow",
                str(_state_policy(bridge, chat_id)),
            )

            # --- ask, answered no: the tool does not run, and it keeps asking
            status, payload = _policy(bridge, chat_id, "ask")
            check("ask can be set again after an approval", status == 200, f"{status} {payload}"[:200])
            frames = _turn(bridge, chat_id, decision="refuse")
            cards = _policy_cards(frames)
            check("with ask, the run pauses on a card again", bool(cards), str([f.get("type") for f in frames])[-200:])
            refused = _tool_outputs(frames)
            check("refusing the card stops the tool", "saved" not in refused, refused[:300])
            check(
                "refusing the card leaves the policy asking",
                _state_policy(bridge, chat_id).get(CATEGORY) == "ask",
                str(_state_policy(bridge, chat_id)),
            )

            # --- an unknown category is refused rather than stored
            status, payload = bridge.put(f"/api/conversations/{chat_id}/tool-policy", {"policy": {"not-a-category": "deny"}})
            check("an unknown category is refused", status == 400, f"{status} {str(payload)[:200]}")
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
