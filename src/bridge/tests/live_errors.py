#!/usr/bin/env python3
"""Live proof that a failure reaches the person as something they can act on.

A turn that fails has three ways to go wrong, and all three have happened in this
tree: the window is told nothing and sits waiting, the window is told something
that is not true, or the window is shown an internal string (a traceback, a
secret, an exception type) that means nothing to the person reading it.

So this suite fails a turn on purpose, four ways, and reads what the window
actually receives.

    python3 src/bridge/tests/live_errors.py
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

#: What a person must never be shown.
INTERNALS = ("Traceback", "AiraError", "StoreValidationError", "live-key", "env://")


def _conversation(bridge, title: str) -> str:
    status, payload = bridge.post("/api/conversations", {"title": title})
    return str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")


def _messages(bridge, chat_id: str) -> list[dict]:
    status, payload = bridge.get(f"/api/conversations/{chat_id}/messages")
    items = payload.get("messages") if isinstance(payload, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


def _turn(bridge, chat_id: str, text: str, extra: list[dict] | None = None) -> list[dict]:
    """One turn over its own socket, read until it ends or fails."""

    async def run() -> list[dict]:
        import websockets

        frames: list[dict] = []
        async with websockets.connect(f"ws://127.0.0.1:{bridge.port}/ws", open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": bridge.token}))
            for frame in extra or []:
                await client.send(json.dumps(frame))
            await client.send(json.dumps({"type": "message", "text": text, "chat_id": chat_id}))
            deadline = time.time() + 40
            while time.time() < deadline:
                try:
                    frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                except asyncio.TimeoutError:
                    continue
                frames.append(frame)
                if frame.get("type") in {"message_complete", "message_failed"}:
                    break
                if frame.get("type") == "error" and frame.get("chat_id") == chat_id:
                    break
        return frames

    return asyncio.run(run())


def _error_text(frames: list[dict]) -> str:
    return " ".join(
        str(frame.get("message") or (frame.get("error") or {}).get("message") or "")
        for frame in frames
        if frame.get("type") in {"error", "message_failed"}
    )


def _left_streaming(bridge, chat_id: str) -> bool:
    return any(str(item.get("status")) == "streaming" for item in _messages(bridge, chat_id))


def main() -> int:
    check = Checks()
    try:
        with boot(prefix="aira-live-errors-") as bridge:
            # --- nothing configured at all: the commonest first-run failure
            chat_id = _conversation(bridge, "No provider")
            check("a conversation exists to fail in", bool(chat_id), chat_id)
            frames = _turn(bridge, chat_id, "Hello?")
            text = _error_text(frames)
            check("a turn with no provider tells the window it failed", bool(text), str([f.get("type") for f in frames])[-200:])
            check(
                "the failure names the real problem instead of blaming capabilities",
                "provider" in text.lower() and "capabilit" not in text.lower(),
                text[:300],
            )
            check("a failed turn is not left streaming", not _left_streaming(bridge, chat_id), str([(m.get("role"), m.get("status")) for m in _messages(bridge, chat_id)])[:200])

            # --- a provider that rejects the credential
            bridge.register_provider()
            chat_id = _conversation(bridge, "Rejected")
            # The fake provider refuses every request from here on, the way a bad key does.
            bridge_process._ProviderHandler.status = 401
            frames = _turn(bridge, chat_id, "Hello?")
            text = _error_text(frames)
            check("a rejected provider tells the window it failed", bool(text), str([f.get("type") for f in frames])[-200:])
            check("a rejected provider is not left streaming", not _left_streaming(bridge, chat_id), str([(m.get("role"), m.get("status")) for m in _messages(bridge, chat_id)])[:200])

            # --- a provider whose address nothing answers on
            chat_id = _conversation(bridge, "Unreachable")
            bridge.put(
                "/api/providers/fake-openai",
                {
                    "provider_id": "fake-openai",
                    "display_name": "Unreachable",
                    "kind": "openai",
                    "credential_reference": "env://AIRA_FAKE_PROVIDER_KEY",
                    "models": [{"model_id": "fake-model", "capabilities": ["chat", "tools"], "context_window": 8192}],
                    "priority": 1,
                    "enabled": True,
                    "configuration": {"base_url": "http://127.0.0.1:1/v1"},
                },
            )
            frames = _turn(bridge, chat_id, "Hello?")
            text = _error_text(frames)
            check("an unreachable provider tells the window it failed", bool(text), str([f.get("type") for f in frames])[-200:])
            check("an unreachable provider is not left streaming", not _left_streaming(bridge, chat_id), str([(m.get("role"), m.get("status")) for m in _messages(bridge, chat_id)])[:200])

            # --- nothing the person sees may be an internal string
            seen = _error_text(frames)
            check(
                "no internal string reaches the person",
                not any(internal in seen for internal in INTERNALS),
                seen[:300],
            )

            # --- a bad frame from the window must not take the socket down
            bridge_process._ProviderHandler.status = 200
            bridge.register_provider()
            chat_id = _conversation(bridge, "Bad frame")
            frames = _turn(
                bridge,
                chat_id,
                "Still works?",
                extra=[{"type": "no_such_frame_type"}, {"type": "retry_message", "user_message_id": "not a valid id!"}],
            )
            check(
                "an unknown frame is ignored and the next turn still answers",
                any(frame.get("type") == "message_complete" for frame in frames),
                str([f.get("type") for f in frames])[-300:],
            )

            # --- an unknown REST route answers with a body, not an empty error
            status, payload = bridge.get("/api/no-such-route")
            body = payload if isinstance(payload, dict) else {}
            check(
                "an unknown route answers 404 with a message",
                status == 404 and bool(body.get("detail") or body.get("message")),
                f"{status} {str(payload)[:200]}",
            )
    except RuntimeError as error:
        return skip(str(error))
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
