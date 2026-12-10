"""Threaded, typed local transport for the Aira artifact bridge."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Protocol

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

try:
    import websockets
except ImportError as error:  # pragma: no cover - startup diagnostic path
    raise RuntimeError("Aira GTK requires the Python websockets package.") from error


Json = dict[str, Any]
Success = Callable[[Any], None]
Failure = Callable[[str], None]
FrameHandler = Callable[[Json], None]
_LOG = logging.getLogger("aira.bridge")


class BridgeTransport(Protocol):
    """Frontend-facing transport contract, independent of backend implementation.

    A replacement frontend backend only needs to implement this small async
    callback/stream interface; GTK widgets do not own HTTP or websocket details.
    """

    def connect(self, chat_id: str, on_frame: FrameHandler, on_error: Failure, on_connected: Callable[[], None] | None = None) -> None: ...
    def send(self, frame: Json) -> bool: ...
    def close(self) -> None: ...
    def get_async(self, path: str, success: Success, failure: Failure) -> None: ...
    def post_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None: ...
    def put_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None: ...


def _debug_enabled() -> bool:
    return os.environ.get("AIRA_DEBUG", "").strip().casefold() in {"1", "true", "yes"}


def _debug(message: str, *args: Any) -> None:
    if _debug_enabled():
        _LOG.debug(message, *args)


def _frame_debug_summary(frame: Json) -> dict[str, Any]:
    """Project a WebSocket frame for terminal diagnostics without content leakage."""
    allowed = ("type", "chat_id", "run_id", "user_message_id", "cursor", "is_live")
    summary = {key: frame[key] for key in allowed if key in frame}
    error = frame.get("error")
    if isinstance(error, dict):
        summary["error_code"] = error.get("code", "unknown")
        summary["retryable"] = bool(error.get("retryable"))
    return summary


@dataclass(slots=True)
class BridgeUnavailable(RuntimeError):
    """Safe local bridge failure with operation metadata, never request contents."""

    message: str
    method: str | None = None
    route_category: str | None = None
    status_code: int | None = None
    error_code: str | None = None

    def __str__(self) -> str:
        return self.message


def _route_category(path: str) -> str:
    """Classify local bridge paths without logging user identifiers or payload values."""
    if path == "/health":
        return "health"
    segment = path.strip("/").split("/", maxsplit=1)[0]
    return segment or "root"


def _redact(text: str) -> str:
    """Keep endpoint failures useful without relaying a possible secret."""
    lower = text.lower()
    if any(marker in lower for marker in ("authorization", "api_key", "api-key", "bearer ", "password", "secret", "token=")):
        return "The local bridge rejected a protected value. Inspect the redacted debug log for details."
    return text[:800]


def create_bridge() -> "BridgeClient | Any":
    """Return the transport the frontend should use.

    ``aira --demo`` runs the whole interface on the in-RAM demo backend instead
    of the local bridge, so no process, provider or file is involved.
    """
    from .demo import create_demo_bridge, demo_requested

    if demo_requested():
        return create_demo_bridge()
    return BridgeClient()


class BridgeClient:
    """Local-only HTTP and WebSocket client; all widget callbacks run on GTK's main loop."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self._api_root = f"http://{host}:{port}/api"
        self._health_url = f"http://{host}:{port}/health"
        self._websocket_url = f"ws://{host}:{port}/ws"
        data_dir = Path(os.environ.get("AIRA_DATA_DIR", Path.home() / ".local/share/io.github.aira-desktop")).expanduser()
        self._bridge_token_path = data_dir / "bridge.token"
        self._bridge_token: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._socket: Any | None = None
        self._thread: threading.Thread | None = None
        self._connected = threading.Event()
        self._closed = threading.Event()
        self._frame_handler: FrameHandler | None = None
        self._error_handler: Failure | None = None
        self._connected_handler: Callable[[], None] | None = None
        self._generation = 0

    @staticmethod
    def _main(callback: Callable[..., Any], *args: Any) -> None:
        GLib.idle_add(callback, *args)

    @staticmethod
    def _decode(response: Any) -> Any:
        raw = response.read().decode("utf-8")
        return json.loads(raw) if raw else {}

    def _read_bridge_token(self) -> str:
        if self._bridge_token is not None:
            return self._bridge_token
        descriptor = -1
        try:
            descriptor = os.open(self._bridge_token_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                raise BridgeUnavailable("The local bridge authentication file has unsafe permissions.")
            if hasattr(os, "getuid") and info.st_uid != os.getuid():
                raise BridgeUnavailable("The local bridge authentication file has an unexpected owner.")
            with os.fdopen(descriptor, "r", encoding="ascii") as source:
                descriptor = -1
                token = source.read(512).strip()
        except (OSError, UnicodeError) as error:
            raise BridgeUnavailable("The local bridge authentication file is unavailable or invalid.") from error
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        if len(token) < 40 or not token.isascii():
            raise BridgeUnavailable("The local bridge authentication file is invalid.")
        self._bridge_token = token
        return token

    def _request(self, method: str, path: str, payload: Json | None = None, timeout: float = 8.0) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if path != "/health":
            headers["X-Aira-Bridge-Token"] = self._read_bridge_token()
        if data is not None:
            headers["Content-Type"] = "application/json"
        # Free-text queries land in the query string, and a space in a URL makes
        # urllib raise InvalidURL inside the worker thread, where nobody sees it.
        # Encode the path here so every caller can pass raw user text.
        safe_path = urllib.parse.quote(path, safe="/?&=:%+~[]@!$'()*,;-")
        url = self._health_url if path == "/health" else f"{self._api_root}{safe_path}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        _debug("bridge_http_dispatch method=%s path=%s payload_keys=%s", method, path, sorted(payload) if isinstance(payload, dict) else [])
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # localhost-only constant root
                result = self._decode(response)
                _debug("bridge_http_success method=%s path=%s response_keys=%s", method, path, sorted(result) if isinstance(result, dict) else [])
                return result
        except urllib.error.HTTPError as error:
            category = _route_category(path)
            public_message = f"Local bridge request failed ({error.code})."
            public_code: str | None = None
            try:
                body = self._decode(error)
                detail = body.get("detail") if isinstance(body, dict) else None
                if isinstance(detail, dict):
                    public_message = str(detail.get("message") or "The local bridge rejected the request.")
                    raw_code = detail.get("code")
                    public_code = str(raw_code)[:80] if isinstance(raw_code, str) else None
            except (ValueError, UnicodeDecodeError):
                pass
            failure = BridgeUnavailable(
                _redact(public_message),
                method=method,
                route_category=category,
                status_code=error.code,
                error_code=public_code,
            )
            _debug(
                "bridge_http_rejected method=%s route_category=%s status=%s error_code=%s",
                method,
                category,
                error.code,
                public_code or "unknown",
            )
            raise failure from error
        except urllib.error.URLError as error:
            raise BridgeUnavailable(
                _redact(f"Local Aira bridge is unavailable: {error.reason}"),
                method=method,
                route_category=_route_category(path),
            ) from error

    def call_async(self, method: str, path: str, payload: Json | None, success: Success, failure: Failure) -> None:
        def worker() -> None:
            try:
                result = self._request(method, path, payload)
            except (BridgeUnavailable, OSError, ValueError) as error:
                if isinstance(error, BridgeUnavailable):
                    _debug(
                        "bridge_http_failure method=%s route_category=%s status=%s error_code=%s message=%s",
                        error.method or method,
                        error.route_category or _route_category(path),
                        error.status_code if error.status_code is not None else "unavailable",
                        error.error_code or "unknown",
                        _redact(str(error)),
                    )
                else:
                    _debug("bridge_http_failure method=%s route_category=%s error=%s", method, _route_category(path), _redact(str(error)))
                self._main(failure, _redact(str(error)))
            else:
                self._main(success, result)

        threading.Thread(target=worker, name=f"aira-http-{method.lower()}", daemon=True).start()

    def health_async(self, success: Success, failure: Failure) -> None:
        self.call_async("GET", "/health", None, success, failure)

    def get_async(self, path: str, success: Success, failure: Failure) -> None:
        self.call_async("GET", path, None, success, failure)

    def post_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None:
        self.call_async("POST", path, payload, success, failure)

    def put_async(self, path: str, payload: Json, success: Success, failure: Failure) -> None:
        self.call_async("PUT", path, payload, success, failure)

    def delete_async(self, path: str, success: Success, failure: Failure) -> None:
        self.call_async("DELETE", path, None, success, failure)

    def connect(
        self,
        chat_id: str,
        frame_handler: FrameHandler,
        error_handler: Failure,
        connected_handler: Callable[[], None] | None = None,
    ) -> None:
        self.close()
        self._generation += 1
        generation = self._generation
        self._frame_handler = frame_handler
        self._error_handler = error_handler
        self._connected_handler = connected_handler
        self._connected.clear()
        self._closed.clear()
        self._thread = threading.Thread(target=self._run_socket, args=(generation, chat_id), name="aira-bridge-websocket", daemon=True)
        self._thread.start()

    def _run_socket(self, generation: int, chat_id: str) -> None:
        asyncio.run(self._socket_main(generation, chat_id))

    async def _socket_main(self, generation: int | str, chat_id: str | None = None) -> None:
        # Preserve the direct test/debug entry while normal connections pass an explicit generation.
        if chat_id is None:
            chat_id = str(generation)
            generation = self._generation
        self._loop = asyncio.get_running_loop()
        try:
            async with websockets.connect(self._websocket_url, open_timeout=8, close_timeout=2) as socket:
                if generation != self._generation or self._closed.is_set():
                    return
                self._socket = socket
                await socket.send(json.dumps({"type": "authenticate", "token": self._read_bridge_token()}))
                await socket.send(json.dumps({"type": "timeline_projection", "cursor": 0, "chat_id": chat_id}))
                self._connected.set()
                _debug("bridge_websocket_connected chat_id=%s", chat_id)
                if self._connected_handler is not None:
                    self._main(self._connected_handler)
                async for raw in socket:
                    if self._closed.is_set() or generation != self._generation:
                        break
                    try:
                        frame = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if generation == self._generation and isinstance(frame, dict) and self._frame_handler is not None:
                        _debug("bridge_agent_event=%s", _frame_debug_summary(frame))
                        self._main(self._frame_handler, frame)
        except Exception as error:  # websocket provider errors are always delivered through the redactor
            if generation == self._generation and not self._closed.is_set() and self._error_handler is not None:
                message = _redact(f"Local bridge WebSocket disconnected: {error}")
                _debug("bridge_websocket_failure chat_id=%s error=%s", chat_id, message)
                self._main(self._error_handler, message)
        finally:
            if generation == self._generation:
                self._connected.clear()
                self._socket = None
                self._loop = None

    def send(self, frame: Json) -> bool:
        socket = self._socket
        loop = self._loop
        if socket is None or loop is None or not self._connected.is_set():
            _debug("bridge_websocket_send_rejected frame_type=%s", frame.get("type"))
            return False
        _debug("bridge_websocket_send frame_type=%s chat_id=%s keys=%s", frame.get("type"), frame.get("chat_id"), sorted(frame))
        future = asyncio.run_coroutine_threadsafe(socket.send(json.dumps(frame)), loop)
        try:
            future.result(timeout=2)
            return True
        except Exception as error:
            _debug("bridge_websocket_send_failed frame_type=%s error=%s", frame.get("type"), _redact(str(error)))
            return False

    def close(self) -> None:
        self._generation += 1
        self._closed.set()
        socket = self._socket
        loop = self._loop
        if socket is not None and loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(socket.close(), loop).result(timeout=2)
            except Exception as error:
                _LOG.debug("socket close failed: %s", error)
        self._connected.clear()
