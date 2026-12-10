"""A JSON-RPC 2.0 client over a stdio MCP server subprocess.

Implements the subset of the Model Context Protocol that Aira needs:
``initialize`` handshake, ``tools/list`` discovery, and ``tools/call``
invocation. Frames are newline-delimited JSON (the wire framing used by
stdio MCP servers). The child process always runs as an argv vector —
never through a shell — and is terminated deterministically on stop().
"""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import threading
import time
from collections.abc import Mapping
from typing import Any

from .models import JsonRpcError

_MCP_PROTOCOL_VERSION = "2025-06-18"
_CLIENT_INFO = {"name": "aira-desktop", "version": "0.2.0"}
_REQUEST_TIMEOUT_SECONDS = 30.0
_MAX_FRAME_BYTES = 4 * 1024 * 1024


class StdioMcpClient:
    """Own one MCP server child process speaking newline-delimited JSON-RPC."""

    def __init__(self, argv: list[str], *, request_timeout_seconds: float = _REQUEST_TIMEOUT_SECONDS) -> None:
        if not argv or not all(isinstance(item, str) and item for item in argv):
            raise ValueError("MCP server argv must be a non-empty list of strings")
        self._argv = list(argv)
        self._timeout = request_timeout_seconds
        self._process: subprocess.Popen[bytes] | None = None
        # RLock: start() holds the lock across the initialize handshake, and
        # _request() re-enters it.
        self._lock = threading.RLock()
        self._next_id = 1
        self._stdout_buffer = bytearray()

    # -- McpClient protocol --------------------------------------------------

    def start(self) -> None:
        """Launch the server subprocess and complete the initialize handshake."""
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            try:
                self._process = subprocess.Popen(  # explicit argv, no shell
                    self._argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
            except OSError as error:
                raise JsonRpcError(-32603, f"could not start MCP server: {error.strerror or error}") from error
            self._stdout_buffer.clear()
            self._initialize_locked()

    def stop(self) -> None:
        """Terminate the server subprocess; safe to call repeatedly."""
        # Do not wait for the request lock here: _request may be blocked on
        # child stdout while holding it. Terminating first closes that pipe and
        # lets the request unwind before the final state update acquires lock.
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
        with self._lock:
            if self._process is process:
                self._process = None
        try:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            for handle in (process.stdout, process.stderr):
                if handle is not None:
                    try:
                        handle.close()
                    except OSError:
                        pass

    def discover_tools(self) -> tuple[dict[str, Any], ...]:
        """Return normalized tool descriptors: server_id must be attached by caller."""
        response = self._request("tools/list", {})
        tools = response.get("tools")
        if not isinstance(tools, list):
            raise JsonRpcError(-32602, "tools/list response missing tools array")
        normalized: list[dict[str, Any]] = []
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                continue
            normalized.append(
                {
                    "name": str(tool["name"]),
                    "description": str(tool.get("description") or ""),
                    "input_schema": (
                        tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {"type": "object"}
                    ),
                    "annotations": tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {},
                    "destructive": bool(
                        isinstance(tool.get("annotations"), dict)
                        and tool["annotations"].get("destructiveHint") is True
                    ),
                }
            )
        return tuple(normalized)

    def invoke(self, tool_name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        """Invoke one tool and return its content payload."""
        response = self._request("tools/call", {"name": tool_name, "arguments": dict(arguments)})
        if response.get("isError"):
            text = self._content_text(response)
            raise JsonRpcError(-32000, f"tool {tool_name} reported an error: {text[:300]}")
        return {"content": response.get("content"), "text": self._content_text(response)}

    # -- wire protocol -------------------------------------------------------

    def _initialize_locked(self) -> None:
        response = self._request(
            "initialize",
            {
                "protocolVersion": _MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": _CLIENT_INFO,
            },
        )
        server_info = response.get("serverInfo")
        if not isinstance(server_info, dict):
            raise JsonRpcError(-32603, "MCP server did not identify itself")
        # Notify the server that initialization completed (JSON-RPC notification).
        self._notify("notifications/initialized", {})

    def _request(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            process = self._require_process_locked()
            request_id = self._next_id
            self._next_id += 1
            frame = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": dict(params)}
            self._send_frame_locked(process, frame)
            while True:
                message = self._receive_frame_locked(process)
                if message.get("id") != request_id:
                    continue  # notification or unrelated response
                if "error" in message:
                    error = message["error"]
                    raise JsonRpcError(
                        int(error.get("code", -32603)) if isinstance(error.get("code"), int) else -32603,
                        str(error.get("message", "unknown MCP error")),
                        error.get("data"),
                    )
                result = message.get("result")
                if not isinstance(result, dict):
                    raise JsonRpcError(-32603, "MCP response result must be an object")
                return result

    def _notify(self, method: str, params: Mapping[str, Any]) -> None:
        process = self._require_process_locked()
        frame = {"jsonrpc": "2.0", "method": method, "params": dict(params)}
        self._send_frame_locked(process, frame)

    def _require_process_locked(self) -> subprocess.Popen[bytes]:
        process = self._process
        if process is None or process.poll() is not None:
            raise JsonRpcError(-32003, "MCP server process is not running")
        return process

    def _send_frame_locked(self, process: subprocess.Popen[bytes], frame: Mapping[str, Any]) -> None:
        if process.stdin is None:
            raise JsonRpcError(-32603, "MCP server stdin unavailable")
        try:
            encoded = (json.dumps(frame, separators=(",", ":")) + "\n").encode("utf-8")
            process.stdin.write(encoded)
            process.stdin.flush()
        except OSError as error:
            raise JsonRpcError(-32603, f"MCP server write failed: {error}") from error

    def _receive_frame_locked(self, process: subprocess.Popen[bytes]) -> dict[str, Any]:
        """Read exactly one bounded frame without losing selector-buffered data.

        ``BufferedReader.readline`` can prefetch multiple JSON-RPC frames. A
        subsequent selector wait would then block even though Python already
        holds the next frame in its userspace buffer. Read from the pipe fd
        directly and retain any bytes after the first newline ourselves.
        """
        if process.stdout is None:
            raise JsonRpcError(-32603, "MCP server stdout unavailable")
        deadline = time.monotonic() + self._timeout
        while True:
            newline = self._stdout_buffer.find(b"\n")
            if newline >= 0:
                if newline > _MAX_FRAME_BYTES:
                    del self._stdout_buffer[: newline + 1]
                    raise JsonRpcError(-32700, "MCP server frame exceeded the size limit")
                line = bytes(self._stdout_buffer[:newline])
                del self._stdout_buffer[: newline + 1]
                break
            if len(self._stdout_buffer) > _MAX_FRAME_BYTES:
                self._stdout_buffer.clear()
                raise JsonRpcError(-32700, "MCP server frame exceeded the size limit")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise JsonRpcError(-32005, f"MCP request timed out after {self._timeout:g} seconds")
            selector = selectors.DefaultSelector()
            try:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(remaining):
                    raise JsonRpcError(-32005, f"MCP request timed out after {self._timeout:g} seconds")
            finally:
                selector.close()
            try:
                chunk = os.read(process.stdout.fileno(), min(65536, _MAX_FRAME_BYTES + 1 - len(self._stdout_buffer)))
            except OSError as error:
                raise JsonRpcError(-32001, "MCP server output pipe failed") from error
            if not chunk:
                raise JsonRpcError(-32001, "MCP server closed the connection")
            self._stdout_buffer.extend(chunk)
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise JsonRpcError(-32700, "MCP server sent malformed JSON") from error
        if not isinstance(message, dict):
            raise JsonRpcError(-32600, "MCP response must be an object")
        return message

    @staticmethod
    def _content_text(response: Mapping[str, Any]) -> str:
        content = response.get("content")
        if isinstance(content, list):
            parts = [
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            ]
            return "\n".join(parts)
        return ""
