#!/usr/bin/env python3
"""Boot the real bridge and drive it end to end.

This is the check every later bridge change should run. It starts the bridge the
way a user does (a real ``uvicorn`` process serving HTTP and the ``/ws`` chat
socket, no TestClient), registers a provider that points at a local fake
OpenAI-compatible server, and runs a full turn through the socket.

What is faked, and only this: the container sandbox (a unix socket that answers
the engine's ping, because a real podman socket is not available here) and the
provider (an HTTP server that streams one SSE answer). Everything between them
is the real bridge: the store, the router, the provider orchestrator, the
conversation runtime, the websocket protocol.

    /tmp/airaenv/bin/python src/bridge/tests/live_bridge.py

Exit code 0 means the bridge booted, served its REST routes, accepted the chat
socket and answered a turn. Set AIRA_LIVE_KEEP=1 to leave the data directory in
place for inspection.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parents[1]
ANSWER = "Hello from the live harness provider."
MODEL = "fake-model"
PROVIDER_ID = "fake-openai"


# --------------------------------------------------------------------- fake sandbox
class _EngineHandler(socketserver.StreamRequestHandler):
    """Answers the container engine's ping so the bridge can boot without podman."""

    def handle(self) -> None:
        line = self.rfile.readline()
        if not line:
            return
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
        self.wfile.flush()


class _EngineServer(socketserver.ThreadingUnixStreamServer):
    allow_reuse_address = True


# -------------------------------------------------------------------- fake provider
class _ProviderHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            _ProviderHandler.requests.append(json.loads(raw))
        except ValueError:
            _ProviderHandler.requests.append({})
        chunks = [
            'data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % ANSWER,
            "data: [DONE]\n\n",
        ]
        body = "".join(chunks).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - the models listing some adapters probe
        body = json.dumps({"data": [{"id": MODEL}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


# ------------------------------------------------------------------------- helpers
def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_for_bridge(base_url: str, token_path: Path, deadline: float) -> str:
    """Wait for /health, then read the bridge token it created for this data dir."""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as response:
                payload = json.loads(response.read().decode())
                if payload.get("status") == "ok":
                    return token_path.read_text(encoding="utf-8").strip()
        except (urllib.error.URLError, ValueError, OSError):
            pass
        time.sleep(0.2)
    raise RuntimeError("the bridge did not answer /health in time")


class _Checks:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, name: str, condition: bool, detail: str = "") -> None:
        print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""))
        if not condition:
            self.failures.append(name)


