"""Single-owner connectivity state for one provider profile."""

from __future__ import annotations

import selectors
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class ConnectivityState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    RECONNECTING = "reconnecting"


class HealthProbe(Protocol):
    def __call__(self) -> bool: ...


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


ConnectivityListener = Callable[[ConnectivityState, ConnectivityState, str], None]


@dataclass(slots=True)
class ConnectivitySupervisor:
    """Coordinates one profile's connectivity observations.

    OS events are intentionally treated as *hints*: only the injected health
    probe may mark a profile online.  This avoids declaring connectivity after
    a link change that lacks DNS, captive-portal clearance, or provider reach.
    `poll` is called by the provider orchestration loop at a low frequency.
    """

    health_probe: HealthProbe
    probe_interval_seconds: float = 15.0
    clock: MonotonicClock = time.monotonic
    initial_state: ConnectivityState = ConnectivityState.OFFLINE
    _state: ConnectivityState = field(init=False)
    _next_probe_at: float = field(init=False, default=0.0)
    _listeners: list[ConnectivityListener] = field(init=False, default_factory=list)
    _lock: threading.RLock = field(init=False, default_factory=threading.RLock)

    def __post_init__(self) -> None:
        if self.probe_interval_seconds <= 0:
            raise ValueError("probe_interval_seconds must be positive")
        self._state = self.initial_state

    @property
    def state(self) -> ConnectivityState:
        with self._lock:
            return self._state

    def subscribe(self, listener: ConnectivityListener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def on_os_network_event(self, link_available: bool) -> ConnectivityState:
        """Consume an OS link event without performing an immediate probe."""
        now = self.clock()
        if not link_available:
            self._transition(ConnectivityState.OFFLINE, "os_link_down")
            with self._lock:
                self._next_probe_at = now + self.probe_interval_seconds
            return self.state
        self._transition(ConnectivityState.RECONNECTING, "os_link_available")
        with self._lock:
            self._next_probe_at = now
        return self.state

    def poll(self, *, force: bool = False) -> ConnectivityState:
        """Run no more than one health probe per configured interval."""
        now = self.clock()
        with self._lock:
            if not force and now < self._next_probe_at:
                return self._state
            self._next_probe_at = now + self.probe_interval_seconds
        try:
            online = bool(self.health_probe())
        except Exception:
            online = False
        self._transition(ConnectivityState.ONLINE if online else ConnectivityState.OFFLINE, "health_probe")
        return self.state

    def _transition(self, target: ConnectivityState, reason: str) -> None:
        with self._lock:
            previous = self._state
            if previous == target:
                return
            self._state = target
            listeners = tuple(self._listeners)
        for listener in listeners:
            listener(previous, target, reason)


class LinuxNetlinkHintMonitor:
    """Linux RTNL link-event monitor that feeds `ConnectivitySupervisor` hints.

    It deliberately does not infer Internet reachability from carrier state;
    any event merely requests a reconnecting probe through the supervisor.
    This class is Linux-only and optional, preserving cross-platform callers.
    """

    _RTMGRP_LINK = 1

    def __init__(self, supervisor: ConnectivitySupervisor) -> None:
        if not hasattr(socket, "AF_NETLINK"):
            raise RuntimeError("Linux netlink is unavailable on this platform")
        self._supervisor = supervisor
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="aira-netlink-hints", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _run(self) -> None:
        try:
            sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE)
            sock.bind((0, self._RTMGRP_LINK))
            sock.setblocking(False)
        except OSError:
            return
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(sock, selectors.EVENT_READ)
                while not self._stop.is_set():
                    if not selector.select(timeout=0.5):
                        continue
                    try:
                        sock.recv(65535)
                    except OSError:
                        continue
                    self._supervisor.on_os_network_event(True)
        finally:
            sock.close()
