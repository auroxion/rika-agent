#!/usr/bin/env python3
"""Boot the real bridge as a subprocess for a live suite.

The bridge is started the way a user starts it, a real `uvicorn` process serving
HTTP and the `/ws` chat socket, against a temporary data directory of its own.
Two edges are faked, and only these:

* the container sandbox, a unix socket that answers the engine's ping, because
  no podman socket is available on a build box;
* the provider, an HTTP server that streams one SSE answer.

Everything between them is the real bridge: the store, the router, the provider
orchestrator, the conversation runtime, the websocket protocol. A suite that
uses this module proves a change against the same code a user runs, and it can
assert on the store through the API afterwards.

    from bridge_process import Checks, boot, skip

    def main() -> int:
        check = Checks()
        try:
            with boot(prefix="aira-live-thing-") as bridge:
                status, payload = bridge.get("/api/thing")
                check("the route answers", status == 200, str(payload)[:200])
        except RuntimeError as error:
            return skip(str(error))
        return check.finish()

A suite exits 0 when every check passes, 1 on a failure, and 77 when the bridge
could not be started here, which `check.py` reports as a skip with the reason.
"""

from __future__ import annotations

import contextlib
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
SKIP_EXIT = 77
ANSWER = "Hello from the live harness provider."
MODEL = "fake-model"
PROVIDER_ID = "fake-openai"


# ------------------------------------------------------------------ fake sandbox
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


