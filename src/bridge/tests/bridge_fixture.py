#!/usr/bin/env python3
"""The real bridge, seeded, on a fixed port, for the web panels to be checked against.

The web harnesses used to point at a hand-written stand-in bridge, so a panel
could pass against an imitation of the API rather than the API. This starts the
real bridge (`uvicorn aira_backend:app`), seeds it through its own REST routes
and the chat socket, and leaves it running on a known port with a known token.

    /tmp/airaenv/bin/python src/bridge/tests/bridge_fixture.py

It prints one JSON object when it is ready (and keeps printing nothing after
that), then serves until SIGINT/SIGTERM. Point a browser harness at it:

    base URL   http://127.0.0.1:8798
    token      the "token" field of the JSON this prints (header: x-aira-bridge-token)

Override with AIRA_FIXTURE_PORT and AIRA_FIXTURE_TOKEN. AIRA_FIXTURE_KEEP=1
keeps the seeded data directory so a failing panel run can be inspected.

Only two things are faked, both outside the bridge: the container engine socket
(nothing here can run podman) and the model provider (a local HTTP server that
answers deterministically, so a panel sees the same words every run).
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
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
DEFAULT_PORT = 8798
DEFAULT_TOKEN = "aira-fixture-token-8f4c2d9e6b1a7c3f5d0e9b2a4c6f8d1e3b5a7c9f"
PRIMARY = "fixture-primary"
SECONDARY = "fixture-secondary"
MODEL = "fixture-model"
SECOND_MODEL = "fixture-model-small"

#: Deterministic answers, keyed by nothing: the same text for every request, so a
#: panel's assertions are stable. The echo line carries the prompt so a test can
#: prove which message reached the provider.
ANSWER = "Fixture answer: the bridge answered this turn."


class _EngineHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        if not self.rfile.readline():
            return
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
        self.wfile.flush()


class _EngineServer(socketserver.ThreadingUnixStreamServer):
    allow_reuse_address = True


class _ProviderHandler(BaseHTTPRequestHandler):
    bodies: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            _ProviderHandler.bodies.append(json.loads(raw))
        except ValueError:
            _ProviderHandler.bodies.append({})
        if self.path.rstrip("/").endswith("/images/generations"):
            payload = json.dumps({"data": [{"b64_json": ""}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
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

    def do_GET(self) -> None:  # noqa: N802 - model listings some adapters probe
        body = json.dumps({"data": [{"id": MODEL}, {"id": SECOND_MODEL}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


class Bridge:
    """A thin client for the seeded bridge, used by the fixture itself."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url
        self.token = token

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"x-aira-bridge-token": self.token, "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode() or "{}")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(errors="replace")

    def must(self, method: str, path: str, body: dict | None = None) -> object:
        status, payload = self.call(method, path, body)
        if status != 200:
            raise RuntimeError(f"{method} {path} answered {status}: {str(payload)[:400]}")
        return payload


def _refuse_if_port_taken(port: int) -> None:
    """Stop before booting when the port already has a listener.

    Two fixtures on one port is never what anyone means: the second would fail
    deep inside uvicorn with "address already in use", or worse, a seed would run
    against the first fixture's store and report a duplicate skill. Both read like
    seed bugs. This says what is actually true and what to do about it.
    """
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            return
        except OSError:
            pass
    answering = ""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            payload = json.loads(response.read().decode())
            if payload.get("status") == "ok":
                answering = " It answers /health, so a bridge (probably another fixture) is already serving there."
    except (urllib.error.URLError, ValueError, OSError):
        answering = " Nothing answered /health, so the listener is some other process."
    print(json.dumps({
        "ready": False,
        "error": (
            f"port {port} is already in use.{answering} Stop that process, or start this fixture on "
            f"another port with AIRA_FIXTURE_PORT=<port>. Seeding into a running fixture is never intended."
        ),
    }, indent=2), flush=True)
    raise SystemExit(2)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_for_bridge(base_url: str, token_path: Path, deadline: float) -> None:
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as response:
                if json.loads(response.read().decode()).get("status") == "ok":
                    return
        except (urllib.error.URLError, ValueError, OSError):
            pass
        time.sleep(0.2)
    raise RuntimeError("the bridge did not answer /health in time")


