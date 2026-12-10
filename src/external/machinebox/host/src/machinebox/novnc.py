"""Loopback-only noVNC inspection sidecar for temporary Machinebox sessions."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass

from .capabilities import check_host_dependencies
from .diagnostics import ArtifactStore
from .errors import BackendUnavailableError, MachineStartError


@dataclass(frozen=True, slots=True)
class NoVNCInspection:
    """One locally bound noVNC endpoint owned by a temporary inspection session."""

    url: str
    listen_host: str
    listen_port: int
    target_host: str
    target_port: int


class NoVNCProxy:
    """Own a loopback noVNC/websockify process and its diagnostic logs."""

    def __init__(self, inspection: NoVNCInspection, process: subprocess.Popen[bytes], artifacts: ArtifactStore) -> None:
        self.inspection = inspection
        self._process = process
        self._artifacts = artifacts

    @classmethod
    def start(
        cls,
        *,
        target_host: str,
        target_port: int,
        artifacts: ArtifactStore,
    ) -> NoVNCProxy:
        """Start a local browser bridge to an already loopback-bound VNC endpoint."""
        report = check_host_dependencies()
        values = {item.name: item for item in report.dependencies}
        proxy = values["novnc_proxy"]
        websockify = values["websockify"]
        assets = values["novnc_assets"]
        if not proxy.available and not (websockify.available and assets.available):
            raise BackendUnavailableError(
                "Browser inspection requires novnc_proxy, or websockify plus noVNC static assets. "
                "Run 'machinebox doctor' for detected host dependencies, or use inspect --gui."
            )
        listen_port = _find_loopback_port()
        if proxy.available:
            command = [
                str(proxy.path),
                "--listen",
                f"127.0.0.1:{listen_port}",
                "--vnc",
                f"{target_host}:{target_port}",
            ]
        else:
            assert websockify.path is not None and assets.path is not None
            command = [
                str(websockify.path),
                "--web",
                str(assets.path),
                f"127.0.0.1:{listen_port}",
                f"{target_host}:{target_port}",
            ]
        logs = artifacts.root
        logs.mkdir(parents=True, exist_ok=True)
        stdout = (logs / "novnc-stdout.log").open("ab", buffering=0)
        stderr = (logs / "novnc-stderr.log").open("ab", buffering=0)
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=_private_umask,
            )
        except OSError as exc:
            stdout.close()
            stderr.close()
            raise MachineStartError(f"Could not start the noVNC inspection proxy: {exc}") from exc
        time.sleep(0.1)
        if process.poll() is not None:
            stdout.close()
            stderr.close()
            raise MachineStartError("noVNC inspection proxy exited during startup; inspect novnc-stderr.log.")
        inspection = NoVNCInspection(
            url=f"http://127.0.0.1:{listen_port}/vnc.html?autoconnect=true",
            listen_host="127.0.0.1",
            listen_port=listen_port,
            target_host=target_host,
            target_port=target_port,
        )
        artifacts.write_json("novnc-inspection.json", {"command": command, "url": inspection.url})
        artifacts.append_event("novnc.started", url=inspection.url, target_port=target_port)
        return cls(inspection, process, artifacts)

    def stop(self, timeout_seconds: float = 5.0) -> None:
        """Stop only the process group started for this inspection proxy."""
        if self._process.poll() is not None:
            return
        try:
            os.killpg(self._process.pid, signal.SIGTERM)
            self._process.wait(timeout=timeout_seconds)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self._artifacts.append_event("novnc.stopped", return_code=self._process.poll())


def _find_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _private_umask() -> None:
    os.umask(0o077)
