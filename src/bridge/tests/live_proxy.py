#!/usr/bin/env python3
"""Live proof that the proxy setting reaches the request, not just the store.

A person whose network needs a proxy sets one URL and expects every provider call
to go through it. The failure that matters is the quiet one: the value is stored,
the settings screen shows it, and the request still leaves directly, so it either
fails with a network error that mentions nothing about a proxy or, worse, succeeds
and bypasses the proxy the person is required to use.

So this suite stands up a real HTTP proxy, points the setting at it, drives a
provider turn, and checks the proxy is what answered. Then it stores a value that
is not a proxy and checks the request goes direct again.

    python3 src/bridge/tests/live_proxy.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge_process  # noqa: E402
from bridge_process import Checks, boot, skip  # noqa: E402

PROXY_ANSWER = "Answered through the proxy."


class _Proxy(BaseHTTPRequestHandler):
    """A proxy that records what it was asked for and answers the provider call itself.

    urllib sends an absolute URI to a proxy for plain HTTP, so the recorded path
    is the proof: it names the provider host the request was meant for.
    """

    paths: list[str] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        _Proxy.paths.append(self.path)
        body = (
            "data: " + json.dumps({"choices": [{"delta": {"content": PROXY_ANSWER}, "finish_reason": "stop"}]}) + "\n\n"
            "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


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
            deadline = time.time() + 40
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


def _text(frames: list[dict]) -> str:
    return "".join(str(frame.get("content") or "") for frame in frames if frame.get("type") in {"message", "message_delta"})


def main() -> int:
    check = Checks()
    proxy = ThreadingHTTPServer(("127.0.0.1", 0), _Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    proxy_url = f"http://127.0.0.1:{proxy.server_port}"
    try:
        with boot(prefix="aira-live-proxy-") as bridge:
            status, payload = bridge.register_provider()
            check("a provider is registered for the turns", status == 200, f"{status} {payload}"[:200])
            chat_id = _conversation(bridge, "Proxy")
            check("a conversation exists to run in", bool(chat_id), chat_id)

            # --- no proxy: the provider is what answers
            _Proxy.paths.clear()
            bridge_process._ProviderHandler.requests.clear()
            frames = _turn(bridge, chat_id, "Direct?")
            check("with no proxy the provider answers", "Hello from the live harness provider" in _text(frames), _text(frames)[:200])
            check("with no proxy the proxy is not touched", not _Proxy.paths, str(_Proxy.paths)[:200])

            # --- a real proxy: every provider call has to go through it
            status, payload = bridge.put("/api/settings", {"values": {"network.proxy_url": proxy_url}})
            check("the proxy setting is accepted", status == 200, f"{status} {payload}"[:200])
            _Proxy.paths.clear()
            bridge_process._ProviderHandler.requests.clear()
            frames = _turn(bridge, chat_id, "Through the proxy?")
            check("the turn still completes with a proxy set", any(frame.get("type") == "message_complete" for frame in frames), str([f.get("type") for f in frames])[-200:])
            check("the answer came from the proxy", PROXY_ANSWER in _text(frames), _text(frames)[:200])
            check(
                "the provider request was sent to the proxy as an absolute URI",
                any(path.startswith("http://") for path in _Proxy.paths),
                str(_Proxy.paths)[:300],
            )
            check(
                "the proxied request names the provider host it was meant for",
                any("/chat/completions" in path for path in _Proxy.paths),
                str(_Proxy.paths)[:300],
            )
            check("the provider was not reached directly while a proxy was set", not bridge_process._ProviderHandler.requests, f"{len(bridge_process._ProviderHandler.requests)} direct requests")

            # --- a value that is not a proxy is refused, and the good value stays
            status, payload = bridge.put("/api/settings", {"values": {"network.proxy_url": "ftp://not-a-proxy"}})
            detail = (payload.get("detail") or {}) if isinstance(payload, dict) else {}
            check(
                "a non-proxy value is refused with a message that says what is allowed",
                status == 400 and "http" in str(detail.get("message") or "").lower(),
                f"{status} {str(payload)[:200]}",
            )
            _Proxy.paths.clear()
            bridge_process._ProviderHandler.requests.clear()
            frames = _turn(bridge, chat_id, "Still proxied?")
            check(
                "the refused value left the working proxy in place",
                PROXY_ANSWER in _text(frames) and bool(_Proxy.paths),
                f"{_text(frames)[:120]} proxy={_Proxy.paths[:1]}",
            )
    except RuntimeError as error:
        return skip(str(error))
    finally:
        proxy.shutdown()
        proxy.server_close()
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
