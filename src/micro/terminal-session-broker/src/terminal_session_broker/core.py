"""Chat-scoped real Unix PTY sessions and bounded read-only preview streams."""

from __future__ import annotations

import os
import pty
import select
import signal
import subprocess
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class TerminalState(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class TerminalSession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    chat_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    machine_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    state: TerminalState = TerminalState.CONNECTED
    output_sequence: int = Field(default=0, ge=0)
    columns: int = Field(default=80, ge=1)
    rows: int = Field(default=24, ge=1)


class TerminalPreview(BaseModel):
    """A read-only raw terminal scrollback projection for sidebar rendering."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    output_sequence: int
    data: bytes


class TerminalBrokerError(ValueError):
    pass


class TerminalSessionBroker:
    """Owns PTY processes; `preview()` can never send input to a terminal."""

    def __init__(self, *, maximum_scrollback_bytes: int = 262_144) -> None:
        if maximum_scrollback_bytes <= 0:
            raise ValueError("maximum_scrollback_bytes must be positive")
        self._maximum_scrollback_bytes = maximum_scrollback_bytes
        self._sessions: dict[str, TerminalSession] = {}
        self._masters: dict[str, int] = {}
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._scrollback: dict[str, bytes] = {}

    def connect(self, session_id: str, chat_id: str, machine_id: str, *, shell: str = "/bin/bash") -> TerminalSession:
        if session_id in self._sessions:
            raise TerminalBrokerError("duplicate terminal session")
        if any(item.chat_id == chat_id and item.state is TerminalState.CONNECTED for item in self._sessions.values()):
            raise TerminalBrokerError("chat already has a connected terminal")
        master, slave = pty.openpty()
        process = subprocess.Popen([shell], stdin=slave, stdout=slave, stderr=slave, close_fds=True, preexec_fn=os.setsid)
        os.close(slave)
        os.set_blocking(master, False)
        session = TerminalSession(session_id=session_id, chat_id=chat_id, machine_id=machine_id)
        self._sessions[session_id] = session
        self._masters[session_id] = master
        self._processes[session_id] = process
        self._scrollback[session_id] = b""
        return session

    def write(self, session_id: str, data: bytes) -> None:
        """The sole input-capable API, used only by the header terminal overlay."""
        session = self._connected(session_id)
        if data:
            os.write(self._masters[session.session_id], data)

    def read(self, session_id: str, maximum_bytes: int = 65_536) -> bytes:
        """Drain available PTY bytes and retain a bounded raw scrollback mirror."""
        session = self._connected(session_id)
        ready, _, _ = select.select([self._masters[session.session_id]], [], [], 0)
        if not ready:
            return b""
        try:
            data = os.read(self._masters[session.session_id], maximum_bytes)
        except BlockingIOError:
            return b""
        if data:
            self._append_scrollback(session_id, data)
            self.receive_output(session_id, session.output_sequence + 1)
        return data

    def preview(self, session_id: str, maximum_bytes: int | None = None) -> TerminalPreview:
        """Return output-only scrollback. This method has no input or resize capability."""
        self._connected(session_id)
        self.read(session_id)
        payload = self._scrollback[session_id]
        if maximum_bytes is not None:
            if maximum_bytes <= 0:
                raise ValueError("maximum_bytes must be positive")
            payload = payload[-maximum_bytes:]
        return TerminalPreview(session_id=session_id, output_sequence=self._sessions[session_id].output_sequence, data=payload)

    def receive_output(self, session_id: str, output_sequence: int) -> TerminalSession:
        session = self._connected(session_id)
        if output_sequence != session.output_sequence + 1:
            raise TerminalBrokerError("terminal output sequence must be contiguous")
        session = session.model_copy(update={"output_sequence": output_sequence})
        self._sessions[session_id] = session
        return session

    def resize(self, session_id: str, columns: int, rows: int) -> TerminalSession:
        import fcntl
        import struct
        import termios

        session = self._connected(session_id)
        fcntl.ioctl(self._masters[session_id], termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
        os.killpg(self._processes[session_id].pid, signal.SIGWINCH)
        session = session.model_copy(update={"columns": columns, "rows": rows})
        self._sessions[session_id] = session
        return session

    def disconnect(self, session_id: str) -> TerminalSession:
        session = self._connected(session_id)
        process = self._processes.pop(session_id)
        os.close(self._masters.pop(session_id))
        process.terminate()
        session = session.model_copy(update={"state": TerminalState.DISCONNECTED})
        self._sessions[session_id] = session
        return session

    def _append_scrollback(self, session_id: str, data: bytes) -> None:
        self._scrollback[session_id] = (self._scrollback[session_id] + data)[-self._maximum_scrollback_bytes :]

    def _connected(self, session_id: str) -> TerminalSession:
        session = self._sessions.get(session_id)
        if session is None or session.state is not TerminalState.CONNECTED:
            raise TerminalBrokerError("terminal session is not connected")
        return session
