"""High-level agent-facing control of one direct-QEMU Linux virtual machine."""

from __future__ import annotations

import logging
import os
import stat
import time
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .control import QemuControl
from .diagnostics import ArtifactStore
from .display import QmpDisplay, QmpInput, X11HostInput
from .errors import DisplayError, GuestNotReadyError, MachineStateError
from .models import (
    Command,
    CommandResult,
    CommandTransport,
    DiskMode,
    GuestUtilsConfig,
    MachineSpec,
    MachineState,
    Screenshot,
)
from .overlays import create_qcow2_overlay, discard_overlay
from .qemu import QemuBackend, QemuRuntime
from .transports import GuestAgentTransport, GuestAsyncStatus, GuestTerminalRead, GuestTransport, GuestUtilsTransport, SSHTransport

if TYPE_CHECKING:
    from .session import AsyncSession, Session


_LOG = logging.getLogger("machinebox.vm")


def _debug(event: str, **fields: object) -> None:
    if os.environ.get("AIRA_DEBUG", "").strip().casefold() in {"1", "true", "yes"}:
        _LOG.debug("%s %s", event, " ".join(f"{key}={value}" for key, value in sorted(fields.items())))


class VirtualMachine:
    """Own one local QEMU guest and expose target-explicit automation methods.

    ``run`` always executes *inside the guest* via the selected transport. It
    deliberately does not offer a generic host-command method. Use explicit
    host-side orchestration in the calling application when necessary.
    """

    def __init__(self, spec: MachineSpec) -> None:
        self.spec = spec
        self.artifacts = ArtifactStore(spec.work_dir / "artifacts")
        self._backend = QemuBackend(spec, artifacts=self.artifacts)
        self._effective_disk: Path | None = None
        self._overlay_path: Path | None = None
        self._state = MachineState.NEW
        self._runtime: QemuRuntime | None = None
        self._transport = self._make_transport()
        self._input: QmpInput | None = None
        self._display: QmpDisplay | None = None
        self._display_stream = None
        self._control: QemuControl | None = None
        self._attached_runtime = False

    @classmethod
    def create(cls, spec: MachineSpec) -> VirtualMachine:
        """Create an unstarted machine controller from a typed specification."""
        return cls(spec)

    @classmethod
    def attach(cls, spec: MachineSpec, runtime: QemuRuntime, *, effective_disk: Path) -> VirtualMachine:
        """Adopt verified, private QEMU endpoints after process ownership was restarted.

        The caller must independently verify the persisted PID identity before this
        method is used.  This facade never fabricates a subprocess handle; stopping
        an attached machine requests QMP shutdown only, leaving confirmed-process
        cleanup to the managed lifecycle owner.
        """
        if runtime.qmp_socket_path.is_symlink() or not runtime.qmp_socket_path.exists():
            raise MachineStateError("Cannot attach a machine without its private QMP endpoint.")
        try:
            endpoint_stat = runtime.qmp_socket_path.stat()
        except OSError as error:
            raise MachineStateError("Cannot inspect the private QMP endpoint for attachment.") from error
        if not stat.S_ISSOCK(endpoint_stat.st_mode):
            raise MachineStateError("Cannot attach a machine through a non-socket QMP endpoint.")
        machine = cls(spec)
        machine._effective_disk = effective_disk
        machine._runtime = runtime
        machine._input = QmpInput(runtime.qmp_socket_path, width=spec.display.width, height=spec.display.height)
        machine._display = QmpDisplay(runtime.qmp_socket_path, machine.artifacts)
        machine._control = QemuControl(runtime.qmp_socket_path)
        machine._state = MachineState.RUNNING
        machine._attached_runtime = True
        machine.artifacts.append_event("machine.attached", runtime=runtime)
        return machine

    @property
    def state(self) -> MachineState:
        """Return the library-tracked lifecycle state."""
        return self._state

    @property
    def origin_disk(self) -> Path:
        """Return the declared source disk, never a managed write overlay."""
        return self.spec.disk_image

    @property
    def effective_disk(self) -> Path | None:
        """Return the disk currently used by QEMU, including a managed overlay."""
        return self._effective_disk

    @property
    def runtime(self) -> QemuRuntime | None:
        """Return allocated endpoints and actual KVM state after startup."""
        return self._runtime

    @property
    def process_id(self) -> int | None:
        """Return the owned QEMU PID after startup, for managed runtime records."""
        process = self._backend.process
        return process.pid if process is not None and process.poll() is None else None

    @property
    def control(self) -> QemuControl:
        """Return the VM-private QMP lifecycle control plane after startup."""
        if self._control is None or self._state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("QMP control requires a running or paused machine.")
        return self._control

    @property
    def command_transport_name(self) -> str | None:
        """Return the configured in-guest command transport, if any."""
        return self._transport.name if self._transport else None

    @property
    def input(self) -> QmpInput:
        """Return VM-scoped QMP input injection after the machine starts."""
        self._require_running()
        if self._input is None:
            raise DisplayError("The machine has no configured VM-scoped display input endpoint.")
        return self._input

    def start(self) -> VirtualMachine:
        """Start QEMU and initialize VM-scoped visual interfaces."""
        if self._state is MachineState.RUNNING:
            return self
        if self._state is not MachineState.NEW:
            raise MachineStateError(f"Cannot start a machine in state {self._state.value!r}.")
        self._state = MachineState.STARTING
        _debug("vm_start_requested", machine_id=self.spec.machine_id, memory_mb=self.spec.memory_mb, cpu_count=self.spec.cpus, disk_mode=self.spec.disk_mode.value, transport=self.command_transport_name)
        try:
            self._effective_disk = self._prepare_effective_disk()
            self._backend = QemuBackend(
                self.spec,
                artifacts=self.artifacts,
                disk_image=self._effective_disk,
            )
            self._runtime = self._backend.start()
            if self._transport is None:
                self._transport = self._make_transport()
            self._input = QmpInput(
                self._runtime.qmp_socket_path,
                width=self.spec.display.width,
                height=self.spec.display.height,
            )
            self._display = QmpDisplay(self._runtime.qmp_socket_path, self.artifacts)
            self._control = QemuControl(self._runtime.qmp_socket_path)
            self._state = MachineState.RUNNING
            self.artifacts.append_event("machine.running", runtime=self._runtime)
            _debug("vm_started", machine_id=self.spec.machine_id, kvm_enabled=self._runtime.kvm_enabled if self._runtime else None)
            return self
        except Exception as error:
            self._state = MachineState.FAILED
            _debug("vm_start_failed", machine_id=self.spec.machine_id, error_type=type(error).__name__)
            raise

    def stop(self, timeout_seconds: float = 15.0) -> None:
        """Stop the QEMU process owned by this object; the operation is idempotent."""
        if self._state in {MachineState.NEW, MachineState.STOPPED}:
            self._state = MachineState.STOPPED
            return
        self._state = MachineState.STOPPING
        if self._display_stream is not None:
            self._display_stream.close()
            self._display_stream = None
        _debug("vm_stop_requested", machine_id=self.spec.machine_id, timeout_seconds=timeout_seconds, attached=self._attached_runtime)
        try:
            if self._attached_runtime:
                assert self._control is not None
                self._control.quit()
            else:
                self._backend.stop(timeout_seconds=timeout_seconds)
        except Exception:
            # A failed stop must never be reported as a clean stop. Retain the
            # runtime handles and the ghost overlay as recovery evidence so a
            # later stop/restart can reconcile the surviving QEMU process.
            self._state = MachineState.FAILED
            self.artifacts.append_event("machine.stop_failed")
            _debug("vm_stop_failed", machine_id=self.spec.machine_id)
            raise
        self._state = MachineState.STOPPED
        self._input = None
        self._display = None
        self._display_stream = None
        self._control = None
        self._runtime = None
        if not self._attached_runtime:
            self._discard_ghost_overlay()
        self.artifacts.append_event("machine.stopped")
        _debug("vm_stopped", machine_id=self.spec.machine_id)

    def reset_to_origin(self, *, restart: bool = True, timeout_seconds: float = 15.0) -> None:
        """Discard a managed overlay and return the VM to its declared origin disk.

        When called for an active VM, the owned QEMU process is stopped before
        its overlay is removed. A Ghost VM is reset automatically when stopped;
        this method is also useful as an explicit reset trigger. Direct-disk
        mode is deliberately refused because its origin may already be changed.
        """
        if self.spec.disk_mode is DiskMode.DIRECT:
            raise MachineStateError(
                "reset_to_origin() requires disk_mode='persistent' or disk_mode='ghost'; "
                "direct mode writes to the declared origin disk."
            )
        if self._state not in {MachineState.NEW, MachineState.STOPPED}:
            self.stop(timeout_seconds=timeout_seconds)
        if self._overlay_path is not None:
            discard_overlay(self._overlay_path)
        self._overlay_path = None
        self._effective_disk = None
        self._runtime = None
        self._input = None
        self._display = None
        self._control = None
        self._backend = QemuBackend(self.spec, artifacts=self.artifacts)
        self._state = MachineState.NEW
        self.artifacts.append_event("machine.reset_to_origin", restart=restart)
        if restart:
            self.start()

    def pause(self) -> None:
        """Pause the guest through QMP without destroying its process or disks."""
        self._require_running()
        _debug("vm_pause_requested", machine_id=self.spec.machine_id)
        self.control.pause()
        self._state = MachineState.PAUSED
        self.artifacts.append_event("machine.paused")

    def resume(self) -> None:
        """Resume a guest previously paused through QMP."""
        if self._state is not MachineState.PAUSED:
            raise MachineStateError("resume() requires a paused machine.")
        _debug("vm_resume_requested", machine_id=self.spec.machine_id)
        self.control.resume()
        self._state = MachineState.RUNNING
        self.artifacts.append_event("machine.resumed")

    def snapshot(self, name: str) -> None:
        """Create a named QEMU internal snapshot of a compatible qcow2 guest."""
        if self._state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("snapshot() requires a running or paused machine.")
        self.control.snapshot(name)
        self.artifacts.append_event("machine.snapshot.created", name=name)

    def list_snapshots(self) -> tuple[dict[str, object], ...]:
        """List QEMU internal snapshots; requires a running or paused machine."""
        if self._state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("list_snapshots() requires a running or paused machine.")
        return self.control.list_snapshots()

    def restore(self, name: str) -> None:
        """Restore a named QEMU internal snapshot of a compatible qcow2 guest."""
        if self._state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("restore() requires a running or paused machine.")
        self.control.restore(name)
        self.artifacts.append_event("machine.snapshot.restored", name=name)

    def run(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Execute a command inside the guest via its configured transport."""
        self._require_running()
        if not self._transport:
            raise GuestNotReadyError(
                "No guest command transport is available for this running machine."
            )
        _debug("guest_command_started", machine_id=self.spec.machine_id, argument_count=len(command), timeout_seconds=timeout_seconds, transport=self._transport.name)
        result = self._transport.run(
            command,
            timeout_seconds=timeout_seconds,
            environment=environment,
            cwd=cwd,
        )
        _debug("guest_command_completed", machine_id=self.spec.machine_id, exit_code=result.exit_code, duration_seconds=round(result.duration_seconds, 3), transport=result.transport)
        self.artifacts.append_event(
            "guest.command.completed",
            command=list(result.command),
            exit_code=result.exit_code,
            transport=result.transport,
            duration_seconds=result.duration_seconds,
        )
        return result

    def run_iter(
        self,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        poll_interval_seconds: float = 0.3,
        environment: Mapping[str, str] | None = None,
        cwd: str | None = None,
        cancel_event: object | None = None,
    ) -> Iterator[GuestAsyncStatus]:
        """Execute a command asynchronously, yielding status until completion.

        Long agent commands should use this instead of :meth:`run` so the
        single virtio-serial channel stays responsive for terminal and
        preview operations while the command executes. The final yielded
        status carries ``running=False`` with the completed result.
        """
        self._require_running()
        if not self._transport:
            raise GuestNotReadyError(
                "No guest command transport is available for this running machine."
            )
        _debug("guest_async_command_started", machine_id=self.spec.machine_id, argument_count=len(command), timeout_seconds=timeout_seconds, transport=self._transport.name)
        yield from self._transport.run_iter(
            command,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
            environment=environment,
            cwd=cwd,
            cancel_event=cancel_event,
        )

    def read_guest_file(self, guest_path: str, *, maximum_bytes: int | None = None) -> bytes:
        """Read one policy-approved guest file for an explicit host-side export."""
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no structured guest file-transfer transport.")
        content = self._transport.read_file(guest_path)
        limit = maximum_bytes if maximum_bytes is not None else self.spec.guest_policy.max_file_bytes
        if limit is not None and len(content) > limit:
            raise GuestNotReadyError("The declared guest artifact exceeds Aira's configured export limit.")
        return content

    def guest_file_info(self, guest_path: str):
        """Return checksum-bearing metadata for an explicit guest artifact export."""
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no structured guest file-transfer transport.")
        return self._transport.stat(guest_path, checksum=True)

    def open_guest_terminal(
        self,
        *,
        columns: int = 80,
        rows: int = 24,
        cwd: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> str:
        """Open an interactive terminal inside this guest through guest-utils v3.

        The API intentionally refuses SSH, QEMU Guest Agent, and absent/legacy
        guest-utils transports.  Callers must surface that unsupported-image
        state instead of falling back to a host shell.
        """
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no supported interactive terminal transport.")
        session_id = self._transport.open_terminal(
            columns=columns, rows=rows, cwd=cwd, timeout_seconds=timeout_seconds
        )
        self.artifacts.append_event("guest.terminal.opened", session_id=session_id)
        return session_id

    def read_guest_terminal(
        self, session_id: str, *, maximum_bytes: int = 65_536, timeout_seconds: float = 15.0
    ) -> GuestTerminalRead:
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no supported interactive terminal transport.")
        return self._transport.terminal_read(
            session_id, maximum_bytes=maximum_bytes, timeout_seconds=timeout_seconds
        )

    def write_guest_terminal(self, session_id: str, data: bytes, *, timeout_seconds: float = 15.0) -> None:
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no supported interactive terminal transport.")
        self._transport.terminal_write(session_id, data, timeout_seconds=timeout_seconds)

    def resize_guest_terminal(
        self, session_id: str, columns: int, rows: int, *, timeout_seconds: float = 15.0
    ) -> None:
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            raise GuestNotReadyError("This guest image has no supported interactive terminal transport.")
        self._transport.terminal_resize(session_id, columns, rows, timeout_seconds=timeout_seconds)

    def close_guest_terminal(self, session_id: str, *, timeout_seconds: float = 15.0) -> None:
        self._require_running()
        if not isinstance(self._transport, GuestUtilsTransport):
            return
        self._transport.terminal_close(session_id, timeout_seconds=timeout_seconds)
        self.artifacts.append_event("guest.terminal.closed", session_id=session_id)

    def wait_for_command_transport(
        self, *, timeout_seconds: float = 180.0, poll_interval_seconds: float = 2.0
    ) -> None:
        """Wait until the configured in-guest channel can execute ``true``."""
        self._require_running()
        if not self._transport:
            raise GuestNotReadyError("No guest command transport is configured.")
        deadline = time.monotonic() + timeout_seconds
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                result = self.run(["true"], timeout_seconds=min(15.0, poll_interval_seconds + 10.0))
                if result.exit_code == 0:
                    return
            except Exception as exc:
                last_error = exc
            time.sleep(poll_interval_seconds)
        detail = f" Last error: {last_error}" if last_error else ""
        raise GuestNotReadyError(
            f"Guest command transport did not become ready within {timeout_seconds:g} seconds.{detail}"
        )

    def wait_until_ready(self, *, timeout_seconds: float = 180.0) -> None:
        """Compatibility convenience method for command-ready guest automation."""
        self.wait_for_command_transport(timeout_seconds=timeout_seconds)

    def capture_screen(self) -> Screenshot:
        """Capture a PNG screenshot from the QEMU guest framebuffer."""
        self._require_running()
        if self._display is None:
            raise DisplayError("The machine has no configured display capture endpoint.")
        screenshot = self._display.capture()
        self.artifacts.append_event(
            "guest.screen.captured", width=screenshot.width, height=screenshot.height
        )
        return screenshot

    def display_preview(self, *, minimum_interval_seconds: float = 0.2):
        """Create a rate-bounded, read-only GUI preview source for this guest."""
        from .preview import DisplayPreview

        self._require_running()
        if self._display is None:
            raise DisplayError("The machine has no configured display capture endpoint.")
        return DisplayPreview(self.capture_screen, minimum_interval_seconds=minimum_interval_seconds)

    def display_stream(self, *, minimum_interval_seconds: float = 0.2):
        """Return a demand-driven background stream for this VM's display.

        Capture starts with the first subscriber and suspends after the last one
        disconnects. The stream is read-only; input remains separately authorized.
        """
        from .stream import display_stream_from_source
        self._require_running()
        if self._display is None:
            raise DisplayError("The machine has no configured display capture endpoint.")
        if self._display_stream is None:
            self._display_stream = display_stream_from_source(
                self._display, minimum_interval_seconds=minimum_interval_seconds
            )
        return self._display_stream

    def status(self) -> dict[str, object]:
        """Return QEMU's current run-state data after the process starts."""
        if self._state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("status() requires a running or paused machine.")
        return self.control.status()

    def session(
        self, *, default_timeout_seconds: float = 60.0, max_output_bytes: int | None = None
    ) -> Session:
        """Create a bounded synchronous guest session for this machine."""
        from .session import Session

        return Session(
            self,
            default_timeout_seconds=default_timeout_seconds,
            max_output_bytes=max_output_bytes,
        )

    def async_session(
        self, *, default_timeout_seconds: float = 60.0, max_output_bytes: int | None = None
    ) -> AsyncSession:
        """Create an asyncio-compatible bounded guest session for this machine."""
        from .session import AsyncSession

        return AsyncSession(
            self.session(
                default_timeout_seconds=default_timeout_seconds,
                max_output_bytes=max_output_bytes,
            )
        )

    def host_x11_input(self) -> X11HostInput:
        """Create explicit opt-in host-wide input for a visible X11 desktop.

        This is intentionally a method rather than the default ``input``
        property. It controls the host desktop and is therefore not isolated
        to this virtual machine.
        """
        return X11HostInput()

    def _prepare_effective_disk(self) -> Path:
        if self.spec.disk_mode is DiskMode.DIRECT:
            return self.spec.disk_image
        overlay_name = "ghost-overlay.qcow2" if self.spec.disk_mode is DiskMode.GHOST else "overlay.qcow2"
        overlay = self.spec.work_dir / overlay_name
        if overlay.exists():
            if self.spec.disk_mode is DiskMode.GHOST:
                discard_overlay(overlay)
            else:
                self._overlay_path = overlay
                return overlay
        self._overlay_path = create_qcow2_overlay(self.spec.disk_image, overlay)
        return self._overlay_path

    def _discard_ghost_overlay(self) -> None:
        if self.spec.disk_mode is DiskMode.GHOST and self._overlay_path is not None:
            discard_overlay(self._overlay_path)
            self._overlay_path = None
            self._effective_disk = None

    def _make_transport(self) -> GuestTransport | None:
        """Build the selected guest transport from static configuration and runtime endpoints."""
        if self.spec.command_transport is CommandTransport.GUEST_UTILS:
            if self._runtime is None or self._runtime.guest_utils_socket_path is None:
                return None
            config = self.spec.guest_utils or GuestUtilsConfig()
            return GuestUtilsTransport(replace(config, socket_path=self._runtime.guest_utils_socket_path))
        if self.spec.command_transport is CommandTransport.QEMU_GUEST_AGENT:
            if self.spec.guest_agent is None:
                return None
            return GuestAgentTransport(self.spec.guest_agent)
        if self.spec.command_transport is CommandTransport.SSH:
            if self.spec.ssh is None:
                return None
            return SSHTransport(self.spec.ssh)
        return None

    def _require_running(self) -> None:
        if self._state is not MachineState.RUNNING:
            raise MachineStateError(
                f"This operation requires a running machine; current state is {self._state.value!r}."
            )

    def __enter__(self) -> VirtualMachine:
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.stop()
