#!/usr/bin/env python3
"""Live proof that the agent step budget stops a loop that would keep going.

A model that keeps asking for tools can run up a bill and a wait with nothing to
show for it. agent.max_steps is the bound that stops it, and a bound that is
stored and never applied is the worst kind: the run looks normal while it does
not stop.

The fake provider is asked for a tool call on every request in the run, so the
loop only ends because the budget ends it.

    python3 src/bridge/tests/live_agent_steps.py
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

STEPS = 2


def _turn(bridge, chat_id: str, text: str) -> list[dict]:
    async def run() -> list[dict]:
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


def _endless_run(bridge, chat_id: str) -> list[dict]:
    """One agent turn where the provider never stops asking for a tool."""
    bridge_process._ProviderHandler.requests.clear()
    bridge_process._ProviderHandler.tool_call = {"name": "skill_list", "arguments": {}}
    bridge_process._ProviderHandler.tool_calls_per_run = 99
    try:
        return _turn(bridge, chat_id, "/agent keep looking things up")
    finally:
        bridge_process._ProviderHandler.tool_call = None
        bridge_process._ProviderHandler.tool_calls_per_run = None


def _tool_results(frames: list[dict]) -> int:
    return sum(1 for frame in frames if frame.get("type") == "tool_result")


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-steps-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])

            # A generous budget: the loop keeps going, so the suite can see that a
            # bounded run really is bounded rather than finishing on its own.
            bridge.put("/api/settings", {"values": {"agent.max_steps": 6}})
            frames = _endless_run(bridge, f"chat-steps-a-{int(time.time() * 1_000_000)}")
            generous = _tool_results(frames)
            check("a generous budget lets the loop run several steps", generous >= 3, f"{generous} tool results")

            # The budget under test.
            status, payload = bridge.put("/api/settings", {"values": {"agent.max_steps": STEPS}})
            check("a small step budget can be saved", status == 200, f"{status} {str(payload)[:200]}")
            frames = _endless_run(bridge, f"chat-steps-b-{int(time.time() * 1_000_000)}")
            bounded = _tool_results(frames)
            check(
                "the loop stops at the step budget instead of running on",
                bounded <= STEPS,
                f"{bounded} tool results for a budget of {STEPS}",
            )
            check(
                "the budget really stopped it, rather than the run ending early for another reason",
                bounded < generous,
                f"bounded={bounded} generous={generous}",
            )
            types = [frame.get("type") for frame in frames]
            check(
                "the turn still ends with a finished message, not a hang",
                "message_complete" in types or "message_failed" in types,
                types[-6:],
            )
            failed = [frame for frame in frames if frame.get("type") == "message_failed"]
            if failed:
                message = json.dumps(failed[0])
                check(
                    "if it stops with a failure, the reason is readable and names the budget",
                    "step" in message.lower(),
                    message[:300],
                )

            # Back to a generous budget: the loop runs on again, so the setting is
            # the thing that stopped it.
            bridge.put("/api/settings", {"values": {"agent.max_steps": 6}})
            frames = _endless_run(bridge, f"chat-steps-c-{int(time.time() * 1_000_000)}")
            check(
                "raising the budget lets the loop run further again",
                _tool_results(frames) > bounded,
                f"{_tool_results(frames)} vs {bounded}",
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
