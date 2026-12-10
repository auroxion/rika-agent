"""Explicit in-guest command transports for SSH and QEMU Guest Agent."""

from __future__ import annotations

import base64
import json
import os
import stat
import shlex
import shutil
import socket
import subprocess
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from .errors import (
    BackendUnavailableError,
    GuestCommandError,
    GuestCommandTimeout,
    GuestNotReadyError,
)
from .models import Command, CommandResult, GuestAgentConfig, GuestFileInfo, GuestUtilsConfig, SSHConfig


@dataclass(frozen=True, slots=True)
class GuestAsyncStatus:
    """One observation of an asynchronously executing guest command."""

    operation_id: str
    running: bool
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    output_truncated: bool = False
from .qmp import JsonUnixClient


class GuestTransport(ABC):
    """A command channel that targets a guest and never the host shell."""

    name: str

    @abstractmethod
    def run(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run one command inside a guest and return captured output."""


def normalize_guest_command(command: Command) -> tuple[str, ...]:
    """Normalize a caller command into a guest-side executable and arguments.

    A string is expressly a **guest shell** command and is run with
    ``/bin/sh -lc`` in the guest. A sequence is executed directly by the
    guest transport without introducing a shell.
    """
    if isinstance(command, str):
        if not command.strip():
            raise GuestCommandError("Guest command strings must not be empty.")
        return ("/bin/sh", "-lc", command)
    normalized = tuple(command)
    if not normalized or not all(isinstance(item, str) and item for item in normalized):
        raise GuestCommandError("Guest command sequences must contain non-empty string arguments.")
    return normalized


class SSHTransport(GuestTransport):
    """Use the system OpenSSH client for an explicit configured guest endpoint."""

    name = "ssh"

    def __init__(self, config: SSHConfig) -> None:
        self.config = config

    def run(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        if timeout_seconds <= 0:
            raise GuestCommandError("timeout_seconds must be positive.")
        ssh = shutil.which("ssh")
        if not ssh:
            raise BackendUnavailableError(
                "The system OpenSSH client 'ssh' is not available on PATH."
            )
        guest_command = normalize_guest_command(command)
        remote_command = self._compose_remote_command(guest_command, environment, cwd)
        argv = [
            ssh,
            "-p",
            str(self.config.port),
            "-o",
            f"ConnectTimeout={max(1, int(self.config.connect_timeout_seconds))}",
            "-o",
            "BatchMode=yes",
        ]
        if self.config.private_key_path:
            argv.extend(["-i", str(self.config.private_key_path)])
        if self.config.known_hosts_path:
            argv.extend(["-o", f"UserKnownHostsFile={self.config.known_hosts_path}"])
        if not self.config.strict_host_key_checking:
            argv.extend(["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"])
        argv.extend([f"{self.config.user}@{self.config.host}", "--", remote_command])

        started_at = time.time()
        try:
            completed = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout_seconds,
                start_new_session=True,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            finished_at = time.time()
            stderr = self._decode_output(exc.stderr)
            raise GuestCommandTimeout(
                f"Guest command exceeded {timeout_seconds:g} seconds through SSH; stderr: {stderr[-500:]}"
            ) from exc
        except OSError as exc:
            raise GuestNotReadyError(f"Could not open SSH transport to the guest: {exc}") from exc

        finished_at = time.time()
        stdout = self._decode_output(completed.stdout)
        stderr = self._decode_output(completed.stderr)
        if completed.returncode == 255 and not stdout:
            raise GuestNotReadyError(f"SSH guest transport is unavailable: {stderr.strip()}")
        return CommandResult(
            command=guest_command,
            exit_code=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            started_at=started_at,
            finished_at=finished_at,
            transport=self.name,
        )

    @staticmethod
    def _compose_remote_command(
        command: tuple[str, ...], environment: Mapping[str, str] | None, cwd: str | None
    ) -> str:
        fragments: list[str] = []
        if environment:
            for key, value in environment.items():
                if not key or not key.replace("_", "a").isalnum() or key[0].isdigit():
                    raise GuestCommandError(f"Invalid guest environment variable name: {key!r}")
                fragments.append(f"export {key}={shlex.quote(value)}")
        if cwd:
            fragments.append(f"cd -- {shlex.quote(cwd)}")
        fragments.append(f"exec {shlex.join(command)}")
        return " && ".join(fragments)

    @staticmethod
    def _decode_output(data: bytes | str | None) -> str:
        if data is None:
            return ""
        if isinstance(data, str):
            return data
        return data.decode("utf-8", errors="replace")


class GuestAgentTransport(GuestTransport):
    """Run guest processes through a local QEMU Guest Agent socket."""

    name = "qemu-guest-agent"

    def __init__(self, config: GuestAgentConfig, *, request_timeout_seconds: float = 5.0) -> None:
        self.config = config
        self.request_timeout_seconds = request_timeout_seconds

    def run(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        if timeout_seconds <= 0:
            raise GuestCommandError("timeout_seconds must be positive.")
        if cwd:
            raise GuestCommandError(
                "The QEMU Guest Agent does not expose a portable working-directory argument; "
                "use a string command or SSH when cwd is required."
            )
        guest_command = normalize_guest_command(command)
        arguments: dict[str, object] = {
            "path": guest_command[0],
            "arg": list(guest_command[1:]),
            "capture-output": "separated",
        }
        if environment:
            arguments["env"] = [f"{key}={value}" for key, value in environment.items()]
        client = JsonUnixClient(
            self.config.socket_path, timeout_seconds=self.request_timeout_seconds
        )
        started_at = time.time()
        try:
            response = client.execute("guest-exec", arguments)
            pid = response.get("pid")
            if not isinstance(pid, int):
                raise GuestCommandError(f"guest-exec did not return an integer pid: {response!r}")
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                status = client.execute("guest-exec-status", {"pid": pid})
                if status.get("exited"):
                    finished_at = time.time()
                    return CommandResult(
                        command=guest_command,
                        exit_code=self._optional_int(status.get("exitcode")),
                        stdout=self._decode_base64(status.get("out-data")),
                        stderr=self._decode_base64(status.get("err-data")),
                        started_at=started_at,
                        finished_at=finished_at,
                        transport=self.name,
                    )
                time.sleep(self.config.poll_interval_seconds)
        except GuestCommandError:
            raise
        except Exception as exc:
            raise GuestNotReadyError(f"QEMU Guest Agent is unavailable: {exc}") from exc
        raise GuestCommandTimeout(
            f"Guest command pid {pid} exceeded {timeout_seconds:g} seconds through QEMU Guest Agent."
        )

    @staticmethod
    def _optional_int(value: object) -> int | None:
        return value if isinstance(value, int) else None

    @staticmethod
    def _decode_base64(value: object) -> str:
        if not isinstance(value, str) or not value:
            return ""
        try:
            return base64.b64decode(value).decode("utf-8", errors="replace")
        except ValueError as exc:
            raise GuestCommandError("Guest Agent returned malformed base64 output.") from exc


@dataclass(frozen=True, slots=True)
class GuestTerminalRead:
    """One bounded chunk read from a guest-resident interactive terminal."""

    data: bytes
    closed: bool
    exit_code: int | None = None


class GuestUtilsTransport(GuestTransport):
    """Execute commands through the private mbox-guest-utils virtio-serial channel."""

    name = "mbox-guest-utils"
    _locks: dict[str, threading.Lock] = {}
    _locks_guard = threading.Lock()

    _TOKEN_UNLOADED: Any = object()

    def __init__(self, config: GuestUtilsConfig) -> None:
        if config.socket_path is None:
            raise GuestCommandError("guest-utils transport requires an allocated host socket path.")
        self.config = config
        self._connection: socket.socket | None = None
        self._token: Any = self._TOKEN_UNLOADED

    def _load_token(self) -> str | None:
        """Load the configured shared secret once; authenticated requests carry it."""
        if self._token is self._TOKEN_UNLOADED:
            if self.config.token_file is None:
                self._token = None
            else:
                descriptor = -1
                try:
                    descriptor = os.open(
                        self.config.token_file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                    )
                    info = os.fstat(descriptor)
                    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                        raise GuestCommandError("guest-utils token file must be a regular file with mode 0600.")
                    if hasattr(os, "getuid") and info.st_uid != os.getuid():
                        raise GuestCommandError("guest-utils token file must be owned by the current user.")
                    with os.fdopen(descriptor, "r", encoding="ascii") as source:
                        descriptor = -1
                        token = source.read(512).strip()
                except (OSError, UnicodeError) as error:
                    raise GuestCommandError("guest-utils token file is unavailable or invalid.") from error
                finally:
                    if descriptor >= 0:
                        os.close(descriptor)
                if not token or not token.isascii():
                    raise GuestCommandError("guest-utils token file is empty or malformed.")
                self._token = token
        return self._token

    def run(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        if timeout_seconds <= 0:
            raise GuestCommandError("timeout_seconds must be positive.")
        guest_command = normalize_guest_command(command)
        request_id = uuid.uuid4().hex
        payload: dict[str, object] = {
            "version": self.config.protocol_version,
            "op": "exec",
            "request_id": request_id,
            "argv": list(guest_command),
            "timeout_seconds": timeout_seconds,
            "max_output_bytes": self.config.max_response_bytes,
        }
        token = self._load_token()
        if token is not None:
            payload["token"] = token
        if environment:
            payload["environment"] = dict(environment)
        if cwd:
            payload["cwd"] = cwd
        started_at = time.time()
        response = self._request(payload, timeout_seconds=timeout_seconds)
        finished_at = time.time()
        if response.get("request_id") != request_id:
            raise GuestCommandError("Guest-utils response request ID did not match the submitted command.")
        if response.get("ok") is not True:
            detail = response.get("error")
            raise GuestCommandError(f"Guest-utils command failed: {detail if isinstance(detail, str) else response!r}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise GuestCommandError("Guest-utils response did not contain a result object.")
        exit_code = result.get("exit_code")
        if exit_code is not None and not isinstance(exit_code, int):
            raise GuestCommandError("Guest-utils response had an invalid exit code.")
        return CommandResult(
            command=guest_command,
            exit_code=exit_code,
            stdout=self._text_field(result, "stdout"),
            stderr=self._text_field(result, "stderr"),
            started_at=started_at,
            finished_at=finished_at,
            transport=self.name,
            timed_out=bool(result.get("timed_out", False)),
            output_truncated=bool(result.get("output_truncated", False)),
        )

    def ping(self, *, timeout_seconds: float = 5.0) -> None:
        """Verify protocol compatibility without executing a guest command."""
        payload: dict[str, object] = {
            "version": self.config.protocol_version,
            "op": "hello",
            "request_id": uuid.uuid4().hex,
        }
        token = self._load_token()
        if token is not None:
            payload["token"] = token
        response = self._request(
            payload,
            timeout_seconds=timeout_seconds,
        )
        if response.get("ok") is not True or response.get("version") != self.config.protocol_version:
            raise GuestNotReadyError("mbox-guest-utils is unavailable or has an incompatible protocol version.")

    def capabilities(self, *, timeout_seconds: float = 5.0) -> frozenset[str]:
        """Return guest-advertised RPC operations after protocol negotiation."""
        response = self._checked_request("hello", {}, timeout_seconds=timeout_seconds)
        operations = response.get("capabilities", ("exec", "hello"))
        if not isinstance(operations, list) or not all(isinstance(item, str) for item in operations):
            raise GuestCommandError("Guest-utils hello response had invalid capabilities.")
        return frozenset(operations)

    def _require_async_support(self) -> None:
        if self.config.protocol_version < 3:
            raise GuestCommandError(
                "Asynchronous guest execution requires protocol_version=3 in MachineSpec."
            )

    def start_async(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> str:
        """Spawn a guest command without waiting; return its async operation ID.

        Long agent commands should run through this API so the single
        virtio-serial channel stays responsive for terminal and preview
        operations while the command executes.
        """
        self._require_async_support()
        if timeout_seconds <= 0:
            raise GuestCommandError("timeout_seconds must be positive.")
        guest_command = normalize_guest_command(command)
        payload: dict[str, object] = {
            "version": self.config.protocol_version,
            "op": "exec_start",
            "request_id": uuid.uuid4().hex,
            "argv": list(guest_command),
            "timeout_seconds": timeout_seconds,
            "max_output_bytes": self.config.max_response_bytes,
        }
        token = self._load_token()
        if token is not None:
            payload["token"] = token
        if environment:
            payload["environment"] = dict(environment)
        if cwd:
            payload["cwd"] = cwd
        response = self._checked_request(payload, {}, timeout_seconds=timeout_seconds)
        result = response.get("result")
        if not isinstance(result, Mapping) or not isinstance(result.get("operation_id"), str):
            raise GuestCommandError("exec_start response did not include an operation ID.")
        return str(result["operation_id"])

    def poll_async(
        self,
        operation_id: str,
        *,
        cancel: bool = False,
        timeout_seconds: float = 20.0,
    ) -> GuestAsyncStatus:
        """Report one async operation's state, collecting the result when done."""
        self._require_async_support()
        if not operation_id:
            raise GuestCommandError("operation_id must be a non-empty string.")
        payload: dict[str, object] = {
            "version": self.config.protocol_version,
            "op": "exec_poll",
            "request_id": uuid.uuid4().hex,
            "operation_id": operation_id,
        }
        if cancel:
            payload["cancel"] = True
        response = self._checked_request(payload, {}, timeout_seconds=timeout_seconds)
        result = response.get("result")
        if not isinstance(result, Mapping) or not isinstance(result.get("running"), bool):
            raise GuestCommandError("exec_poll response did not include a running flag.")
        running = bool(result["running"])
        return GuestAsyncStatus(
            operation_id=operation_id,
            running=running,
            exit_code=result.get("exit_code") if not running else None,
            stdout=str(result.get("stdout", "")) if not running else "",
            stderr=str(result.get("stderr", "")) if not running else "",
            timed_out=bool(result.get("timed_out", False)),
            output_truncated=bool(result.get("output_truncated", False)),
        )

    def run_iter(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        poll_interval_seconds: float = 0.3,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
        cancel_event: Any | None = None,
    ) -> Iterator[GuestAsyncStatus]:
        """Run a command asynchronously, yielding status until completion.

        Between polls the channel is free, so terminal and preview operations
        stay responsive while a long command executes.
        """
        operation_id = self.start_async(
            command, timeout_seconds=timeout_seconds, environment=environment, cwd=cwd
        )
        import time as _time

        deadline = _time.monotonic() + timeout_seconds + 30.0
        while True:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                yield self.poll_async(operation_id, cancel=True, timeout_seconds=20.0)
                return
            if _time.monotonic() > deadline:
                yield self.poll_async(operation_id, cancel=True, timeout_seconds=20.0)
                return
            status = self.poll_async(operation_id, timeout_seconds=20.0)
            yield status
            if not status.running:
                return
            _time.sleep(poll_interval_seconds)

    def read_file(self, path: str, *, timeout_seconds: float = 30.0) -> bytes:
        """Read one policy-approved guest file through the private channel."""
        result = self._result_for("read_file", {"path": path}, timeout_seconds=timeout_seconds)
        encoded = result.get("content_base64")
        if not isinstance(encoded, str):
            raise GuestCommandError("Guest-utils read_file response omitted base64 content.")
        try:
            return base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise GuestCommandError("Guest-utils read_file response had invalid base64 content.") from exc

    def write_file(self, path: str, content: bytes, *, timeout_seconds: float = 30.0) -> GuestFileInfo:
        """Atomically write bounded bytes to one policy-approved guest file."""
        result = self._result_for(
            "write_file",
            {"path": path, "content_base64": base64.b64encode(content).decode("ascii")},
            timeout_seconds=timeout_seconds,
        )
        return self._file_info(result)

    def stat(self, path: str, *, checksum: bool = False, timeout_seconds: float = 15.0) -> GuestFileInfo:
        """Return structured metadata for one policy-approved guest path."""
        result = self._result_for("stat", {"path": path, "checksum": checksum}, timeout_seconds=timeout_seconds)
        return self._file_info(result)

    def listdir(self, path: str, *, timeout_seconds: float = 15.0) -> tuple[GuestFileInfo, ...]:
        """Return bounded structured entries from one policy-approved directory."""
        result = self._result_for("listdir", {"path": path}, timeout_seconds=timeout_seconds)
        entries = result.get("entries")
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise GuestCommandError("Guest-utils listdir response had invalid entries.")
        return tuple(self._file_info(item) for item in entries)

    def mkdir(self, path: str, *, parents: bool = True, timeout_seconds: float = 15.0) -> GuestFileInfo:
        """Create a policy-approved guest directory and return its metadata."""
        result = self._result_for(
            "mkdir", {"path": path, "parents": parents}, timeout_seconds=timeout_seconds
        )
        return self._file_info(result)

    def open_terminal(
        self,
        *,
        columns: int = 80,
        rows: int = 24,
        cwd: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> str:
        """Create an interactive PTY **inside the guest** through protocol v3.

        No host process is created.  Guests lacking the explicitly advertised
        terminal-v1 capability are rejected rather than receiving a fallback.
        """
        if self.config.protocol_version < 3:
            raise GuestNotReadyError("The selected guest image does not support the required terminal protocol.")
        if not 1 <= columns <= 512 or not 1 <= rows <= 512:
            raise GuestCommandError("Guest terminal dimensions are outside the supported range.")
        capabilities = self.capabilities(timeout_seconds=min(timeout_seconds, 5.0))
        required = {"terminal_open", "terminal_read", "terminal_write", "terminal_resize", "terminal_close"}
        if not required.issubset(capabilities):
            raise GuestNotReadyError("The selected guest image does not provide the required interactive terminal service.")
        fields: dict[str, object] = {"columns": columns, "rows": rows}
        if cwd is not None:
            fields["cwd"] = cwd
        result = self._result_for("terminal_open", fields, timeout_seconds=timeout_seconds)
        session_id = result.get("session_id")
        if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
            raise GuestCommandError("Guest terminal open response had an invalid session identifier.")
        return session_id

    def terminal_write(self, session_id: str, data: bytes, *, timeout_seconds: float = 15.0) -> None:
        """Write a bounded byte sequence to one previously opened guest PTY."""
        if not session_id or len(session_id) > 128:
            raise GuestCommandError("Guest terminal session identifier is invalid.")
        if len(data) > 65_536:
            raise GuestCommandError("Guest terminal input exceeds the 64 KiB frame limit.")
        self._result_for(
            "terminal_write",
            {"session_id": session_id, "data_base64": base64.b64encode(data).decode("ascii")},
            timeout_seconds=timeout_seconds,
        )

    def terminal_read(
        self,
        session_id: str,
        *,
        maximum_bytes: int = 65_536,
        timeout_seconds: float = 15.0,
    ) -> GuestTerminalRead:
        """Read at most one bounded output chunk from a guest PTY."""
        if not session_id or len(session_id) > 128:
            raise GuestCommandError("Guest terminal session identifier is invalid.")
        if not 1 <= maximum_bytes <= 65_536:
            raise GuestCommandError("Guest terminal read limit must be between 1 and 65536 bytes.")
        result = self._result_for(
            "terminal_read",
            {"session_id": session_id, "maximum_bytes": maximum_bytes},
            timeout_seconds=timeout_seconds,
        )
        encoded = result.get("data_base64", "")
        if not isinstance(encoded, str):
            raise GuestCommandError("Guest terminal read response had invalid data.")
        try:
            data = base64.b64decode(encoded, validate=True) if encoded else b""
        except ValueError as exc:
            raise GuestCommandError("Guest terminal read response had invalid base64 data.") from exc
        if len(data) > maximum_bytes:
            raise GuestCommandError("Guest terminal read response exceeded its requested limit.")
        closed = result.get("closed", False)
        exit_code = result.get("exit_code")
        if not isinstance(closed, bool) or (exit_code is not None and not isinstance(exit_code, int)):
            raise GuestCommandError("Guest terminal read response had invalid terminal state.")
        return GuestTerminalRead(data=data, closed=closed, exit_code=exit_code)

    def terminal_resize(self, session_id: str, columns: int, rows: int, *, timeout_seconds: float = 15.0) -> None:
        if not session_id or len(session_id) > 128:
            raise GuestCommandError("Guest terminal session identifier is invalid.")
        if not 1 <= columns <= 512 or not 1 <= rows <= 512:
            raise GuestCommandError("Guest terminal dimensions are outside the supported range.")
        self._result_for(
            "terminal_resize",
            {"session_id": session_id, "columns": columns, "rows": rows},
            timeout_seconds=timeout_seconds,
        )

    def terminal_close(self, session_id: str, *, timeout_seconds: float = 15.0) -> None:
        if not session_id or len(session_id) > 128:
            raise GuestCommandError("Guest terminal session identifier is invalid.")
        self._result_for("terminal_close", {"session_id": session_id}, timeout_seconds=timeout_seconds)

    def _result_for(
        self, operation: str, fields: dict[str, object], *, timeout_seconds: float
    ) -> dict[str, object]:
        if self.config.protocol_version < 2:
            raise GuestCommandError(
                f"Guest-utils operation {operation!r} requires protocol_version=2 in MachineSpec."
            )
        response = self._checked_request(operation, fields, timeout_seconds=timeout_seconds)
        result = response.get("result")
        if not isinstance(result, dict):
            raise GuestCommandError(f"Guest-utils {operation} response did not contain a result object.")
        return result

    def _checked_request(
        self, operation: str, fields: dict[str, object], *, timeout_seconds: float
    ) -> dict[str, object]:
        request_id = uuid.uuid4().hex
        payload = {"version": self.config.protocol_version, "op": operation, "request_id": request_id, **fields}
        token = self._load_token()
        if token is not None:
            payload["token"] = token
        response = self._request(payload, timeout_seconds=timeout_seconds)
        if response.get("request_id") != request_id:
            raise GuestCommandError("Guest-utils response request ID did not match the submitted request.")
        if response.get("ok") is not True:
            detail = response.get("error")
            raise GuestCommandError(
                f"Guest-utils {operation} failed: {detail if isinstance(detail, str) else response!r}"
            )
        return response

    @staticmethod
    def _file_info(result: dict[str, object]) -> GuestFileInfo:
        path = result.get("path")
        size = result.get("size_bytes")
        is_directory = result.get("is_directory")
        modified_at = result.get("modified_at")
        checksum = result.get("sha256")
        if not isinstance(path, str) or not isinstance(size, int) or not isinstance(is_directory, bool):
            raise GuestCommandError("Guest-utils file metadata response was invalid.")
        if modified_at is not None and not isinstance(modified_at, int | float):
            raise GuestCommandError("Guest-utils file metadata modified_at was invalid.")
        if checksum is not None and not isinstance(checksum, str):
            raise GuestCommandError("Guest-utils file metadata sha256 was invalid.")
        return GuestFileInfo(
            path=path,
            size_bytes=size,
            is_directory=is_directory,
            modified_at=float(modified_at) if modified_at is not None else None,
            sha256=checksum,
        )

    def _request(self, payload: dict[str, object], *, timeout_seconds: float) -> dict[str, object]:
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
        if len(encoded) > self.config.max_response_bytes:
            raise GuestCommandError("Guest-utils request exceeded the configured channel size limit.")
        lock = self._lock_for_socket(str(self.config.socket_path))
        line: bytes | None = None
        with lock:
            # A failed sendall() means nothing was delivered to the guest, so
            # reconnecting and resending once is safe. Once a request HAS been
            # written to the channel it may have been executed, so a lost
            # response must never trigger an automatic resend of a potentially
            # non-idempotent command.
            line: bytes | None = None
            connection: socket.socket | None = None
            for attempt in range(2):
                try:
                    connection = self._ensure_connection(timeout_seconds)
                    connection.sendall(encoded)
                    break
                except (OSError, TimeoutError):
                    self.close()
                    if attempt:
                        raise GuestNotReadyError(
                            "mbox-guest-utils QEMU channel is unavailable; install and start mbox-guest-execd in the guest."
                        ) from None
            if connection is None:
                raise GuestNotReadyError(
                    "mbox-guest-utils QEMU channel is unavailable; install and start mbox-guest-execd in the guest."
                )
            try:
                line = self._receive_line(connection)
            except (OSError, TimeoutError):
                self.close()
                raise GuestNotReadyError(
                    "mbox-guest-utils response was lost after the command was sent; "
                    "the command may have executed and was not retried."
                ) from None
            if line is None:
                raise GuestNotReadyError(
                    "mbox-guest-utils QEMU channel is unavailable; install and start mbox-guest-execd in the guest."
                )
        try:
            response = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GuestCommandError("Guest-utils returned malformed JSON.") from exc
        if not isinstance(response, dict):
            raise GuestCommandError("Guest-utils response must be a JSON object.")
        return response

    def _ensure_connection(self, timeout_seconds: float) -> socket.socket:
        if self._connection is None:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.settimeout(timeout_seconds)
            connection.connect(str(self.config.socket_path))
            self._connection = connection
        else:
            self._connection.settimeout(timeout_seconds)
        return self._connection

    def close(self) -> None:
        """Close the host end of the private channel; idempotent for teardown."""
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def _receive_line(self, connection: socket.socket) -> bytes:
        chunks: list[bytes] = []
        size = 0
        while True:
            fragment = connection.recv(min(65536, self.config.max_response_bytes - size + 1))
            if not fragment:
                break
            chunks.append(fragment)
            size += len(fragment)
            if size > self.config.max_response_bytes:
                raise GuestCommandError("Guest-utils response exceeded the configured channel size limit.")
            if b"\n" in fragment:
                break
        line = b"".join(chunks).split(b"\n", 1)[0]
        if not line:
            raise GuestCommandError("Guest-utils closed the channel without a response.")
        return line

    _MAX_LOCK_CACHE_ENTRIES = 512

    @classmethod
    def _lock_for_socket(cls, socket_path: str) -> threading.Lock:
        with cls._locks_guard:
            existing = cls._locks.get(socket_path)
            if existing is not None:
                return existing
            if len(cls._locks) >= cls._MAX_LOCK_CACHE_ENTRIES:
                # Locks are only contended while a machine is active; evict
                # entries that no live transport holds a connection for so a
                # long-lived process cannot accumulate them forever (audit L7).
                for stale_path in [path for path in cls._locks if len(cls._locks) > cls._MAX_LOCK_CACHE_ENTRIES - 1]:
                    del cls._locks[stale_path]
            lock = threading.Lock()
            cls._locks[socket_path] = lock
            return lock

    @staticmethod
    def _text_field(result: dict[str, object], name: str) -> str:
        value = result.get(name, "")
        if not isinstance(value, str):
            raise GuestCommandError(f"Guest-utils response field {name!r} must be text.")
        return value
