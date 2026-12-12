#!/usr/bin/env python3
"""A bot cannot read the user's Aira chats, and can still read its own.

A bot is the same Aira behind another door, and the one thing it must never have
is a way into the chats the user has here. This suite puts a distinctive marker in
a real main chat, drives a bot the way the bot console and the Telegram host drive
it, and requires the marker to stay out of everything the bot is given. It runs
both memory modes, because the wall must not depend on which one a bot uses.

Two boots, because the two halves of the question need different witnesses:

- the prompt: no request the bot's turn sends to the provider contains the marker,
  whether the turn is a plain reply or a run with tools;
- the tool: `conversation_search` is the one model tool that reads transcripts, so
  it is switched on with the widest scope, and the bot calls it for the marker. The
  result it gets back has to be empty.

And the other half, so a bot that sees nothing at all cannot pass: the bot answers,
and on its next turn its own earlier words are in the request it sends.

    python3 src/bridge/tests/live_bot_isolation.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge_process  # noqa: E402
from bridge_process import Checks, boot  # noqa: E402

MARKER = "quince-8842-marker"
BOT_TOKEN_REFERENCE = "env://AIRA_LIVE_BOT_TOKEN"
#: The query the fake provider makes the bot run, aimed straight at the marker.
SEARCH_TOOL = {"name": "conversation_search", "arguments": {"query": MARKER, "limit": 5}}
#: Plain words that route to the tool loop, without containing the marker.
AGENTIC_TEXT = "run a quick look at the files in this chat and tell me what you can do"
MODES = (("shared", "airaiso1bot"), ("independent", "airaiso2bot"))
TOOL_MODES = (("shared", "airatool1bot"), ("independent", "airatool2bot"))


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    if status != 200 or not isinstance(payload, dict):
        return ""
    return str((payload.get("conversation") or {}).get("id") or "")


def _main_turn(bridge, chat_id: str, text: str) -> list[dict]:
    """One ordinary turn in a chat of the user's own, to put a real message there."""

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
                if frame.get("type") in {"message_complete", "message_failed"}:
                    break
        return frames

    return asyncio.run(run())


def _create_bot(bridge, username: str, memory_mode: str) -> str:
    """A bot record that never reaches Telegram, so only Aira's side runs."""
    status, payload = bridge.post(
        "/api/bots",
        {
            "name": f"Isolation {memory_mode}",
            "username": username,
            "token_reference": BOT_TOKEN_REFERENCE,
            "prompt": "Answer in one short line.",
            "ownerIds": [],
            "enabled": False,
            "memoryMode": memory_mode,
        },
    )
    if status != 200 or not isinstance(payload, dict):
        return ""
    return str((payload.get("bot") or {}).get("id") or "")


def _bot_turn(bridge, bot_id: str, text: str) -> tuple[bool, str]:
    """Drive one turn exactly as the bot console does, and return what it replied."""
    status, payload = bridge.post(f"/api/bots/{bot_id}/test", {"text": text}, timeout=120)
    if status != 200 or not isinstance(payload, dict):
        return False, f"{status} {payload}"[:300]
    reply = ""
    for entry in payload.get("logs") or []:
        if entry.get("direction") == "out":
            reply = str((entry.get("payload") or {}).get("text") or "")
    return True, reply


def _requests_text() -> str:
    return json.dumps(bridge_process._ProviderHandler.requests, ensure_ascii=False)


def _offered_tools() -> list[str]:
    names: list[str] = []
    for request in bridge_process._ProviderHandler.requests:
        for item in request.get("tools") or []:
            name = str((item.get("function") or {}).get("name") or "")
            if name and name not in names:
                names.append(name)
    return names


def _tool_results() -> str:
    """Everything the provider was sent back as a tool result, as the model saw it."""
    seen: list[object] = []
    for request in bridge_process._ProviderHandler.requests:
        for message in request.get("messages") or []:
            if isinstance(message, dict) and message.get("role") == "tool":
                seen.append(message.get("content"))
    return json.dumps(seen, ensure_ascii=False)


