"""Direct QEMU process lifecycle management for library-created guests."""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import sys
import signal
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .capabilities import detect_host_capabilities
from .diagnostics import ArtifactStore
from .errors import BackendUnavailableError, CapabilityError, MachineStartError, MachineStopError
from .models import AccelerationMode, CommandTransport, DisplayKind, MachineSpec, NetworkMode


_LOG = logging.getLogger("machinebox.qemu")

# QEMU's -drive/-chardev/-netdev mini-syntax treats commas as option
# separators, so unvalidated user-supplied fragments could inject extra
# options (audit M3). These allowlists keep rendered fragments inert.
_NETDEV_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_HOSTFWD_PROTOCOL = re.compile(r"^(tcp|udp)$")
_VALID_BRIDGE_INTERFACE = re.compile(r"^[A-Za-z0-9._@:-]{1,15}$")


def _validate_host_forward_entry(entry: tuple[str, int, int]) -> None:
    protocol, host_port, guest_port = entry
    if not _HOSTFWD_PROTOCOL.fullmatch(str(protocol)):
        raise MachineStartError(f"host forward protocol must be tcp or udp: {protocol!r}")
    if not isinstance(host_port, int) or isinstance(host_port, bool) or not 1 <= host_port <= 65535:
        raise MachineStartError(f"host forward host port is invalid: {host_port!r}")
    if not isinstance(guest_port, int) or isinstance(guest_port, bool) or not 1 <= guest_port <= 65535:
        raise MachineStartError(f"host forward guest port is invalid: {guest_port!r}")


def _render_host_forward(protocol: str, host_port: int, guest_port: int) -> str:
    """Render one hostfwd fragment from fully validated components."""
    _validate_host_forward_entry((protocol, host_port, guest_port))
    return f"hostfwd={protocol}:127.0.0.1:{int(host_port)}-:{int(guest_port)}"


def _debug(event: str, **fields: object) -> None:
    if os.environ.get("AIRA_DEBUG", "").strip().casefold() in {"1", "true", "yes"}:
        _LOG.debug("%s %s", event, " ".join(f"{key}={value}" for key, value in sorted(fields.items())))


@dataclass(frozen=True, slots=True)
class QemuRuntime:
    """Host-side paths and endpoint data allocated to one QEMU process."""

    qmp_socket_path: Path
    guest_agent_socket_path: Path | None
    vnc_port: int | None
    kvm_enabled: bool
    command: tuple[str, ...]
    guest_utils_socket_path: Path | None = None