# ----------------------------------------------------------------- fake provider
class _ProviderHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []
    answer = ANSWER
    status = 200
    #: Seconds to hold each answer, so a suite can catch work in flight.
    delay = 0.0
    #: One tool call to emit before answering, as {"name": ..., "arguments": {...}}.
    #: A suite that needs the agent loop to run a real tool sets this, and the
    #: follow-up request that carries the tool result gets the plain answer.
    tool_call: dict | None = None
    #: How many tool calls in one run the fake keeps asking for. None means the
    #: long-standing behaviour: one call, then a plain answer once the tool result
    #: is in the request. A suite that proves a step budget sets a number.
    tool_calls_per_run: int | None = None

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            _ProviderHandler.requests.append(json.loads(raw))
        except ValueError:
            _ProviderHandler.requests.append({})
        body = _ProviderHandler.requests[-1] if _ProviderHandler.requests else {}
        tool_messages = sum(
            1
            for message in (body.get("messages") or ())
            if isinstance(message, dict) and message.get("role") == "tool"
        ) if isinstance(body, dict) else 0
        wanted_calls = _ProviderHandler.tool_calls_per_run
        wants_tool = (
            _ProviderHandler.tool_call is not None
            and isinstance(body, dict)
            and bool(body.get("tools"))
            and (tool_messages < wanted_calls if wanted_calls is not None else tool_messages == 0)
        )
        if _ProviderHandler.delay:
            time.sleep(_ProviderHandler.delay)
        if wants_tool:
            # Built with json.dumps rather than a format string: the previous
            # version hand-wrote the braces around the function object, emitted
            # `"function":{{"name": ...}}`, and every suite that asked for a tool
            # call got an unparseable frame, which the adapter skips. The run then
            # finished with an empty answer and no tool call, which reads like an
            # agent-loop bug and is really a broken fixture.
            call = _ProviderHandler.tool_call or {}
            first = {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_live_1",
                                    "type": "function",
                                    "function": {
                                        "name": str(call.get("name") or ""),
                                        "arguments": json.dumps(call.get("arguments") or {}),
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
            chunks = [
                f"data: {json.dumps(first)}\n\n",
                'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n',
                "data: [DONE]\n\n",
            ]
            encoded = "".join(chunks).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            return
        if _ProviderHandler.status != 200:
            body = json.dumps({"error": {"message": "the fake provider refused this request"}}).encode()
            self.send_response(_ProviderHandler.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        chunks = [
            'data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % _ProviderHandler.answer,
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


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Bridge:
    """A running bridge: its address, its token, and a JSON client for it."""

    def __init__(self, base_url: str, port: int, token: str, data_dir: Path, provider_base: str) -> None:
        self.base_url = base_url
        self.port = port
        self.token = token
        self.data_dir = data_dir
        self.provider_base = provider_base
        self.log_path = data_dir / "bridge.log"

    @property
    def headers(self) -> dict[str, str]:
        return {"x-aira-bridge-token": self.token}

    def call(self, method: str, path: str, body: object | None = None, timeout: int = 60) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={**self.headers, "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.loads(response.read().decode() or "{}")
        except urllib.error.HTTPError as error:
            raw = error.read().decode(errors="replace")
            try:
                return error.code, json.loads(raw or "{}")
            except ValueError:
                return error.code, raw

    def get(self, path: str, timeout: int = 60) -> tuple[int, object]:
        return self.call("GET", path, timeout=timeout)

    def post(self, path: str, body: object | None = None, timeout: int = 60) -> tuple[int, object]:
        return self.call("POST", path, body, timeout=timeout)

    def put(self, path: str, body: object | None = None, timeout: int = 60) -> tuple[int, object]:
        return self.call("PUT", path, body, timeout=timeout)

    def delete(self, path: str, timeout: int = 60) -> tuple[int, object]:
        return self.call("DELETE", path, timeout=timeout)

    def register_provider(self, provider_id: str = PROVIDER_ID) -> tuple[int, object]:
        """One OpenAI-compatible provider pointed at the fake, so a turn can finish."""
        return self.put(
            f"/api/providers/{provider_id}",
            {
                "provider_id": provider_id,
                "display_name": "Fake OpenAI",
                "kind": "openai",
                "credential_reference": "env://AIRA_FAKE_PROVIDER_KEY",
                "models": [
                    {
                        "model_id": MODEL,
                        # "tools" too: the agent loop asks for a model that can
                        # call tools, and without it every agentic run fails with
                        # "no enabled provider model supports the requested
                        # capabilities" before the tool is ever reached.
                        "capabilities": ["chat", "tools"],
                        "context_window": 8192,
                    }
                ],
                "priority": 1,
                "enabled": True,
                "configuration": {"base_url": self.provider_base},
            },
        )

    def socket_frames(self, sends: list[dict], stop: str = "message", timeout: float = 90) -> list[dict]:
        """Open the chat socket, send these frames, and collect frames until `stop`.

        A turn is only real if it goes through the socket a user's window opens,
        so the suites that need one use this rather than a REST shortcut.
        """
        import asyncio

        import websockets

        async def collect() -> list[dict]:
            frames: list[dict] = []
            async with websockets.connect(f"ws://127.0.0.1:{self.port}/ws", open_timeout=20) as client:
                await client.send(json.dumps({"type": "authenticate", "token": self.token}))
                for frame in sends:
                    await client.send(json.dumps(frame))
                deadline = time.time() + timeout
                while time.time() < deadline:
                    try:
                        frame = json.loads(await asyncio.wait_for(client.recv(), timeout=5))
                    except asyncio.TimeoutError:
                        continue
                    frames.append(frame)
                    kind = str(frame.get("type") or "")
                    if kind in {"message_complete", "message_failed", "background_queued"}:
                        break
                    if kind == stop and (stop != "message" or frame.get("final")):
                        break
            return frames

        return asyncio.run(collect())


def _wait_for_bridge(base_url: str, token_path: Path, deadline: float) -> str:
    """Wait for /health, then read the bridge token it created for this data dir."""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as response:
                payload = json.loads(response.read().decode())
                if payload.get("status") == "ok" and token_path.exists():
                    return token_path.read_text(encoding="utf-8").strip()
        except (urllib.error.URLError, ValueError, OSError):
            pass
        time.sleep(0.2)
    raise RuntimeError("the bridge did not answer /health in time")


@contextlib.contextmanager
def boot(
    prefix: str = "aira-live-",
    answer: str = ANSWER,
    provider_status: int = 200,
    provider_delay: float = 0.0,
    tool_call: dict | None = None,
):
    """Start the bridge on a free port with its own data directory.

    Raises RuntimeError when it cannot be started here, which a suite turns into
    a skip: a missing dependency or a taken port is not a product failure.
    """
    workdir = Path(tempfile.mkdtemp(prefix=prefix))
    engine_socket = str(workdir / "engine.sock")
    engine = None
    provider_server = None
    process = None
    log = None
    try:
        try:
            engine = _EngineServer(engine_socket, _EngineHandler)
        except OSError as error:
            raise RuntimeError(f"could not open a fake engine socket: {error}") from error
        threading.Thread(target=engine.serve_forever, daemon=True).start()

        _ProviderHandler.answer = answer
        _ProviderHandler.status = provider_status
        _ProviderHandler.delay = provider_delay
        _ProviderHandler.tool_call = tool_call
        _ProviderHandler.requests = []
        try:
            provider_server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
        except OSError as error:
            raise RuntimeError(f"could not start the fake provider: {error}") from error
        threading.Thread(target=provider_server.serve_forever, daemon=True).start()
        provider_base = f"http://127.0.0.1:{provider_server.server_port}/v1"

        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        data_dir = workdir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        environment = {
            **os.environ,
            "AIRA_DATA_DIR": str(data_dir),
            "AIRA_SANDBOX_SOCKET": engine_socket,
            "AIRA_FAKE_PROVIDER_KEY": "test-key",
        }
        log = (workdir / "bridge.log").open("wb")
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "aira_backend:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    os.environ.get("AIRA_LIVE_UVICORN_LEVEL", "info"),
                ],
                cwd=str(BRIDGE_DIR),
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        except OSError as error:
            raise RuntimeError(f"could not start the bridge: {error}") from error

        try:
            token = _wait_for_bridge(base_url, data_dir / "bridge.token", time.time() + 120)
        except RuntimeError:
            tail = ""
            if process.poll() is not None:
                log.close()
                tail = (workdir / "bridge.log").read_text(errors="replace")[-1500:]
            raise RuntimeError(f"the bridge did not boot{': ' + tail if tail else ''}") from None

        yield Bridge(base_url, port, token, data_dir, provider_base)
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
        if log is not None and not log.closed:
            log.close()
        for server in (provider_server, engine):
            if server is not None:
                server.shutdown()
                server.server_close()
        if os.environ.get("AIRA_LIVE_KEEP") == "1":
            print(f"data directory kept at {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)


# ----------------------------------------------------------------------- checks
class Checks:
    """The pass/fail tally every live suite prints and exits on."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, name: str, condition: bool, detail: str = "") -> None:
        print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""))
        if not condition:
            self.failures.append(name)

    def finish(self) -> int:
        print()
        if self.failures:
            print(f"RESULT: {len(self.failures)} failed: {self.failures}")
            return 1
        print("RESULT: all checks passed")
        return 0


def skip(reason: str) -> int:
    """Report that the suite could not run here, which check.py shows as a skip."""
    print(f"SKIP: {reason}")
    return SKIP_EXIT