def main() -> int:
    check = _Checks()
    data_dir = Path(tempfile.mkdtemp(prefix="aira-live-"))
    engine_socket = str(data_dir / "engine.sock")
    engine = _EngineServer(engine_socket, _EngineHandler)
    threading.Thread(target=engine.serve_forever, daemon=True).start()

    provider_server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    threading.Thread(target=provider_server.serve_forever, daemon=True).start()
    provider_base = f"http://127.0.0.1:{provider_server.server_port}/v1"

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = {
        **os.environ,
        "AIRA_DATA_DIR": str(data_dir),
        "AIRA_SANDBOX_SOCKET": engine_socket,
        "AIRA_FAKE_PROVIDER_KEY": "test-key",
        "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
    }
    log_path = data_dir / "bridge.log"
    log = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "aira_backend:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(BRIDGE_DIR),
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        # The bug this harness exists for: the bridge must import from a source
        # checkout with no PYTHONPATH set, because every contract package it
        # needs lives in the tree next to it. The import opens a store, so it gets
        # a data directory of its own: sharing one with the boot child meant the
        # two could migrate the same database, and a child killed mid-migration
        # left the boot child a database it could not open.
        import_dir = Path(tempfile.mkdtemp(prefix="aira-import-"))
        try:
            bare = subprocess.run(
                [sys.executable, "-c", "import aira_backend; print('ok')"],
                cwd=str(BRIDGE_DIR),
                env={key: value for key, value in environment.items() if key != "PYTHONPATH"}
                | {"PYTHONPATH": "", "AIRA_DATA_DIR": str(import_dir)},
                capture_output=True,
                text=True,
                timeout=120,
            )
        finally:
            shutil.rmtree(import_dir, ignore_errors=True)
        check(
            "the bridge imports from the tree with no PYTHONPATH",
            bare.returncode == 0 and "ok" in bare.stdout,
            (bare.stderr or bare.stdout or "")[-400:],
        )

        try:
            token = _wait_for_bridge(base_url, data_dir / "bridge.token", time.time() + 90)
            check("the bridge boots and answers /health", bool(token))
        except Exception as error:  # noqa: BLE001 - reported, then the log is shown
            check("the bridge boots and answers /health", False, str(error))
            print(log_path.read_text(errors="replace")[-4000:])
            return 1

        headers = {"x-aira-bridge-token": token}

        def call(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
            data = json.dumps(body).encode() if body is not None else None
            request = urllib.request.Request(f"{base_url}{path}", data=data, headers={**headers, "Content-Type": "application/json"}, method=method)
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status, json.loads(response.read().decode() or "{}")
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode(errors="replace")

        status, payload = call("GET", "/api/capabilities")
        check("capability discovery is served", status == 200 and isinstance(payload, dict) and payload.get("backend") == "aira-artifact-bridge", str(payload)[:200])
        status, _ = call("GET", "/api/conversations")
        check("conversations are served", status == 200)

        # Capability discovery has to describe this box: the fake engine is a live
        # listener, so computer use is reported, and the sandbox field says why.
        status, payload = call("GET", "/api/capabilities")
        modules = payload.get("modules", {}) if isinstance(payload, dict) else {}
        sandbox = payload.get("sandbox", {}) if isinstance(payload, dict) else {}
        check(
            "capabilities report computer use only when a sandbox engine answers",
            status == 200 and modules.get("computer_use") is True and sandbox.get("available") is True
            and "reachable" in str(sandbox.get("reason") or ""),
            str(payload)[:300],
        )

        status, payload = call("PUT", f"/api/providers/{PROVIDER_ID}", {
            "provider_id": PROVIDER_ID,
            "display_name": "Live harness provider",
            "kind": "openai",
            "credential_reference": "env://AIRA_FAKE_PROVIDER_KEY",
            "models": [{"model_id": MODEL, "capabilities": ["chat"], "context_window": 8192}],
            "priority": 1,
            "enabled": True,
            "configuration": {"base_url": provider_base},
        })
        check("a provider can be registered over REST", status == 200, str(payload)[:300])

        status, payload = call("POST", "/api/conversations", {"title": "live harness"})
        chat_id = ""
        if status == 200 and isinstance(payload, dict):
            chat_id = str((payload.get("conversation") or {}).get("id") or "")
        check("a conversation can be created", bool(chat_id), str(payload)[:300])

        # The real socket: authenticate, then one turn.
        import asyncio

        import websockets

        async def turn() -> list[dict]:
            frames: list[dict] = []
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws", open_timeout=20) as socket_client:
                await socket_client.send(json.dumps({"type": "authenticate", "token": token}))
                await socket_client.send(json.dumps({"type": "message", "text": "hello there", "chat_id": chat_id}))
                deadline = time.time() + 60
                while time.time() < deadline:
                    try:
                        frame = json.loads(await asyncio.wait_for(socket_client.recv(), timeout=5))
                    except asyncio.TimeoutError:
                        continue
                    frames.append(frame)
                    if frame.get("type") == "message" and frame.get("final"):
                        break
                    if frame.get("type") in {"message_complete", "message_failed"}:
                        break
            return frames

        frames = asyncio.run(turn())
        final = next((frame for frame in frames if frame.get("type") == "message" and frame.get("final")), None)
        types = [str(frame.get("type")) for frame in frames]
        streamed = "".join(str(frame.get("content") or "") for frame in frames if frame.get("type") == "message_delta")
        check(
            "the chat socket streams the answer",
            ANSWER in streamed or (final is not None and ANSWER in str(final.get("content"))),
            f"frames={types} deltas={streamed[:200]!r}",
        )
        check("the provider was really called", any(ANSWER in json.dumps(request) or request.get("model") == MODEL for request in _ProviderHandler.requests), str(_ProviderHandler.requests)[:400])

        status, payload = call("GET", f"/api/conversations/{chat_id}/messages")
        messages = payload.get("messages", []) if isinstance(payload, dict) else []
        assistant = [item for item in messages if item.get("role") == "assistant"]
        check("the turn is stored", bool(assistant) and ANSWER in assistant[-1].get("content", ""), str(messages)[:400])
        check(
            "the answering model is recorded on the message",
            bool(assistant) and assistant[-1].get("model") == f"{PROVIDER_ID}/{MODEL}",
            str([(item.get("role"), item.get("model")) for item in messages]),
        )

        status, payload = call("GET", f"/api/conversations/{chat_id}/provider-status")
        check("provider status is served", status == 200, str(payload)[:200])
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()
        provider_server.shutdown()
        engine.shutdown()
        if os.environ.get("AIRA_LIVE_KEEP") == "1":
            print(f"data directory kept at {data_dir}")
        else:
            shutil.rmtree(data_dir, ignore_errors=True)

    print("\nRESULT:", "all checks passed" if not check.failures else f"{len(check.failures)} failed: {check.failures}")
    return 1 if check.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
