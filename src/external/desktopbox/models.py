"""Typed contracts for the container sandbox.

These names deliberately mirror the machinebox contracts the bridge already
uses, so aira's call sites do not change when the QEMU backend goes away.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class MachineState(StrEnum):
    ABSENT = "absent"
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    FAILED = "failed"


class NetworkMode(StrEnum):
    NONE = "none"
    BRIDGE = "bridge"
    HOST = "host"
    # The QEMU-era name the bridge still builds for "internet on": QEMU's user
    # networking was NAT, and a container's bridge network is the same thing.
    # It exists so the default settings path does not raise AttributeError.
    USER = "user"


class DisplayKind(StrEnum):
    HEADLESS = "headless"
    VNC = "vnc"


@dataclass(frozen=True, slots=True)
class DisplayConfig:
    kind: DisplayKind = DisplayKind.HEADLESS
    width: int = 1280
    height: int = 800


@dataclass(frozen=True, slots=True)
class CommandResult:
    command: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    started_at: float
    finished_at: float
    transport: str = "container-exec"
    timed_out: bool = False
    output_truncated: bool = False

    @property
    def duration_seconds(self) -> float:
        return round(self.finished_at - self.started_at, 3)


@dataclass(frozen=True, slots=True)
class Screenshot:
    png_bytes: bytes
    width: int
    height: int
    captured_at: float


@dataclass(frozen=True, slots=True)
class PreviewFrame:
    png_bytes: bytes
    width: int
    height: int
    captured_at: float
    changed: bool
    sequence: int


@dataclass(frozen=True, slots=True)
class GuestFileInfo:
    path: str
    size: int
    mode: str = ""
    mtime: float = 0.0
    checksum: str | None = None


@dataclass(frozen=True, slots=True)
class MachineSpec:
    """Everything the bridge needs to describe a sandbox.

    VM-only fields are accepted and ignored so the existing construction site in
    the bridge keeps working; only the ones a container can honour are mapped.
    """

    name: str
    image: str = "aira/desktop:latest"
    machine_id: str | None = None
    work_dir: Path = Path("/tmp/aira-machine")
    memory_mb: int = 2048
    cpus: int = 2
    network: NetworkMode = NetworkMode.BRIDGE
    display: DisplayConfig = field(default_factory=DisplayConfig)
    labels: Mapping[str, str] = field(default_factory=dict)
    description: str = ""
    shm_size_mb: int = 1024
    start_url: str = "about:blank"
    # An image not built from this repo's Containerfile is not this sandbox, and
    # nothing about it is guaranteed: the stand-in one used in development has no
    # window manager, so it serves a blank desktop that answers ping. Starting on
    # one is a deliberate, visible act.
    allow_unverified_image: bool = False
    env: Mapping[str, str] = field(default_factory=dict)
    # accepted from the VM-era call site, deliberately unused
    disk_image: Any = None
    disk_mode: Any = None
    qemu_binary: str = ""
    acceleration: Any = None
    command_transport: Any = None
    guest_utils: Any = None
    guest_policy: Any = None
    guest_compatibility: Any = None
    guest_bootstrap: Any = None
    ssh: Any = None
    guest_agent: Any = None
    extra_qemu_args: tuple[str, ...] = ()
    boot_iso: Any = None
    bridge_interface: str | None = None
    host_forwards: tuple[tuple[str, int, int], ...] = ()
    gui: bool = False
    max_output_bytes: int = 1024 * 1024
    cleanup_work_dir: bool = False

    @property
    def socket_dir(self) -> Path:
        return Path(self.work_dir) / "channel"

    @property
    def socket_path(self) -> Path:
        return self.socket_dir / "desktop.sock"


class DisplayStream:
    """Capture loop shared by every subscriber of one machine.

    Replaces the QMP display worker: one thread polls the control channel,
    hashes frames to mark changes, and fans them out to bounded mailboxes.
    """

    def __init__(self, capture, *, minimum_interval_seconds: float = 0.2) -> None:
        self._capture = capture
        self._interval = max(0.05, minimum_interval_seconds)
        self._lock = threading.Lock()
        self._subscribers: list[_Mailbox] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._sequence = 0
        self._last_digest = b""

    def subscribe(self) -> "_Mailbox":
        mailbox = _Mailbox()
        with self._lock:
            self._subscribers.append(mailbox)
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="desktop-display", daemon=True)
                self._thread.start()
        return mailbox

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if not self._subscribers:
                    self._stop.set()
                    return
            try:
                png, width, height = self._capture()
            except Exception:
                time.sleep(self._interval)
                continue
            digest = hashlib.blake2b(png, digest_size=8).digest()
            changed = digest != self._last_digest
            self._last_digest = digest
            self._sequence += 1
            frame = PreviewFrame(
                png_bytes=png, width=width, height=height,
                captured_at=time.time(), changed=changed, sequence=self._sequence,
            )
            with self._lock:
                for mailbox in list(self._subscribers):
                    mailbox.offer(frame)
            time.sleep(self._interval)

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._subscribers.clear()


class _Mailbox:
    """Bounded single-consumer queue; the newest frame wins."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._frame: PreviewFrame | None = None
        self._closed = False

    def offer(self, frame: PreviewFrame) -> None:
        with self._condition:
            self._frame = frame
            self._condition.notify_all()

    def get(self, timeout: float) -> PreviewFrame:
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._frame is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._closed:
                    raise TimeoutError("no display frame")
                self._condition.wait(remaining)
            frame, self._frame = self._frame, None
            return frame

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()


def iter_command_output(chunks: Iterator[tuple[str, str]]) -> Iterator[tuple[str, str]]:
    return chunks