class QemuBackend:
    """Own and control a direct QEMU subprocess.

    This backend starts a focused Linux guest configuration and retains no
    global VM registry. Its state is held by the owning ``VirtualMachine``
    object, which makes cleanup and process ownership explicit.
    """

    def __init__(
        self,
        spec: MachineSpec,
        *,
        artifacts: ArtifactStore,
        disk_image: Path | None = None,
        popen_factory: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self.spec = spec
        self.artifacts = artifacts
        self._disk_image = disk_image or spec.disk_image
        self._popen_factory = popen_factory
        self._process: subprocess.Popen[bytes] | None = None
        self._runtime: QemuRuntime | None = None
        self._stdout_log = self.artifacts.root / "qemu-stdout.log"
        self._stderr_log = self.artifacts.root / "qemu-stderr.log"
        self._owner_pid = os.getpid()

    @property
    def disk_image(self) -> Path:
        """Return the actual disk QEMU will write to for this lifecycle instance."""
        return self._disk_image

    @property
    def process(self) -> subprocess.Popen[bytes] | None:
        """Return the owned QEMU process, if it has been started."""
        return self._process

    @property
    def runtime(self) -> QemuRuntime | None:
        """Return the allocated runtime information after startup."""
        return self._runtime

    @property
    def is_running(self) -> bool:
        """Whether the owned QEMU subprocess is still alive."""
        return self._process is not None and self._process.poll() is None

    def start(self) -> QemuRuntime:
        """Launch QEMU and wait briefly for early process failure.

        The method does not treat a running process as evidence that a guest
        OS has booted. Higher layers should wait for SSH or the guest agent.
        """
        if self.is_running:
            assert self._runtime is not None
            return self._runtime
        if self._process is not None:
            raise MachineStartError("This QEMU backend cannot be restarted after it has stopped.")

        _debug("qemu_start_requested", machine_id=self.spec.machine_id, memory_mb=self.spec.memory_mb, cpu_count=self.spec.cpus, gui=self.spec.gui, network=self.spec.network.value)
        self._validate_start_prerequisites()
        self.spec.work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.spec.work_dir.chmod(0o700)
        runtime = self._allocate_runtime()
        command = self.build_command(runtime)
        self.artifacts.write_json(
            "qemu-command.json", {"command": command, "kvm": runtime.kvm_enabled}
        )
        self.artifacts.append_event("qemu.starting", command=command, kvm=runtime.kvm_enabled)

        try:
            self._stdout_log.parent.mkdir(parents=True, exist_ok=True)
            with self._stdout_log.open("ab", buffering=0) as stdout_handle, self._stderr_log.open(
                "ab", buffering=0
            ) as stderr_handle:
                self._process = self._popen_factory(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_handle,
                    stderr=stderr_handle,
                    start_new_session=True,
                    preexec_fn=self._child_process_setup,
                )
        except OSError as exc:
            self._cleanup_runtime_paths(runtime)
            _debug("qemu_launch_failed", machine_id=self.spec.machine_id, error_type=type(exc).__name__)
            raise MachineStartError(f"Could not start QEMU: {exc}") from exc

        self._runtime = runtime
        # A single early poll misses QEMU processes that fail a moment later
        # (bad -chardev paths, huge memory requests); probe liveness across a
        # short window so a late crash is still recorded as a start failure
        # (audit M6).
        for _ in range(10):
            return_code = self._process.poll()
            if return_code is not None:
                break
            time.sleep(0.1)
        return_code = self._process.poll()
        if return_code is not None:
            _debug("qemu_early_exit", machine_id=self.spec.machine_id, return_code=return_code)
            stderr = self._read_stderr()
            self.artifacts.write_bytes("qemu-stderr.log", stderr)
            self._cleanup_runtime_paths(runtime)
            raise MachineStartError(
                f"QEMU exited during startup with code {return_code}: {stderr.decode(errors='replace')[-1000:]}"
            )
        self.artifacts.append_event("qemu.started", pid=self._process.pid)
        _debug("qemu_started", machine_id=self.spec.machine_id, pid=self._process.pid, kvm_enabled=runtime.kvm_enabled)
        return runtime

    def build_command(self, runtime: QemuRuntime) -> list[str]:
        """Build a QEMU argument vector without invoking a shell."""
        command = [
            self._resolved_qemu_binary(),
            "-name",
            self.spec.name,
            "-m",
            str(self.spec.memory_mb),
            "-smp",
            str(self.spec.cpus),
            "-drive",
            f"file={self._disk_image},if=virtio,format=qcow2",
            "-qmp",
            f"unix:{runtime.qmp_socket_path},server=on,wait=off",
            "-display",
            "gtk" if self.spec.gui else "none",
            "-no-reboot",
        ]
        if runtime.kvm_enabled:
            command.extend(["-enable-kvm", "-cpu", "host"])
        else:
            # Current cloud kernels can require CPU capabilities that QEMU's
            # conservative legacy default does not expose.  Make the no-KVM
            # fallback explicit and feature-complete rather than silently
            # selecting an incompatible emulation profile.
            command.extend(["-machine", "accel=tcg", "-cpu", "max"])
        if self.spec.boot_iso:
            command.extend(["-cdrom", str(self.spec.boot_iso)])
        if self.spec.display.kind is DisplayKind.VNC:
            assert runtime.vnc_port is not None
            display_number = runtime.vnc_port - 5900
            command.extend(["-vnc", f"{self.spec.display.listen_address}:{display_number}"])
        command.extend(self._network_args())
        if runtime.guest_agent_socket_path or runtime.guest_utils_socket_path:
            command.extend(["-device", "virtio-serial"])
        if runtime.guest_agent_socket_path:
            command.extend(
                [
                    "-chardev",
                    f"socket,path={runtime.guest_agent_socket_path},server=on,wait=off,id=qga0",
                    "-device",
                    "virtserialport,chardev=qga0,name=org.qemu.guest_agent.0",
                ]
            )
        if runtime.guest_utils_socket_path:
            command.extend(
                [
                    "-chardev",
                    f"socket,path={runtime.guest_utils_socket_path},server=on,wait=off,id=mboxutils0",
                    "-device",
                    "virtserialport,chardev=mboxutils0,name=org.machinebox.guest-utils.exec.0",
                ]
            )
        command.extend(self.spec.extra_qemu_args)
        return command

    def stop(self, timeout_seconds: float = 15.0) -> None:
        """Terminate only the QEMU process owned by this backend.

        The process is placed in its own session at startup so termination
        targets its process group, never arbitrary host processes.
        """
        if self._process is None:
            return
        if self._process.poll() is None:
            _debug("qemu_stop_requested", machine_id=self.spec.machine_id, pid=self._process.pid, timeout_seconds=timeout_seconds)
            self.artifacts.append_event("qemu.stopping", pid=self._process.pid)
            try:
                os.killpg(self._process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self._process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                _debug("qemu_stop_escalating", machine_id=self.spec.machine_id, pid=self._process.pid)
                try:
                    os.killpg(self._process.pid, signal.SIGKILL)
                    self._process.wait(timeout=5)
                except (ProcessLookupError, subprocess.TimeoutExpired) as exc:
                    raise MachineStopError("QEMU did not stop after SIGTERM and SIGKILL.") from exc

        stderr = self._read_stderr()
        if stderr:
            self.artifacts.write_bytes("qemu-stderr.log", stderr)
        if self._runtime:
            self._cleanup_runtime_paths(self._runtime)
        self.artifacts.append_event("qemu.stopped", return_code=self._process.returncode)
        _debug("qemu_stopped", machine_id=self.spec.machine_id, return_code=self._process.returncode)

    def _validate_start_prerequisites(self) -> None:
        capabilities = detect_host_capabilities(self.spec.qemu_binary)
        if not capabilities.qemu_available:
            raise BackendUnavailableError(
                f"QEMU executable {self.spec.qemu_binary!r} is not available. "
                "Install QEMU or configure MachineSpec.qemu_binary."
            )
        if not self._disk_image.is_file():
            raise MachineStartError(
                f"Effective disk does not exist or is not a regular file: {self._disk_image}"
            )
        if self.spec.boot_iso and not self.spec.boot_iso.is_file():
            raise MachineStartError(
                f"Boot ISO does not exist or is not a regular file: {self.spec.boot_iso}"
            )
        if self.spec.acceleration is AccelerationMode.REQUIRE_KVM and not capabilities.kvm_usable:
            raise CapabilityError("KVM was required but /dev/kvm is unavailable or inaccessible.")
        if self.spec.display.kind is DisplayKind.VNC and self.spec.display.port is not None:
            if self.spec.display.port < 5900:
                raise MachineStartError("QEMU VNC requires a TCP port of at least 5900.")
        if self.spec.ssh and self.spec.ssh.host not in {"127.0.0.1", "localhost", "::1"}:
            raise MachineStartError(
                "The direct QEMU backend supports loopback SSH forwarding only; "
                "use 127.0.0.1, localhost, or ::1."
            )
        if self.spec.ssh and self.spec.network is not NetworkMode.USER:
            raise MachineStartError(
                "SSH transport requires network='user' for loopback NAT forwarding."
            )

    def _allocate_runtime(self) -> QemuRuntime:
        qmp_socket = self.spec.work_dir / "qmp.sock"
        self._unlink_if_socket(qmp_socket)
        agent_socket: Path | None = None
        if self.spec.guest_agent:
            agent_socket = self.spec.guest_agent.socket_path
            agent_socket.parent.mkdir(parents=True, exist_ok=True)
            self._unlink_if_socket(agent_socket)
        guest_utils_socket: Path | None = None
        if self.spec.command_transport is CommandTransport.GUEST_UTILS:
            guest_utils_socket = (
                self.spec.guest_utils.socket_path
                if self.spec.guest_utils and self.spec.guest_utils.socket_path
                else self.spec.work_dir / "guest-utils.sock"
            )
            guest_utils_socket.parent.mkdir(parents=True, exist_ok=True)
            self._unlink_if_socket(guest_utils_socket)
        vnc_port = None
        if self.spec.display.kind is DisplayKind.VNC:
            vnc_port = self.spec.display.port or self._find_available_vnc_port()
        capabilities = detect_host_capabilities(self.spec.qemu_binary)
        kvm_enabled = (
            self.spec.acceleration is not AccelerationMode.DISABLE_KVM and capabilities.kvm_usable
        )
        runtime = QemuRuntime(
            qmp_socket_path=qmp_socket,
            guest_agent_socket_path=agent_socket,
            guest_utils_socket_path=guest_utils_socket,
            vnc_port=vnc_port,
            kvm_enabled=kvm_enabled,
            command=(),
        )
        command = tuple(self.build_command(runtime))
        return QemuRuntime(
            qmp_socket_path=qmp_socket,
            guest_agent_socket_path=agent_socket,
            guest_utils_socket_path=guest_utils_socket,
            vnc_port=vnc_port,
            kvm_enabled=kvm_enabled,
            command=command,
        )

    def _network_args(self) -> list[str]:
        if self.spec.network is NetworkMode.NONE:
            return []
        if not _NETDEV_ID.fullmatch("net0"):
            raise MachineStartError("Internal netdev identifier failed validation.")
        if self.spec.network is NetworkMode.USER:
            forwards = []
            if self.spec.ssh:
                if not isinstance(self.spec.ssh.port, int) or not 1 <= self.spec.ssh.port <= 65535:
                    raise MachineStartError("SSH host forward port is invalid.")
                forwards.append(f"hostfwd=tcp:127.0.0.1:{int(self.spec.ssh.port)}-:22")
            for protocol, host_port, guest_port in self.spec.host_forwards:
                forwards.append(_render_host_forward(protocol, host_port, guest_port))
            netdev = "user,id=net0" + ("," + ",".join(forwards) if forwards else "")
            return [
                "-netdev",
                netdev,
                "-device",
                "virtio-net-pci,netdev=net0",
            ]
        assert self.spec.bridge_interface is not None
        # Linux interface names are at most 15 bytes and a narrow character
        # class keeps commas/equals out of the rendered -netdev fragment.
        if not _VALID_BRIDGE_INTERFACE.fullmatch(self.spec.bridge_interface):
            raise MachineStartError(
                "bridge_interface must be a valid Linux interface name "
                "(1-15 characters of letters, digits, dot, dash, underscore, colon, @)."
            )
        return [
            "-netdev",
            f"bridge,id=net0,br={self.spec.bridge_interface}",
            "-device",
            "virtio-net-pci,netdev=net0",
        ]

    def _resolved_qemu_binary(self) -> str:
        path = shutil.which(self.spec.qemu_binary)
        if not path:
            raise BackendUnavailableError(f"Could not find {self.spec.qemu_binary!r} on PATH.")
        return path

    @staticmethod
    def _private_umask() -> None:
        """Ensure QEMU-created QMP/QGA socket files default to owner-only mode."""
        os.umask(0o077)

    def _child_process_setup(self) -> None:
        """Keep a private QEMU process group and terminate it if its bridge parent dies."""
        self._private_umask()
        if not sys.platform.startswith("linux"):
            return
        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_PDEATHSIG: request SIGTERM as soon as the owner bridge exits.
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "could not set QEMU parent-death signal")
        # Close the fork/prctl race: the parent may have died just before prctl.
        if os.getppid() != self._owner_pid:
            os.kill(os.getpid(), signal.SIGTERM)

    @staticmethod
    def _unlink_if_socket(path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            return
        except IsADirectoryError as exc:
            raise MachineStartError(f"Expected a socket path, found directory: {path}") from exc

    @staticmethod
    def _find_available_vnc_port() -> int:
        for port in range(5900, 6000):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    probe.bind(("127.0.0.1", port))
                except OSError:
                    continue
                return port
        raise MachineStartError("Could not find a free VNC port between 5900 and 5999.")

    def _read_stderr(self) -> bytes:
        try:
            return self._stderr_log.read_bytes()
        except OSError:
            return b""

    @staticmethod
    def _cleanup_runtime_paths(runtime: QemuRuntime) -> None:
        for path in (
            runtime.qmp_socket_path,
            runtime.guest_agent_socket_path,
            runtime.guest_utils_socket_path,
        ):
            if path:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
