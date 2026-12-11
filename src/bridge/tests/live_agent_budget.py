#!/usr/bin/env python3
"""Live proof that the tool output budget actually bounds what the model reads.

A tool can return far more than a context window holds, and the budget exists so
one chatty tool cannot crowd out the conversation. A budget that is stored and
never applied is invisible until the day a tool floods the context, so this suite
sets a small budget, runs a real tool that returns more than it, and reads the
tool message the provider was sent.

    python3 src/bridge/tests/live_agent_budget.py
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

BUDGET = 256


def _conversation(bridge) -> str:
    return f"chat-budget-{int(time.time() * 1_000_000)}"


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


def _tool_messages(bridge) -> list[str]:
    """Every tool message the provider was sent, oldest first."""
    seen: list[str] = []
    for body in bridge_process._ProviderHandler.requests:
        for message in (body.get("messages") or []) if isinstance(body, dict) else []:
            if isinstance(message, dict) and message.get("role") == "tool":
                content = message.get("content")
                if isinstance(content, str):
                    seen.append(content)
    return seen


def _call_skill_list(bridge, chat_id: str) -> tuple[list[dict], list[str]]:
    bridge_process._ProviderHandler.requests.clear()
    bridge_process._ProviderHandler.tool_call = {"name": "skill_list", "arguments": {}}
    try:
        frames = _turn(bridge, chat_id, "/agent list the local skills")
    finally:
        bridge_process._ProviderHandler.tool_call = None
    return frames, _tool_messages(bridge)


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-budget-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])

            # Default budget: a skill list is short enough to arrive whole.
            frames, full = _call_skill_list(bridge, _conversation(bridge))
            check("the agent turn ran a real tool", bool(full), [frame.get("type") for frame in frames][-6:])
            whole = full[-1] if full else ""
            check("the tool output arrived with content", len(whole) > BUDGET, f"{len(whole)} chars: {whole[:120]}")

            # Small budget: the same call has to be bounded before the model sees it.
            status, payload = bridge.put("/api/settings", {"values": {"agent.max_tool_output_chars": BUDGET}})
            check("a small tool output budget can be saved", status == 200, f"{status} {str(payload)[:200]}")
            frames, bounded = _call_skill_list(bridge, _conversation(bridge))
            check("the agent turn ran with the small budget", bool(bounded), [frame.get("type") for frame in frames][-6:])
            trimmed = bounded[-1] if bounded else ""
            check(
                "the model is sent no more tool output than the budget allows",
                len(trimmed) <= BUDGET + 200,
                f"{len(trimmed)} chars for a budget of {BUDGET}: {trimmed[-120:]}",
            )
            check(
                "the bounded output keeps the beginning of the real answer",
                bool(trimmed) and trimmed[:40] == whole[:40],
                f"bounded={trimmed[:80]!r} whole={whole[:80]!r}",
            )
            check(
                "the bounded output is not the same as the unbounded one",
                trimmed != whole,
                f"{len(trimmed)} vs {len(whole)} chars",
            )

            # Raising it again restores the full output, so the bound is a setting
            # and not a one-way truncation.
            bridge.put("/api/settings", {"values": {"agent.max_tool_output_chars": 40_000}})
            _frames, restored = _call_skill_list(bridge, _conversation(bridge))
            check(
                "raising the budget restores the whole tool output",
                bool(restored) and len(restored[-1]) == len(whole),
                f"{len(restored[-1]) if restored else 0} vs {len(whole)} chars",
            )

            # The settings console refuses a budget the loop cannot honour.
            status, _payload = bridge.put("/api/settings", {"values": {"agent.max_tool_output_chars": 10}})
            check("a budget below the loop's minimum is refused", status == 400, str(status))
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
