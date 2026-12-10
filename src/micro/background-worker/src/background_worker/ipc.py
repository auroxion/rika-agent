"""Owner-only Unix-domain IPC primitives for Aira’s optional detached local worker."""
from __future__ import annotations

import json
import os
import socket
import stat
from pathlib import Path
from collections.abc import Callable
from typing import Any

_MAX_FRAME_BYTES = 8 * 1024


class WorkerIpcError(RuntimeError):
    """Base class for expected owner-only worker IPC failures."""


class WorkerIpcPolicyError(WorkerIpcError):
    """Raised when IPC path ownership, type, or permissions are unsafe."""


def _secure_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise WorkerIpcPolicyError("background worker IPC directory is unsafe")
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError as exc:
            raise WorkerIpcPolicyError("could not secure background worker IPC directory") from exc
    return path


def socket_path(data_dir: str | Path) -> Path:
    root = Path(data_dir).expanduser().resolve()
    return _secure_directory(root / "worker") / "control.sock"


def _remove_existing_socket(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise WorkerIpcPolicyError("could not inspect background worker control socket") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISSOCK(metadata.st_mode):
        raise WorkerIpcPolicyError("refusing to remove a non-socket background worker control path")
    if os.name == "posix" and (metadata.st_uid != os.getuid() or metadata.st_mode & 0o077):
        raise WorkerIpcPolicyError("background worker control socket has unsafe ownership or permissions")
    path.unlink()


def _verify_socket(path: Path) -> None:
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise WorkerIpcError("background worker control socket is unavailable") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISSOCK(metadata.st_mode):
        raise WorkerIpcPolicyError("background worker control endpoint is not a socket")
    if os.name == "posix" and (metadata.st_uid != os.getuid() or metadata.st_mode & 0o077):
        raise WorkerIpcPolicyError("background worker control socket has unsafe ownership or permissions")


class OwnerOnlyControlServer:
    """One-request-at-a-time JSON control endpoint bound only for the local user."""

    def __init__(self, data_dir: str | Path) -> None:
        self.path = socket_path(data_dir)
        self._socket: socket.socket | None = None

    def bind(self) -> None:
        _remove_existing_socket(self.path)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.path))
            if os.name == "posix":
                os.chmod(self.path, 0o600)
            listener.listen(4)
            listener.settimeout(0.25)
            _verify_socket(self.path)
            self._socket = listener
        except BaseException:
            listener.close()
            self.path.unlink(missing_ok=True)
            raise

    def serve_once(self, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> bool:
        if self._socket is None:
            raise WorkerIpcError("background worker control server is not bound")
        try:
            connection, _address = self._socket.accept()
        except TimeoutError:
            return False
        with connection:
            connection.settimeout(2.0)
            frame = connection.recv(_MAX_FRAME_BYTES + 1)
            if not frame or len(frame) > _MAX_FRAME_BYTES:
                response: dict[str, Any] = {"ok": False, "code": "validation"}
            else:
                try:
                    request = json.loads(frame.decode("utf-8"))
                    if not isinstance(request, dict):
                        raise ValueError("request")
                    response = handler(request)
                    if not isinstance(response, dict):
                        raise ValueError("response")
                except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
                    response = {"ok": False, "code": "validation"}
                except WorkerIpcError:
                    response = {"ok": False, "code": "policy_denied"}
                except Exception:
                    response = {"ok": False, "code": "internal"}
            encoded = json.dumps(response, separators=(",", ":")).encode("utf-8")
            connection.sendall(encoded[:_MAX_FRAME_BYTES])
        return True

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        if self.path.exists() or self.path.is_symlink():
            _remove_existing_socket(self.path)


def request(data_dir: str | Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Send one bounded command to the owner-only worker control socket."""
    path = socket_path(data_dir)
    _verify_socket(path)
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_FRAME_BYTES:
        raise WorkerIpcError("background worker control request is too large")
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(2.0)
        client.connect(str(path))
        client.sendall(encoded)
        response = client.recv(_MAX_FRAME_BYTES + 1)
    except OSError as exc:
        raise WorkerIpcError("background worker control endpoint is unavailable") from exc
    finally:
        client.close()
    if not response or len(response) > _MAX_FRAME_BYTES:
        raise WorkerIpcError("background worker control response is invalid")
    try:
        decoded = json.loads(response.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkerIpcError("background worker control response is invalid") from exc
    if not isinstance(decoded, dict):
        raise WorkerIpcError("background worker control response is invalid")
    return decoded