def _turn(base_url: str, token: str, chat_id: str, text: str, *, retry: bool = False) -> dict:
    """Run one turn over the real chat socket; optionally retry it for a branch."""
    import websockets

    socket_url = f"ws://{base_url.split('//', 1)[1]}/ws"

    async def one_turn(client, payload: dict) -> dict:
        await client.send(json.dumps(payload))
        frames: list[dict] = []
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
            except asyncio.TimeoutError:
                continue
            frames.append(frame)
            if frame.get("type") in {"message_complete", "message_failed"}:
                break
            if frame.get("type") == "message" and frame.get("final"):
                break
        return {"frames": frames, "failed": any(f.get("type") == "message_failed" for f in frames)}

    async def run() -> dict:
        async with websockets.connect(socket_url, open_timeout=20) as client:
            await client.send(json.dumps({"type": "authenticate", "token": token}))
            first = await one_turn(client, {"type": "message", "text": text, "chat_id": chat_id})
            user_message_id = ""
            if retry:
                # The user message id comes from the store; the socket's retry
                # frame addresses the message, not the text.
                status, payload = Bridge(base_url, token).call("GET", f"/api/conversations/{chat_id}/messages")
                if status == 200:
                    user = [item for item in payload.get("messages", []) if item.get("role") == "user"]
                    if user:
                        user_message_id = str(user[-1].get("id") or "")
                if user_message_id:
                    # A second reply to the same message is a second branch.
                    second = await one_turn(client, {"type": "retry_message", "user_message_id": user_message_id})
                    first = {"frames": first["frames"] + second["frames"], "failed": first["failed"] or second["failed"]}
        return {**first, "user_message_id": user_message_id}

    return asyncio.run(run())


def seed(bridge: Bridge, provider_base: str, telegram_token_env: str) -> dict:
    """Seed everything a panel needs, through the bridge's own routes."""
    seeded: dict = {}

    # Setup is complete and there is a name, so no harness lands on the gate.
    bridge.must("POST", "/api/onboarding/complete", {"values": {"general.setup_complete": True}})
    bridge.must("PUT", "/api/customization", {"display_name": "Fixture User", "interests": ["invoices", "sorting"]})

    # Two providers, both pointed at the same deterministic fake.
    for provider_id, model_id, label, priority in (
        (PRIMARY, MODEL, "Fixture primary", 1),
        (SECONDARY, SECOND_MODEL, "Fixture secondary", 2),
    ):
        bridge.must("PUT", f"/api/providers/{provider_id}", {
            "provider_id": provider_id,
            "display_name": label,
            "kind": "openai",
            "credential_reference": "env://AIRA_FIXTURE_PROVIDER_KEY",
            "models": [{"model_id": model_id, "capabilities": ["chat"], "context_window": 8192}],
            "priority": priority,
            "enabled": True,
            "configuration": {"base_url": provider_base},
        })
    seeded["providers"] = [PRIMARY, SECONDARY]

    # A project with a chat in it.
    project = bridge.must("POST", "/api/projects", {"name": "Invoice pipeline", "instruction": "Sort invoices by due date."})
    project_id = project["project"]["id"]
    project_chat = bridge.must("POST", "/api/conversations", {"title": "Invoice sorting", "project_id": project_id})
    seeded["project_id"] = project_id
    seeded["project_chat_id"] = project_chat["conversation"]["id"]

    # A chat with two branches: one turn, then a retry of the same message.
    chat = bridge.must("POST", "/api/conversations", {"title": "Branching chat"})
    chat_id = chat["conversation"]["id"]
    turn = _turn(bridge.base_url, bridge.token, chat_id, "Sort these invoices by due date.", retry=True)
    if turn["failed"]:
        raise RuntimeError(f"the seeded turn failed: {json.dumps(turn['frames'])[:800]}")
    branches = bridge.must("GET", f"/api/conversations/{chat_id}/branches")
    replies = [item for item in branches.get("branches") or [] if item.get("role") == "assistant"]
    if len(replies) < 2:
        raise RuntimeError(f"the retry did not leave a second branch: {json.dumps(branches)[:600]}")
    # Leave the newest reply as the active branch, so a panel opens on a settled
    # state rather than on a conversation with nothing selected.
    bridge.must("POST", f"/api/conversations/{chat_id}/branches/select", {"message_id": replies[-1]["message_id"]})
    # The bridge titles a new chat from its first answer; a fixture wants the
    # title it was seeded with, so put it back after the turn.
    bridge.must("PUT", f"/api/conversations/{chat_id}", {"title": "Branching chat"})
    bridge.must("PUT", f"/api/conversations/{project_chat['conversation']['id']}", {"title": "Invoice sorting"})
    seeded["branch_chat_id"] = chat_id
    seeded["branch_count"] = len(branches.get("branches") or [])

    # A prompt preset, pinned to nothing.
    prompt = bridge.must("POST", "/api/prompts", {"name": "Release notes", "body": "Write release notes from the commits in this chat."})
    seeded["prompt_id"] = prompt["prompt"]["id"]

    # A skill, plus a second one activated in the branching chat.
    skill = bridge.must("POST", "/api/skills", {
        "trigger": "invoice-sorter",
        "name": "Invoice sorter",
        "description": "Sorts a pile of invoices by due date.",
        "prompt": "Read the invoices, sort them by due date, and say what is due first.",
        "format": "steps",
    })
    bridge.must("POST", "/api/skills", {
        "trigger": "test-writer",
        "name": "Test writer",
        "description": "Writes tests for the code in the chat.",
        "prompt": "Write focused tests for the code shown in this chat.",
        "format": "review",
    })
    bridge.must("POST", f"/api/skills/{chat_id}/activate", {"skill_id": skill["skill"]["id"]})
    seeded["skill_id"] = skill["skill"]["id"]

    # A bot, deliberately not enabled: enabling it starts a real Telegram poll
    # loop, which has no place in a local fixture.
    bot = bridge.must("POST", "/api/bots", {
        "name": "Fixture bot",
        "username": "aira_fixture_bot",
        "token_reference": f"env://{telegram_token_env}",
        "agent_name": "Aira",
        "instruction": "Answer briefly.",
        "owner_ids": [1],
        "enabled": False,
    })
    seeded["bot_id"] = bot["bot"]["id"]

    return seeded


