"""Capability discovery must describe the box it is running on, not its config.

Computer use runs inside the sandbox, so a bridge with no engine cannot do it even
though the module is enabled. These tests cover the probe that decides it: a
missing socket, a socket file left behind by a dead engine, and a live one.
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE_DIR))

from aira_backend import sandbox_socket_available, sandbox_socket_report  # noqa: E402


def test_a_missing_socket_is_not_available(tmp_path: Path) -> None:
    missing = tmp_path / "engine.sock"
    assert sandbox_socket_available(missing) is False
    available, reason = sandbox_socket_report(missing)
    assert available is False
    assert "no sandbox socket" in reason


def test_a_socket_file_with_no_engine_behind_it_is_not_available(tmp_path: Path) -> None:
    """A killed engine leaves its socket file behind; existence proves nothing."""
    stale = tmp_path / "engine.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(stale))
    server.close()  # the file stays, the listener is gone
    assert sandbox_socket_available(stale) is False
    available, reason = sandbox_socket_report(stale)
    assert available is False
    assert "did not answer" in reason


def test_a_live_engine_is_available(tmp_path: Path) -> None:
    live = tmp_path / "engine.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(live))
    server.listen(1)
    try:
        assert sandbox_socket_available(live) is True
        available, reason = sandbox_socket_report(live)
        assert available is True
        assert "reachable" in reason
    finally:
        server.close()


def test_no_configured_socket_is_not_available() -> None:
    assert sandbox_socket_available("") is False
