"""Detached durable worker loop built only on leased, explicitly retriable local jobs."""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from desktop_store import DesktopStore
from resilience_kit import ConnectivitySupervisor, ExecutionResult, RetryCoordinator

from .ipc import OwnerOnlyControlServer


class BackgroundWorkerError(RuntimeError):
    """Raised for expected detached background-worker policy failures."""


RetryExecutor = Callable[[Any], ExecutionResult | None]


@dataclass(slots=True)
class BackgroundWorker:
    """Drain only explicit leased retries while accepting bounded local control commands."""

    data_dir: str
    store: DesktopStore
    executor: RetryExecutor
    connectivity: ConnectivitySupervisor
    worker_id: str
    poll_interval_seconds: float = 0.25
    _stop: threading.Event = field(init=False, default_factory=threading.Event)
    _server: OwnerOnlyControlServer = field(init=False)
    _coordinator: RetryCoordinator = field(init=False)

    def __post_init__(self) -> None:
        if not 0.05 <= self.poll_interval_seconds <= 5.0:
            raise BackgroundWorkerError("background worker poll interval is outside the safe range")
        self._server = OwnerOnlyControlServer(self.data_dir)
        self._coordinator = RetryCoordinator(self.store, self.connectivity, worker_id=self.worker_id)

    @property
    def socket_path(self):
        return self._server.path

    def run(self) -> None:
        self._server.bind()
        try:
            while not self._stop.is_set():
                self._server.serve_once(self._handle_control)
                self.connectivity.poll()
                self._coordinator.drain(self.executor)
        finally:
            self._server.close()

    def stop(self) -> None:
        self._stop.set()

    def _handle_control(self, payload: dict[str, Any]) -> dict[str, Any]:
        command = payload.get("command")
        if command == "status":
            return {
                "ok": True,
                "state": "stopping" if self._stop.is_set() else "running",
                "worker_id": self._coordinator.worker_id,
                "connectivity": str(self.connectivity.state),
            }
        if command == "stop":
            self._stop.set()
            return {"ok": True, "state": "stopping"}
        return {"ok": False, "code": "validation"}