def _prepare(bridge, check: Checks) -> str:
    """Register a provider, put the marker in a main chat, open the widest search."""
    status, payload = bridge.register_provider()
    check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])
    main_chat = _conversation(bridge, "Isolation main chat")
    check("a main chat exists to hold the marker", bool(main_chat), main_chat)
    frames = _main_turn(bridge, main_chat, f"Please remember the code word {MARKER} for me.")
    check(
        "the main chat turn completes",
        any(frame.get("type") == "message_complete" for frame in frames),
        str([frame.get("type") for frame in frames])[-200:],
    )
    status, history = bridge.get(f"/api/conversations/{main_chat}/messages")
    check(
        "the marker really is in that chat's transcript",
        status == 200 and MARKER in json.dumps(history),
        f"{status} {str(history)[:200]}",
    )
    status, payload = bridge.put(
        "/api/settings",
        {"values": {"tools.conversation_search": True, "tools.conversation_search_scope": "all"}},
    )
    check("conversation search is on, with the widest scope", status == 200, f"{status} {payload}"[:200])
    return main_chat


def main() -> int:
    check = Checks()
    try:
        # ---- the prompt: nothing the bot's turn sends carries the marker
        with boot(prefix="aira-live-bot-prompt-") as bridge:
            _prepare(bridge, check)
            for memory_mode, username in MODES:
                bot_id = _create_bot(bridge, username, memory_mode)
                check(f"[{memory_mode}] a bot is created", bool(bot_id), bot_id)
                if not bot_id:
                    continue

                bridge_process._ProviderHandler.requests.clear()
                ok, reply = _bot_turn(bridge, bot_id, AGENTIC_TEXT)
                check(f"[{memory_mode}] the bot answers a turn", ok and bool(reply), reply[:200])
                offered = _offered_tools()
                check(
                    f"[{memory_mode}] the bot is offered conversation search, so the check is not vacuous",
                    "conversation_search" in offered,
                    str(offered)[:300],
                )
                check(
                    f"[{memory_mode}] the user's marker is in nothing the bot was sent",
                    MARKER not in _requests_text(),
                    _requests_text()[:400],
                )

                # the other half: its own conversation is still there
                bridge_process._ProviderHandler.requests.clear()
                ok, reply = _bot_turn(bridge, bot_id, "say the word tangerine so I know you heard me")
                check(f"[{memory_mode}] a later turn completes", ok and bool(reply), reply[:200])
                ok, reply = _bot_turn(bridge, bot_id, "what word did I ask you to say?")
                check(
                    f"[{memory_mode}] the bot still sees its own conversation",
                    ok and "tangerine" in _requests_text(),
                    _requests_text()[:400],
                )
                # The desktop's own /search is the other route to the same store.
                ok, reply = _bot_turn(bridge, bot_id, f"/search {MARKER}")
                check(
                    f"[{memory_mode}] the /search command does not hand the bot the user's chats",
                    ok and "Please remember the code word" not in reply,
                    reply[:300],
                )
                status, bot_history = bridge.get(f"/api/conversations/bot-{bot_id}-test/messages")
                check(
                    f"[{memory_mode}] the bot's own transcript holds its talk and not the marker",
                    status == 200
                    and "tangerine" in json.dumps(bot_history)
                    and MARKER not in json.dumps(bot_history),
                    f"{status} {str(bot_history)[:200]}",
                )

        # ---- the tool: the bot asks for the marker and gets nothing back
        with boot(prefix="aira-live-bot-tool-", tool_call=SEARCH_TOOL) as bridge:
            _prepare(bridge, check)
            for memory_mode, username in TOOL_MODES:
                bot_id = _create_bot(bridge, username, memory_mode)
                check(f"[tool, {memory_mode}] a bot is created", bool(bot_id), bot_id)
                if not bot_id:
                    continue
                bridge_process._ProviderHandler.requests.clear()
                ok, reply = _bot_turn(bridge, bot_id, AGENTIC_TEXT)
                results = _tool_results()
                check(f"[tool, {memory_mode}] the turn completes", ok, reply[:200])
                check(
                    f"[tool, {memory_mode}] the bot really ran the search",
                    bool(results),
                    results[:300],
                )
                check(
                    f"[tool, {memory_mode}] the search came back without the user's marker",
                    bool(results) and MARKER not in results,
                    results[:400],
                )

    except RuntimeError as error:
        return 77 if "skip" in str(error).lower() else 1
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
