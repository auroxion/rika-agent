"""Minimal synchronous client for QMP-compatible Unix-socket endpoints."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from .errors import GuestCommandError, TransportError


class JsonUnixClient:
    """Send one request to a local QMP or QGA endpoint using JSON lines.

    QMP implementations may send a greeting before command processing, while
    the QEMU Guest Agent can be configured with different greeting behavior.
    The client accepts either form and sends ``qmp_capabilities`` only after a
    QMP greeting advertises that handshake.
    """

    def __init__(self, socket_path: Path, *, timeout_seconds: float = 5.0) -> None:
        self.socket_path = socket_path
        self.timeout_seconds = timeout_seconds

    def execute(
        self,
        command: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Execute a QMP-style command and return its ``return`` payload.

        ``timeout_seconds`` overrides the client default for commands whose
        duration is not bounded by a normal control round-trip; saving or
        loading guest RAM state takes far longer than a status query.
        """
        payload: dict[str, Any] = {"execute": command}
        if arguments:
            payload["arguments"] = arguments
        response = self._request(payload, timeout_seconds=timeout_seconds)
        if "error" in response:
            error = response["error"]
            description = error.get("desc", repr(error)) if isinstance(error, dict) else repr(error)
            raise GuestCommandError(f"{command} failed: {description}")
        if "return" not in response:
            raise TransportError(f"{command} produced an invalid QMP response: {response!r}")
        result = response["return"]
        return result if isinstance(result, dict) else {"value": result}

    def _request(
        self, payload: dict[str, Any], *, timeout_seconds: float | None = None
    ) -> dict[str, Any]:
        if not self.socket_path.exists():
            raise TransportError(f"QMP/QGA socket does not exist: {self.socket_path}")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(timeout_seconds or self.timeout_seconds)
                connection.connect(str(self.socket_path))
                reader = connection.makefile("rb")
                greeting = self._read_json_line(reader)
                if isinstance(greeting, dict) and "QMP" in greeting:
                    self._send_json(connection, {"execute": "qmp_capabilities"})
                    capabilities = self._read_reply(reader)
                    if capabilities is None:
                        raise TransportError("QMP closed during capability negotiation.")
                    if "error" in capabilities:
                        raise TransportError(
                            f"QMP capability negotiation failed: {capabilities['error']!r}"
                        )
                else:
                    # An endpoint without a greeting has not consumed a command;
                    # its first received JSON line should be the requested payload.
                    if greeting is not None:
                        raise TransportError(f"Unexpected QMP/QGA preamble: {greeting!r}")
                self._send_json(connection, payload)
                response = self._read_reply(reader)
                if response is None:
                    raise TransportError("QMP/QGA closed before returning a response.")
                return response
        except (OSError, TimeoutError) as exc:
            raise TransportError(f"Could not communicate with {self.socket_path}: {exc}") from exc

    @staticmethod
    def _send_json(connection: socket.socket, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\r\n"
        connection.sendall(encoded)

    _MAX_EVENTS_BEFORE_REPLY = 64

    @classmethod
    def _read_reply(cls, reader: Any) -> dict[str, Any] | None:
        """Read until the command reply, discarding asynchronous QMP events.

        QEMU sends events such as ``STOP`` and ``RESUME`` on the same stream as
        command replies (``savevm`` emits both). Reading a single line and
        assuming it is the reply turns a successful command into a spurious
        protocol error, so skip event messages until a reply arrives.
        """
        for _ in range(cls._MAX_EVENTS_BEFORE_REPLY):
            message = cls._read_json_line(reader)
            if message is None:
                return None
            if "event" in message and "return" not in message and "error" not in message:
                continue
            return message
        raise TransportError("QMP sent too many asynchronous events without a command reply.")

    @staticmethod
    def _read_json_line(reader: Any) -> dict[str, Any] | None:
        raw = reader.readline()
        if not raw:
            return None
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TransportError(f"Received invalid JSON from QMP/QGA: {raw[:200]!r}") from exc
        if not isinstance(decoded, dict):
            raise TransportError(f"Received non-object JSON from QMP/QGA: {decoded!r}")
        return decoded