def main() -> int:
    port = int(os.environ.get("AIRA_FIXTURE_PORT", DEFAULT_PORT))
    token = os.environ.get("AIRA_FIXTURE_TOKEN", DEFAULT_TOKEN)
    telegram_token_env = "AIRA_FIXTURE_BOT_TOKEN"
    os.environ.setdefault(telegram_token_env, "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw")

    _refuse_if_port_taken(port)

    data_dir = Path(tempfile.mkdtemp(prefix="aira-fixture-"))
    # User-scope skills live under $HOME/.config/aira-desktop, not in the data
    # directory, so the bridge gets its own home too: a fixture run must not
    # leave skills behind in the machine's real profile, and a second run must
    # not collide with the first run's leftovers.
    fixture_home = data_dir / "home"
    fixture_home.mkdir()
    token_path = data_dir / "bridge.token"
    token_path.write_text(token + "\n", encoding="ascii")
    token_path.chmod(0o600)

    engine_socket = str(data_dir / "engine.sock")
    engine = _EngineServer(engine_socket, _EngineHandler)
    threading.Thread(target=engine.serve_forever, daemon=True).start()

    provider_server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    threading.Thread(target=provider_server.serve_forever, daemon=True).start()
    provider_base = f"http://127.0.0.1:{provider_server.server_port}/v1"

    base_url = f"http://127.0.0.1:{port}"
    environment = {
        **os.environ,
        "AIRA_DATA_DIR": str(data_dir),
        "HOME": str(fixture_home),
        "AIRA_SANDBOX_SOCKET": engine_socket,
        "AIRA_FIXTURE_PROVIDER_KEY": "fixture-key",
        telegram_token_env: os.environ[telegram_token_env],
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

    stopping = threading.Event()

    def _stop(*_: object) -> None:
        stopping.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        _wait_for_bridge(base_url, token_path, time.time() + 90)
        bridge = Bridge(base_url, token)
        seeded = seed(bridge, provider_base, telegram_token_env)
        print(json.dumps({
            "ready": True,
            "base_url": base_url,
            "token": token,
            "token_header": "x-aira-bridge-token",
            "socket": f"ws://127.0.0.1:{port}/ws",
            "data_dir": str(data_dir),
            "log": str(log_path),
            "seed": seeded,
            "faked": {
                "provider": f"local OpenAI-compatible server at {provider_base} answering {ANSWER!r}",
                "sandbox": f"a unix socket at {engine_socket} that answers the engine ping; no containers run",
            },
        }, indent=2), flush=True)
        while not stopping.wait(0.5):
            if process.poll() is not None:
                print(json.dumps({"ready": False, "error": "the bridge exited", "log": log_path.read_text(errors="replace")[-4000:]}), flush=True)
                return 1
        return 0
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()
        provider_server.shutdown()
        engine.shutdown()
        if os.environ.get("AIRA_FIXTURE_KEEP") != "1":
            shutil.rmtree(data_dir, ignore_errors=True)
        else:
            print(json.dumps({"data_dir": str(data_dir)}), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
