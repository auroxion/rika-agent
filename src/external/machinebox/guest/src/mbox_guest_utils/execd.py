"""Private virtio-serial command and file service for Machinebox guests."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import pty
import pwd
import re
import secrets
import select
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock, Thread
from typing import BinaryIO

# Protocol v4 = v3 plus an optional shared-secret ``token`` field checked
# before any operation (audit C1). All earlier versions remain accepted so
# hosts and images can be upgraded independently.
PROTOCOL_VERSION = 4
SUPPORTED_PROTOCOL_VERSIONS = frozenset({1, 2, 3, 4})
DEFAULT_PORT_PATH = Path("/dev/virtio-ports/org.machinebox.guest-utils.exec.0")
DEFAULT_AUTH_TOKEN_PATH = Path("/etc/mbox-guest-utils/auth-token")
DEFAULT_MAX_FRAME_BYTES = 1024 * 1024
DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 16 * 1024 * 1024
DEFAULT_ALLOWED_PATHS = (Path("/home/agent"), Path("/tmp"))
MAX_TIMEOUT_SECONDS = 3600.0
MAX_LIST_ENTRIES = 1024
_ENVIRONMENT_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The daemon runs as root; its own environment must never seed guest commands
# (audit M8). Commands start from this minimal base plus a narrow GUI
# pass-through so guest-resident automation keeps working.
_GUI_ENVIRONMENT_PASSTHROUGH = (
    "DISPLAY",
    "XAUTHORITY",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
)


def _base_environment(execution_user: str | None) -> dict[str, str]:
    """Return the minimal environment guest commands start from."""
    base = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": "dumb",
    }
    if execution_user is not None:
        try:
            account = pwd.getpwnam(execution_user)
        except KeyError:
            pass
        else:
            base["HOME"] = account.pw_dir
            base["USER"] = execution_user
            base["LOGNAME"] = execution_user
    for key in _GUI_ENVIRONMENT_PASSTHROUGH:
        value = os.environ.get(key)
        if value:
            base[key] = value
    return base


class ProtocolError(ValueError):
    """Raised when a peer submits an invalid guest-utils request."""


@dataclass(slots=True)
class _TerminalSession:
    master_fd: int
    process: subprocess.Popen[bytes]
    last_used_at: float


class TerminalManager:
    """Own bounded interactive PTYs that run only inside the guest service.

    Sessions are reachable solely through the private virtio service and expire
    after inactivity.  They are never host PTYs and cannot outlive a guest
    service shutdown without a close/reap attempt.
    """

    def __init__(self, *, maximum_sessions: int = 4, idle_seconds: float = 600.0) -> None:
        self._maximum_sessions = maximum_sessions
        self._idle_seconds = idle_seconds
        self._sessions: dict[str, _TerminalSession] = {}
        self._lock = RLock()

    def open(
        self,
        *,
        columns: int,
        rows: int,
        cwd: str | None,
        execution_user: str | None,
    ) -> str:
        if not 1 <= columns <= 512 or not 1 <= rows <= 512:
            raise ProtocolError("terminal dimensions must be between 1 and 512")
        with self._lock:
            self._reap_idle_locked()
            if len(self._sessions) >= self._maximum_sessions:
                raise ProtocolError("guest terminal session limit reached")
            master, slave = pty.openpty()
            try:
                termios.tcsetwinsize(slave, (rows, columns))
                identity = _execution_identity_kwargs(execution_user)
                process = subprocess.Popen(
                    ["/bin/bash", "--noprofile", "--norc"],
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    cwd=cwd,
                    start_new_session=True,
                    close_fds=True,
                    **identity,
                )
            except Exception:
                os.close(master)
                raise
            finally:
                os.close(slave)
            os.set_blocking(master, False)
            session_id = secrets.token_urlsafe(24)
            self._sessions[session_id] = _TerminalSession(master, process, time.monotonic())
            return session_id

    def write(self, session_id: str, data: bytes) -> None:
        if len(data) > 65_536:
            raise ProtocolError("terminal input exceeds the 64 KiB frame limit")
        with self._lock:
            session = self._session_locked(session_id)
            self._write_all(session.master_fd, data)
            session.last_used_at = time.monotonic()

    def read(self, session_id: str, maximum_bytes: int) -> tuple[bytes, bool, int | None]:
        if not 1 <= maximum_bytes <= 65_536:
            raise ProtocolError("terminal read limit must be between 1 and 65536 bytes")
        with self._lock:
            session = self._session_locked(session_id)
            ready, _, _ = select.select([session.master_fd], [], [], 0)
            data = b""
            if ready:
                try:
                    data = os.read(session.master_fd, maximum_bytes)
                except BlockingIOError:
                    data = b""
                except OSError:
                    data = b""
            exit_code = session.process.poll()
            closed = exit_code is not None
            session.last_used_at = time.monotonic()
            if closed and not data:
                self._close_locked(session_id)
            return data, closed, exit_code

    def resize(self, session_id: str, columns: int, rows: int) -> None:
        if not 1 <= columns <= 512 or not 1 <= rows <= 512:
            raise ProtocolError("terminal dimensions must be between 1 and 512")
        with self._lock:
            session = self._session_locked(session_id)
            termios.tcsetwinsize(session.master_fd, (rows, columns))
            try:
                os.killpg(session.process.pid, signal.SIGWINCH)
            except ProcessLookupError:
                pass
            session.last_used_at = time.monotonic()

    def close(self, session_id: str) -> None:
        with self._lock:
            self._close_locked(session_id)

    def close_all(self) -> None:
        with self._lock:
            for session_id in tuple(self._sessions):
                self._close_locked(session_id)

    def _session_locked(self, session_id: object) -> _TerminalSession:
        if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
            raise ProtocolError("terminal session identifier is invalid")
        self._reap_idle_locked()
        session = self._sessions.get(session_id)
        if session is None:
            raise ProtocolError("guest terminal session does not exist")
        return session

    def _reap_idle_locked(self) -> None:
        deadline = time.monotonic() - self._idle_seconds
        for session_id, session in tuple(self._sessions.items()):
            if session.last_used_at < deadline or session.process.poll() is not None:
                self._close_locked(session_id)

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        offset = 0
        while offset < len(data):
            try:
                written = os.write(fd, data[offset:])
            except BlockingIOError:
                _, writable, _ = select.select([], [fd], [], 1.0)
                if not writable:
                    raise ProtocolError("guest terminal is not accepting input")
                continue
            if written <= 0:
                raise ProtocolError("guest terminal input channel closed")
            offset += written

    def _close_locked(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return
        try:
            if session.process.poll() is None:
                os.killpg(session.process.pid, signal.SIGTERM)
                try:
                    session.process.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    os.killpg(session.process.pid, signal.SIGKILL)
                    session.process.wait(timeout=3.0)
        except (ProcessLookupError, OSError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                os.close(session.master_fd)
            except OSError:
                pass


def load_auth_token(path: Path | None) -> str | None:
    """Load the RPC shared secret, or None when the deployment has none.

    An explicit ``--auth-token-file`` must exist and be non-empty (fail
    closed). Without the flag, the standard image-provisioned path is used
    when present so prepared agent images are protected with zero
    configuration; plain development environments keep working unauthenticated
    because the virtio port is then only reachable from the owning VM host.
    """
    if path is None:
        if not DEFAULT_AUTH_TOKEN_PATH.is_file():
            return None
        path = DEFAULT_AUTH_TOKEN_PATH
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"auth token file must not be empty: {path}")
    return text


def response_error(request_id: object, detail: str, *, version: int = PROTOCOL_VERSION) -> dict[str, object]:
    """Return a bounded protocol error response without reflecting arbitrary data."""
    return {
        "version": version,
        "request_id": request_id if isinstance(request_id, str) else None,
        "ok": False,
        "error": detail[:500],
    }


def validate_request(value: object) -> dict[str, object]:
    """Validate one decoded request and return a copied mapping."""
    if not isinstance(value, dict):
        raise ProtocolError("request must be a JSON object")
    version = value.get("version")
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        raise ProtocolError("unsupported protocol version")
    request_id = value.get("request_id")
    if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
        raise ProtocolError("request_id must be a non-empty string of at most 128 characters")
    return dict(value)


def check_auth(raw: object, auth_token: str | None) -> bool:
    """Return True when the request carries the configured shared secret.

    Authentication happens before any protocol validation so an unauthenticated
    peer learns nothing about the service. File permissions on the virtio port
    are defense-in-depth only; this secret is the primary control (audit C1).
    """
    if auth_token is None:
        return True
    supplied = raw.get("token") if isinstance(raw, dict) else None
    return isinstance(supplied, str) and hmac.compare_digest(supplied, auth_token)


def execute_request(
    request: dict[str, object],
    *,
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    allowed_paths: tuple[Path, ...] = DEFAULT_ALLOWED_PATHS,
    execution_user: str | None = None,
    terminal_manager: TerminalManager | None = None,
) -> dict[str, object]:
    """Execute one validated RPC request and return a JSON-compatible response."""
    request_id = request["request_id"]
    version = request["version"]
    assert isinstance(request_id, str)
    assert isinstance(version, int)
    operation = request.get("op")
    if operation == "hello":
        response: dict[str, object] = {
            "version": version,
            "request_id": request_id,
            "ok": True,
            "service": "mbox-guest-execd",
        }
        if version >= 2:
            capabilities = [
                "hello",
                "exec",
                "exec_start",
                "exec_poll",
                "read_file",
                "write_file",
                "stat",
                "listdir",
                "mkdir",
            ]
            if version >= 3 and terminal_manager is not None:
                capabilities.extend(["terminal_open", "terminal_read", "terminal_write", "terminal_resize", "terminal_close"])
            response["capabilities"] = capabilities
        return response
    if operation == "exec":
        return _execute_command(
            request,
            run=run,
            max_output_bytes=max_output_bytes,
            execution_user=execution_user,
            version=version,
        )
    if version >= 3 and operation == "exec_start":
        return _async_exec_start(
            request,
            max_output_bytes=max_output_bytes,
            execution_user=execution_user,
            version=version,
        )
    if version >= 3 and operation == "exec_poll":
        return _async_exec_poll(request, version=version)
    if version < 2:
        return response_error(request_id, "unsupported operation", version=version)
    try:
        if isinstance(operation, str) and operation.startswith("terminal_"):
            if version < 3 or terminal_manager is None:
                return response_error(request_id, "interactive terminal requires protocol version 3", version=version)
            return _terminal_operation(
                request,
                terminal_manager=terminal_manager,
                execution_user=execution_user,
                version=version,
            )
        if operation == "read_file":
            return _read_file(
                request, allowed_paths=allowed_paths, max_file_bytes=max_file_bytes, version=version
            )
        if operation == "write_file":
            return _write_file(
                request,
                allowed_paths=allowed_paths,
                max_file_bytes=max_file_bytes,
                execution_user=execution_user,
                version=version,
            )
        if operation == "stat":
            return _stat_file(request, allowed_paths=allowed_paths, version=version)
        if operation == "listdir":
            return _list_directory(request, allowed_paths=allowed_paths, version=version)
        if operation == "mkdir":
            return _make_directory(
                request,
                allowed_paths=allowed_paths,
                execution_user=execution_user,
                version=version,
            )
        return response_error(request_id, "unsupported operation", version=version)
    except (OSError, ProtocolError) as exc:
        return response_error(request_id, str(exc), version=version)


# --- Asynchronous command execution (protocol v3+) ---------------------------
# Long-running agent commands must not monopolize the single virtio channel:
# while one exec executes, terminal and preview operations still need service.
# exec_start spawns the process and returns immediately; exec_poll reports
# progress and collects the bounded result.

_ASYNC_EXEC_LOCK = RLock()
_ASYNC_EXEC_PROCESSES: dict[str, dict[str, object]] = {}
_ASYNC_EXEC_LIMIT = 32
_ASYNC_EXEC_TTL_SECONDS = 3600.0


def _purge_expired_async_executions(now: float) -> None:
    expired = [
        key
        for key, entry in _ASYNC_EXEC_PROCESSES.items()
        if now - float(entry["started_at"]) > _ASYNC_EXEC_TTL_SECONDS
    ]
    for key in expired:
        entry = _ASYNC_EXEC_PROCESSES.pop(key)
        process: subprocess.Popen = entry["process"]  # type: ignore[assignment]
        try:
            process.kill()
        except OSError:
            pass
        for handle in (entry.get("stdout_handle"), entry.get("stderr_handle")):
            try:
                handle.close()  # type: ignore[union-attr]
            except OSError:
                pass


def _validated_exec_request(
    request: dict[str, object],
    *,
    max_output_bytes: int,
    execution_user: str | None = None,
) -> tuple[list[str], dict[str, str], str | None, float, int]:
    argv = _validated_argv(request.get("argv"))
    environment = _validated_environment(request.get("environment"), execution_user)
    cwd = _validated_cwd(request.get("cwd"))
    timeout_seconds = _validated_timeout(request.get("timeout_seconds"))
    requested_cap = request.get("max_output_bytes", max_output_bytes)
    if not isinstance(requested_cap, int) or requested_cap < 1024:
        raise ProtocolError("max_output_bytes must be an integer of at least 1024")
    return argv, environment, cwd, timeout_seconds, min(requested_cap, max_output_bytes)


def _async_exec_start(
    request: dict[str, object],
    *,
    max_output_bytes: int,
    execution_user: str | None,
    version: int,
) -> dict[str, object]:
    request_id = request["request_id"]
    assert isinstance(request_id, str)
    try:
        argv, environment, cwd, timeout_seconds, output_cap = _validated_exec_request(
            request, max_output_bytes=max_output_bytes, execution_user=execution_user
        )
    except ProtocolError as exc:
        return response_error(request_id, str(exc), version=version)

    now = time.time()
    with _ASYNC_EXEC_LOCK:
        _purge_expired_async_executions(now)
        if len(_ASYNC_EXEC_PROCESSES) >= _ASYNC_EXEC_LIMIT:
            return response_error(request_id, "too many concurrent async executions", version=version)

    stdout_handle = tempfile.TemporaryFile()
    stderr_handle = tempfile.TemporaryFile()
    started_at = time.time()
    try:
        identity_kwargs = _execution_identity_kwargs(execution_user)
        process = subprocess.Popen(
            argv,
            env=environment,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=stdout_handle,
            stderr=stderr_handle,
            start_new_session=True,
            **identity_kwargs,
        )
    except (OSError, ValueError) as exc:
        stdout_handle.close()
        stderr_handle.close()
        return response_error(request_id, f"failed to start command: {exc}", version=version)

    operation_id = secrets.token_hex(8)
    with _ASYNC_EXEC_LOCK:
        _ASYNC_EXEC_PROCESSES[operation_id] = {
            "process": process,
            "argv": list(argv),
            "started_at": started_at,
            "deadline": started_at + timeout_seconds,
            "output_cap": output_cap,
            "stdout_handle": stdout_handle,
            "stderr_handle": stderr_handle,
        }
    return {
        "version": version,
        "request_id": request_id,
        "ok": True,
        "result": {"operation_id": operation_id, "started_at": started_at},
    }


def _async_exec_poll(
    request: dict[str, object],
    *,
    version: int,
) -> dict[str, object]:
    request_id = request["request_id"]
    assert isinstance(request_id, str)
    operation_id = request.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id:
        return response_error(request_id, "operation_id must be a non-empty string", version=version)
    cancel = request.get("cancel") is True

    with _ASYNC_EXEC_LOCK:
        entry = _ASYNC_EXEC_PROCESSES.get(operation_id)
        if entry is None:
            return response_error(request_id, "unknown or already-collected operation", version=version)
        process: subprocess.Popen = entry["process"]  # type: ignore[assignment]
        now = time.time()
        timed_out = False
        if cancel and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None and now > float(entry["deadline"]):
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            return {
                "version": version,
                "request_id": request_id,
                "ok": True,
                "result": {"operation_id": operation_id, "running": True, "elapsed_seconds": round(now - float(entry["started_at"]), 3)},
            }
        exit_code = process.returncode
        stdout_handle = entry["stdout_handle"]
        stderr_handle = entry["stderr_handle"]
        stdout_handle.seek(0)  # type: ignore[union-attr]
        stderr_handle.seek(0)  # type: ignore[union-attr]
        stdout_bytes = stdout_handle.read()  # type: ignore[union-attr]
        stderr_bytes = stderr_handle.read()  # type: ignore[union-attr]
        stdout_handle.close()  # type: ignore[union-attr]
        stderr_handle.close()  # type: ignore[union-attr]
        del _ASYNC_EXEC_PROCESSES[operation_id]

    stdout, stderr, truncated = _bounded_output(stdout_bytes, stderr_bytes, int(entry["output_cap"]))
    return {
        "version": version,
        "request_id": request_id,
        "ok": True,
        "result": {
            "operation_id": operation_id,
            "running": False,
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": timed_out,
            "output_truncated": truncated,
            "started_at": entry["started_at"],
            "finished_at": time.time(),
        },
    }


def _execute_command(
    request: dict[str, object],
    *,
    run: Callable[..., subprocess.CompletedProcess[bytes]],
    max_output_bytes: int,
    execution_user: str | None,
    version: int,
) -> dict[str, object]:
    request_id = request["request_id"]
    assert isinstance(request_id, str)
    try:
        argv, environment, cwd, timeout_seconds, output_cap = _validated_exec_request(
            request, max_output_bytes=max_output_bytes, execution_user=execution_user
        )
    except ProtocolError as exc:
        return response_error(request_id, str(exc), version=version)

    started_at = time.time()
    try:
        identity_kwargs = _execution_identity_kwargs(execution_user)
        completed = run(
            argv,
            env=environment,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
            **identity_kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        stdout, stderr, truncated = _bounded_output(exc.stdout, exc.stderr, output_cap)
        return _success_response(
            request_id,
            exit_code=None,
            stdout=stdout,
            stderr=stderr,
            timed_out=True,
            output_truncated=truncated,
            started_at=started_at,
            version=version,
        )
    except (OSError, ProtocolError) as exc:
        return response_error(request_id, f"could not execute guest command: {exc}", version=version)

    stdout, stderr, truncated = _bounded_output(completed.stdout, completed.stderr, output_cap)
    return _success_response(
        request_id,
        exit_code=completed.returncode,
        stdout=stdout,
        stderr=stderr,
        timed_out=False,
        output_truncated=truncated,
        started_at=started_at,
        version=version,
    )


def _read_file(
    request: dict[str, object], *, allowed_paths: tuple[Path, ...], max_file_bytes: int, version: int
) -> dict[str, object]:
    request_id = _request_id(request)
    path = _approved_path(request.get("path"), allowed_paths, require_existing=True)
    if path.is_dir():
        raise ProtocolError("read_file requires a regular file")
    # Open once and stat the open descriptor, then bound the read: a writer
    # growing the file after the first stat can no longer inflate the slurp
    # beyond the configured transfer limit (audit M10).
    with path.open("rb") as source:
        stat_result = os.fstat(source.fileno())
        if stat_result.st_size > max_file_bytes:
            raise ProtocolError("guest file exceeds configured file-transfer limit")
        content = source.read(max_file_bytes + 1)
    if len(content) > max_file_bytes:
        raise ProtocolError("guest file exceeds configured file-transfer limit")
    return _result_response(
        request_id,
        {
            **_file_metadata(path, checksum=True),
            "content_base64": base64.b64encode(content).decode("ascii"),
        },
        version=version,
    )


def _write_file(
    request: dict[str, object],
    *,
    allowed_paths: tuple[Path, ...],
    max_file_bytes: int,
    execution_user: str | None,
    version: int,
) -> dict[str, object]:
    request_id = _request_id(request)
    path = _approved_path(request.get("path"), allowed_paths, require_existing=False)
    encoded = request.get("content_base64")
    if not isinstance(encoded, str):
        raise ProtocolError("content_base64 must be a string")
    try:
        content = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ProtocolError("content_base64 must be valid base64") from exc
    if len(content) > max_file_bytes:
        raise ProtocolError("guest file exceeds configured file-transfer limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mbox-", delete=False) as temporary:
        temporary.write(content)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary_path = Path(temporary.name)
    try:
        _chown_for_execution_user(temporary_path, execution_user)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return _result_response(request_id, _file_metadata(path, checksum=True), version=version)


def _stat_file(
    request: dict[str, object], *, allowed_paths: tuple[Path, ...], version: int
) -> dict[str, object]:
    request_id = _request_id(request)
    path = _approved_path(request.get("path"), allowed_paths, require_existing=True)
    checksum = request.get("checksum", False)
    if not isinstance(checksum, bool):
        raise ProtocolError("checksum must be boolean")
    return _result_response(request_id, _file_metadata(path, checksum=checksum), version=version)


def _list_directory(
    request: dict[str, object], *, allowed_paths: tuple[Path, ...], version: int
) -> dict[str, object]:
    request_id = _request_id(request)
    path = _approved_path(request.get("path"), allowed_paths, require_existing=True)
    if not path.is_dir():
        raise ProtocolError("listdir requires a directory")
    entries = [
        _file_metadata(item, checksum=False)
        for item in sorted(path.iterdir(), key=lambda item: item.name)[:MAX_LIST_ENTRIES]
    ]
    return _result_response(
        request_id,
        {"entries": entries, "truncated": len(list(path.iterdir())) > MAX_LIST_ENTRIES},
        version=version,
    )


def _make_directory(
    request: dict[str, object],
    *,
    allowed_paths: tuple[Path, ...],
    execution_user: str | None,
    version: int,
) -> dict[str, object]:
    request_id = _request_id(request)
    path = _approved_path(request.get("path"), allowed_paths, require_existing=False)
    parents = request.get("parents", True)
    if not isinstance(parents, bool):
        raise ProtocolError("parents must be boolean")
    path.mkdir(parents=parents, exist_ok=True)
    _chown_for_execution_user(path, execution_user)
    return _result_response(request_id, _file_metadata(path, checksum=False), version=version)


def _terminal_operation(
    request: dict[str, object],
    *,
    terminal_manager: TerminalManager,
    execution_user: str | None,
    version: int,
) -> dict[str, object]:
    request_id = _request_id(request)
    operation = request.get("op")
    if operation == "terminal_open":
        columns = request.get("columns", 80)
        rows = request.get("rows", 24)
        if not isinstance(columns, int) or isinstance(columns, bool) or not isinstance(rows, int) or isinstance(rows, bool):
            raise ProtocolError("terminal dimensions must be integers")
        session_id = terminal_manager.open(
            columns=columns,
            rows=rows,
            cwd=_validated_cwd(request.get("cwd")),
            execution_user=execution_user,
        )
        return _result_response(request_id, {"session_id": session_id}, version=version)
    session_id = request.get("session_id")
    if not isinstance(session_id, str):
        raise ProtocolError("terminal session identifier is invalid")
    if operation == "terminal_write":
        encoded = request.get("data_base64")
        if not isinstance(encoded, str):
            raise ProtocolError("terminal data_base64 must be text")
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ProtocolError("terminal data_base64 must be valid base64") from exc
        terminal_manager.write(session_id, data)
        return _result_response(request_id, {"accepted_bytes": len(data)}, version=version)
    if operation == "terminal_read":
        maximum_bytes = request.get("maximum_bytes", 65_536)
        if not isinstance(maximum_bytes, int) or isinstance(maximum_bytes, bool):
            raise ProtocolError("terminal maximum_bytes must be an integer")
        data, closed, exit_code = terminal_manager.read(session_id, maximum_bytes)
        return _result_response(
            request_id,
            {
                "data_base64": base64.b64encode(data).decode("ascii"),
                "closed": closed,
                "exit_code": exit_code,
            },
            version=version,
        )
    if operation == "terminal_resize":
        columns = request.get("columns")
        rows = request.get("rows")
        if not isinstance(columns, int) or isinstance(columns, bool) or not isinstance(rows, int) or isinstance(rows, bool):
            raise ProtocolError("terminal dimensions must be integers")
        terminal_manager.resize(session_id, columns, rows)
        return _result_response(request_id, {}, version=version)
    if operation == "terminal_close":
        terminal_manager.close(session_id)
        return _result_response(request_id, {}, version=version)
    raise ProtocolError("unsupported terminal operation")


def _request_id(request: dict[str, object]) -> str:
    request_id = request["request_id"]
    assert isinstance(request_id, str)
    return request_id


def _result_response(request_id: str, result: dict[str, object], *, version: int) -> dict[str, object]:
    return {"version": version, "request_id": request_id, "ok": True, "result": result}


def _approved_path(value: object, allowed_paths: tuple[Path, ...], *, require_existing: bool) -> Path:
    if not isinstance(value, str) or not value:
        raise ProtocolError("path must be a non-empty string")
    path = Path(value)
    if not path.is_absolute():
        raise ProtocolError("path must be absolute")
    resolved = path.resolve(strict=require_existing)
    roots = tuple(root.resolve(strict=False) for root in allowed_paths)
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ProtocolError("path is outside the configured guest file-operation roots")
    return resolved


def _file_metadata(path: Path, *, checksum: bool) -> dict[str, object]:
    stat_result = path.stat()
    result: dict[str, object] = {
        "path": str(path),
        "size_bytes": stat_result.st_size,
        "is_directory": path.is_dir(),
        "modified_at": stat_result.st_mtime,
    }
    if checksum and path.is_file():
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        result["sha256"] = digest.hexdigest()
    return result


def _chown_for_execution_user(path: Path, execution_user: str | None) -> None:
    if execution_user is None or os.geteuid() != 0:
        return
    account = pwd.getpwnam(execution_user)
    os.chown(path, account.pw_uid, account.pw_gid)


def handle_line(
    line: bytes,
    *,
    auth_token: str | None = None,
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    allowed_paths: tuple[Path, ...] = DEFAULT_ALLOWED_PATHS,
    execution_user: str | None = None,
    terminal_manager: TerminalManager | None = None,
) -> bytes:
    """Process one newline-free JSON frame and return exactly one response frame."""
    try:
        raw = json.loads(line.decode("utf-8"))
        if not check_auth(raw, auth_token):
            response = response_error(None, "authentication failed")
        else:
            request = validate_request(raw)
            response = execute_request(
                request,
                run=run,
                max_output_bytes=max_output_bytes,
                max_file_bytes=max_file_bytes,
                allowed_paths=allowed_paths,
                execution_user=execution_user,
                terminal_manager=terminal_manager,
            )
    except (UnicodeDecodeError, json.JSONDecodeError, ProtocolError) as exc:
        response = response_error(None, str(exc))
    return json.dumps(response, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def run_daemon(
    *,
    port_path: Path = DEFAULT_PORT_PATH,
    auth_token_file: Path | None = None,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    allowed_paths: tuple[Path, ...] = DEFAULT_ALLOWED_PATHS,
    execution_user: str | None = None,
    stop_event: Event | None = None,
) -> int:
    """Serve newline-framed requests from the dedicated QEMU virtio port."""
    if min(max_frame_bytes, max_output_bytes, max_file_bytes) < 1024:
        raise ValueError("frame, output, and file limits must be at least 1024 bytes")
    auth_token = load_auth_token(auth_token_file)
    event = stop_event or Event()
    terminal_manager = TerminalManager()
    try:
        while not event.is_set():
            try:
                with port_path.open("r+b", buffering=0) as channel:
                    _serve_channel(
                        channel,
                        event,
                        auth_token,
                        max_frame_bytes,
                        max_output_bytes,
                        max_file_bytes,
                        allowed_paths,
                        execution_user,
                        terminal_manager,
                    )
            except FileNotFoundError:
                print(
                    f"mbox-guest-execd: QEMU virtio port is unavailable: {port_path}",
                    file=sys.stderr,
                    flush=True,
                )
                event.wait(2.0)
            except OSError as exc:
                print(f"mbox-guest-execd: virtio channel error: {exc}", file=sys.stderr, flush=True)
                event.wait(1.0)
    finally:
        terminal_manager.close_all()
    return 0


def _write_frame(channel: BinaryIO, data: bytes) -> None:
    """Write one complete response frame to the virtio port.

    The port is opened unbuffered, so a single ``write`` may accept only part
    of a large frame — the guest kernel caps each virtio-console write — and a
    non-blocking port raises ``BlockingIOError`` mid-frame. Ignoring either
    truncates the response and desynchronises every later request/response
    pair (observed on Alpine, where whole-file reads above a few KiB failed).
    """
    view = memoryview(data)
    while view:
        try:
            written = channel.write(view)
        except BlockingIOError:
            select.select([], [channel], [], 1.0)
            continue
        if not written:
            raise OSError("virtio port accepted no response bytes")
        view = view[written:]


def _serve_channel(
    channel: BinaryIO,
    stop_event: Event,
    auth_token: str | None,
    max_frame_bytes: int,
    max_output_bytes: int,
    max_file_bytes: int,
    allowed_paths: tuple[Path, ...],
    execution_user: str | None,
    terminal_manager: TerminalManager,
) -> None:
    buffer = bytearray()
    while not stop_event.is_set():
        byte = channel.read(1)
        if not byte:
            return
        buffer.extend(byte)
        if len(buffer) > max_frame_bytes:
            response = (
                json.dumps(
                    response_error(None, "request frame exceeded configured limit"), separators=(",", ":")
                ).encode("utf-8")
                + b"\n"
            )
            _write_frame(channel, response)
            return
        if byte != b"\n":
            continue
        response = handle_line(
            bytes(buffer[:-1]),
            auth_token=auth_token,
            max_output_bytes=max_output_bytes,
            max_file_bytes=max_file_bytes,
            allowed_paths=allowed_paths,
            execution_user=execution_user,
            terminal_manager=terminal_manager,
        )
        _write_frame(channel, response)
        buffer.clear()


def _execution_identity_kwargs(execution_user: str | None) -> dict[str, int]:
    """Return subprocess identity arguments or refuse an impossible non-root impersonation."""
    if execution_user is None:
        return {}
    try:
        account = pwd.getpwnam(execution_user)
    except KeyError as exc:
        raise ProtocolError(f"configured execution user does not exist: {execution_user}") from exc
    if os.geteuid() == 0:
        # Python's subprocess accepts numeric IDs directly.  Passing numeric
        # strings instead is interpreted as an account/group *name* on recent
        # Python versions, which breaks real cloud guests with UID/GID 1000.
        return {"user": account.pw_uid, "group": account.pw_gid}
    if os.geteuid() != account.pw_uid:
        raise ProtocolError("guest command service is not permitted to switch to its configured user")
    return {}


def _validated_argv(value: object) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        raise ProtocolError("argv must be a non-empty list of non-empty strings")
    return list(value)


def _validated_environment(value: object, execution_user: str | None = None) -> dict[str, str]:
    """Merge validated caller overrides over the scrubbed service base."""
    environment = _base_environment(execution_user)
    if value is None:
        return environment
    if not isinstance(value, Mapping):
        raise ProtocolError("environment must be an object when provided")
    for key, item in value.items():
        if not isinstance(key, str) or not _ENVIRONMENT_KEY.fullmatch(key):
            raise ProtocolError("environment contains an invalid variable name")
        if not isinstance(item, str):
            raise ProtocolError("environment values must be strings")
        environment[key] = item
    return environment


def _validated_cwd(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ProtocolError("cwd must be a non-empty string when provided")
    return value


def _validated_timeout(value: object) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ProtocolError("timeout_seconds must be a number")
    timeout = float(value)
    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise ProtocolError(f"timeout_seconds must be greater than zero and at most {MAX_TIMEOUT_SECONDS:g}")
    return timeout


def _bounded_output(stdout: bytes | None, stderr: bytes | None, cap: int) -> tuple[str, str, bool]:
    raw_stdout = stdout or b""
    raw_stderr = stderr or b""
    combined = raw_stdout + raw_stderr
    truncated = len(combined) > cap
    raw_stdout = raw_stdout[:cap]
    remaining = max(0, cap - len(raw_stdout))
    raw_stderr = raw_stderr[:remaining]
    return (
        raw_stdout.decode("utf-8", errors="replace"),
        raw_stderr.decode("utf-8", errors="replace"),
        truncated,
    )


def _success_response(
    request_id: str,
    *,
    exit_code: int | None,
    stdout: str,
    stderr: str,
    timed_out: bool,
    output_truncated: bool,
    started_at: float,
    version: int,
) -> dict[str, object]:
    return {
        "version": version,
        "request_id": request_id,
        "ok": True,
        "result": {
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": timed_out,
            "output_truncated": output_truncated,
            "started_at": started_at,
            "finished_at": time.time(),
        },
    }


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for service managers."""
    parser = argparse.ArgumentParser(description="Serve the private Machinebox guest RPC port.")
    parser.add_argument("--port", type=Path, default=DEFAULT_PORT_PATH)
    parser.add_argument(
        "--auth-token-file",
        type=Path,
        default=None,
        help="file containing the required shared secret; required for authenticated hosts, "
        "otherwise /etc/mbox-guest-utils/auth-token is used when present",
    )
    parser.add_argument(
        "--user", default="agent", help="account used for executed commands and written files"
    )
    parser.add_argument("--max-frame-bytes", type=int, default=DEFAULT_MAX_FRAME_BYTES)
    parser.add_argument("--max-output-bytes", type=int, default=DEFAULT_MAX_OUTPUT_BYTES)
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES)
    parser.add_argument("--allowed-path", type=Path, action="append", default=[])
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the guest service under the installed init-system adapter."""
    args = build_parser().parse_args(arguments)
    allowed_paths = tuple(args.allowed_path) if args.allowed_path else DEFAULT_ALLOWED_PATHS
    stop_event = Event()

    def request_stop(signum: int, frame: object) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    return run_daemon(
        port_path=args.port,
        auth_token_file=args.auth_token_file,
        max_frame_bytes=args.max_frame_bytes,
        max_output_bytes=args.max_output_bytes,
        max_file_bytes=args.max_file_bytes,
        allowed_paths=allowed_paths,
        execution_user=args.user,
        stop_event=stop_event,
    )


if __name__ == "__main__":
    raise SystemExit(main())
