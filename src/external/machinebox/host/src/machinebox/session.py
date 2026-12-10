"""Bound guest sessions with execution limits and optional file transfer."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from .errors import BackendUnavailableError, GuestCommandError, GuestNotReadyError
from .machine import VirtualMachine
from .models import Command, CommandResult
from .transports import SSHTransport


class Session:
    """A readiness-checked synchronous session bound to one running machine.

    A session enforces a finite command timeout and a total captured-output
    cap. It does not silently reroute commands to the host.
    """

    def __init__(
        self,
        machine: VirtualMachine,
        *,
        default_timeout_seconds: float = 60.0,
        max_output_bytes: int | None = None,
    ) -> None:
        if default_timeout_seconds <= 0:
            raise GuestCommandError("default_timeout_seconds must be positive.")
        self.machine = machine
        self.default_timeout_seconds = default_timeout_seconds
        self.max_output_bytes = max_output_bytes or machine.spec.max_output_bytes
        if self.max_output_bytes < 1024:
            raise GuestCommandError("max_output_bytes must be at least 1024.")

    def __enter__(self) -> Session:
        self.machine.wait_for_command_transport(timeout_seconds=self.default_timeout_seconds)
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def exec(
        self,
        command: Command,
        *,
        timeout_seconds: float | None = None,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run a bounded command inside the guest and annotate truncation."""
        result = self.machine.run(
            command,
            timeout_seconds=timeout_seconds or self.default_timeout_seconds,
            environment=environment,
            cwd=cwd,
        )
        return self._apply_output_cap(result)

    def upload(
        self, local_path: Path, guest_path: str, *, timeout_seconds: float | None = None
    ) -> None:
        """Upload a regular local file through the explicitly configured SSH transport."""
        source = Path(local_path).expanduser().resolve()
        if not source.is_file():
            raise GuestCommandError(f"Upload source is not a regular file: {source}")
        self._scp(source, guest_path, upload=True, timeout_seconds=timeout_seconds)

    def download(
        self, guest_path: str, local_path: Path, *, timeout_seconds: float | None = None
    ) -> None:
        """Download a guest file through SSH into a caller-owned local path."""
        destination = Path(local_path).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._scp(destination, guest_path, upload=False, timeout_seconds=timeout_seconds)

    def _scp(
        self, local_path: Path, guest_path: str, *, upload: bool, timeout_seconds: float | None
    ) -> None:
        transport = self.machine._transport
        if not isinstance(transport, SSHTransport):
            raise GuestNotReadyError(
                "File transfer currently requires MachineSpec.ssh and the SSH guest transport."
            )
        scp = shutil.which("scp")
        if not scp:
            raise BackendUnavailableError(
                "The system OpenSSH client 'scp' is not available on PATH."
            )
        config = transport.config
        argv = [scp, "-P", str(config.port), "-o", "BatchMode=yes"]
        if config.private_key_path:
            argv.extend(["-i", str(config.private_key_path)])
        if config.known_hosts_path:
            argv.extend(["-o", f"UserKnownHostsFile={config.known_hosts_path}"])
        if not config.strict_host_key_checking:
            argv.extend(["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"])
        remote = f"{config.user}@{config.host}:{guest_path}"
        argv.extend([str(local_path), remote] if upload else [remote, str(local_path)])
        try:
            completed = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout_seconds or self.default_timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GuestCommandError(f"SCP file transfer failed: {exc}") from exc
        if completed.returncode:
            raise GuestCommandError(
                f"SCP file transfer exited with {completed.returncode}: "
                f"{completed.stderr.decode('utf-8', errors='replace').strip()}"
            )

    def _apply_output_cap(self, result: CommandResult) -> CommandResult:
        stdout = result.stdout.encode("utf-8", errors="replace")
        stderr = result.stderr.encode("utf-8", errors="replace")
        total = len(stdout) + len(stderr)
        if total <= self.max_output_bytes:
            return result
        remaining = self.max_output_bytes
        limited_stdout = stdout[:remaining]
        remaining -= len(limited_stdout)
        limited_stderr = stderr[: max(0, remaining)]
        marker = "\n[output truncated by machinebox]\n"
        return CommandResult(
            command=result.command,
            exit_code=result.exit_code,
            stdout=limited_stdout.decode("utf-8", errors="replace") + marker,
            stderr=limited_stderr.decode("utf-8", errors="replace"),
            started_at=result.started_at,
            finished_at=result.finished_at,
            transport=result.transport,
            timed_out=result.timed_out,
            output_truncated=True,
        )


class AsyncSession:
    """Async wrapper around :class:`Session` for asyncio applications."""

    def __init__(self, session: Session) -> None:
        self.session = session

    async def __aenter__(self) -> AsyncSession:
        await asyncio.to_thread(self.session.__enter__)
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await asyncio.to_thread(self.session.__exit__, exc_type, exc, traceback)

    async def exec(
        self,
        command: Command,
        *,
        timeout_seconds: float | None = None,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Execute a bounded guest command without blocking the event loop."""
        return await asyncio.to_thread(
            self.session.exec,
            command,
            timeout_seconds=timeout_seconds,
            environment=environment,
            cwd=cwd,
        )

    async def upload(
        self, local_path: Path, guest_path: str, *, timeout_seconds: float | None = None
    ) -> None:
        """Upload without blocking the event loop."""
        await asyncio.to_thread(
            self.session.upload,
            local_path,
            guest_path,
            timeout_seconds=timeout_seconds,
        )

    async def download(
        self, guest_path: str, local_path: Path, *, timeout_seconds: float | None = None
    ) -> None:
        """Download without blocking the event loop."""
        await asyncio.to_thread(
            self.session.download,
            guest_path,
            local_path,
            timeout_seconds=timeout_seconds,
        )
