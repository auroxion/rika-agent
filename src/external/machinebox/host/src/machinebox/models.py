"""Typed configuration and result models for the public API."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from .errors import ConfigurationError

_MACHINE_ID = re.compile(r"^[a-f0-9]{12}$")


class AccelerationMode(StrEnum):
    """How the QEMU backend should use KVM acceleration."""

    AUTO = "auto"
    REQUIRE_KVM = "require-kvm"
    DISABLE_KVM = "disable-kvm"


class DisplayKind(StrEnum):
    """Guest display endpoints supported by the initial release."""

    NONE = "none"
    VNC = "vnc"


class NetworkMode(StrEnum):
    """Structural QEMU network configuration for a sandbox."""

    NONE = "none"
    USER = "user"
    BRIDGED = "bridged"


class DiskMode(StrEnum):
    """Whether QEMU writes directly to a disk or to a managed QCOW2 overlay."""

    DIRECT = "direct"
    PERSISTENT = "persistent"
    GHOST = "ghost"


class CommandTransport(StrEnum):
    """The host-to-guest channel used for command execution."""

    GUEST_UTILS = "guest-utils"
    QEMU_GUEST_AGENT = "qemu-guest-agent"
    SSH = "ssh"


class MachineState(StrEnum):
    """Lifecycle states exposed by :class:`VirtualMachine`."""

    NEW = "new"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SSHConfig:
    """Configuration for the explicit SSH guest-command transport.

    ``private_key_path`` is kept as a path, not a secret value. Password
    authentication is intentionally not supported in the first release, so
    automation does not accidentally persist a password in VM metadata.
    """

    host: str = "127.0.0.1"
    port: int = 22
    user: str = "root"
    private_key_path: Path | None = None
    known_hosts_path: Path | None = None
    strict_host_key_checking: bool = True
    connect_timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigurationError("SSH host must not be empty.")
        if not 1 <= self.port <= 65535:
            raise ConfigurationError("SSH port must be between 1 and 65535.")
        if not self.user:
            raise ConfigurationError("SSH user must not be empty.")
        if self.connect_timeout_seconds <= 0:
            raise ConfigurationError("SSH connect timeout must be positive.")


@dataclass(frozen=True, slots=True)
class GuestAgentConfig:
    """QEMU Guest Agent channel exposed as a host-side Unix socket."""

    socket_path: Path
    poll_interval_seconds: float = 0.25

    def __post_init__(self) -> None:
        if not str(self.socket_path):
            raise ConfigurationError("Guest-agent socket path must not be empty.")
        if self.poll_interval_seconds <= 0:
            raise ConfigurationError("Guest-agent polling interval must be positive.")


@dataclass(frozen=True, slots=True)
class GuestUtilsConfig:
    """Optional host-side settings for the private mbox-guest-utils QEMU channel.

    ``token_file`` points at the shared secret required by protocol v4 guest
    services. The token is mirrored into the guest image at provisioning time
    (see src/external/machinebox/scripts/prepare-agent-guest-image.sh) so host and guest agree without
    any per-boot coordination. Requests are sent unauthenticated only when no
    token file is configured (plain development images).
    """

    socket_path: Path | None = None
    protocol_version: int = 2
    max_response_bytes: int = 1024 * 1024
    token_file: Path | None = None

    def __post_init__(self) -> None:
        if self.protocol_version not in {1, 2, 3, 4}:
            raise ConfigurationError("mbox-guest-utils protocol_version must be 1, 2, 3, or 4.")
        if self.max_response_bytes < 1024:
            raise ConfigurationError("guest-utils max_response_bytes must be at least 1024.")
        if self.token_file is not None:
            if not isinstance(self.token_file, Path):
                raise ConfigurationError("guest-utils token_file must be a filesystem path.")
            descriptor = -1
            try:
                descriptor = os.open(self.token_file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                    raise ConfigurationError("guest-utils token_file must be a regular file with mode 0600.")
                if hasattr(os, "getuid") and info.st_uid != os.getuid():
                    raise ConfigurationError("guest-utils token_file must be owned by the current user.")
            except OSError as error:
                raise ConfigurationError(f"guest-utils token_file is unavailable or unsafe: {self.token_file}") from error
            finally:
                if descriptor >= 0:
                    os.close(descriptor)


@dataclass(frozen=True, slots=True)
class GuestOperationPolicy:
    """Host-enforced limits and path boundaries for guest-utils RPC operations."""

    allowed_paths: tuple[Path, ...] = (Path("/home/agent"), Path("/tmp"))
    max_file_bytes: int | None = None
    max_command_seconds: float = 300.0
    allow_sudo: bool = False
    allowed_environment_keys: tuple[str, ...] = ()
    allowed_working_directories: tuple[Path, ...] = (Path("/home/agent"), Path("/tmp"))

    def __post_init__(self) -> None:
        if not self.allowed_paths:
            raise ConfigurationError("guest policy must declare at least one allowed path.")
        if any(not path.is_absolute() for path in self.allowed_paths):
            raise ConfigurationError("guest policy allowed_paths must be absolute.")
        if self.max_file_bytes is not None and (isinstance(self.max_file_bytes, bool) or not isinstance(self.max_file_bytes, int) or not 1024 <= self.max_file_bytes <= 256 * 1024 * 1024):
            raise ConfigurationError("guest policy max_file_bytes must be a supported finite limit or unlimited.")
        if not 0 < self.max_command_seconds <= 3600:
            raise ConfigurationError("guest policy max_command_seconds must be between zero and 3600.")
        if any(not key or not key.replace("_", "a").isalnum() for key in self.allowed_environment_keys):
            raise ConfigurationError("guest policy environment keys must be identifier-like strings.")
        if not self.allowed_working_directories or any(
            not path.is_absolute() for path in self.allowed_working_directories
        ):
            raise ConfigurationError("guest policy allowed_working_directories must be non-empty absolute paths.")


@dataclass(frozen=True, slots=True)
class GuestCompatibility:
    """Declared guest image compatibility facts used for provenance and filtering."""

    os_profile: str | None = None
    init_system: str | None = None
    desktop: str | None = None
    guest_utils_version: str | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("os_profile", self.os_profile),
            ("init_system", self.init_system),
            ("desktop", self.desktop),
            ("guest_utils_version", self.guest_utils_version),
        ):
            if value is not None and (not value or len(value) > 128):
                raise ConfigurationError(
                    f"guest compatibility {field_name} must be a non-empty string of at most 128 characters."
                )


@dataclass(frozen=True, slots=True)
class GuestBootstrap:
    """Declarative desired guest setup tracked through an idempotency marker."""

    packages: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    desktop: str | None = None
    marker_name: str = "default"

    def __post_init__(self) -> None:
        if not self.marker_name or any(character.isspace() for character in self.marker_name):
            raise ConfigurationError("guest bootstrap marker_name must be non-empty and contain no whitespace.")
        if any(not value or any(character.isspace() for character in value) for value in self.packages):
            raise ConfigurationError("guest bootstrap package names must be non-empty and contain no whitespace.")
        if any(not value or any(character.isspace() for character in value) for value in self.services):
            raise ConfigurationError("guest bootstrap service names must be non-empty and contain no whitespace.")
        if self.desktop not in {None, "lxde", "openbox", "i3", "xfce", "none"}:
            raise ConfigurationError("guest bootstrap desktop must be lxde, openbox, i3, xfce, none, or null.")


@dataclass(frozen=True, slots=True)
class DisplayConfig:
    """A display configuration that is scoped to one VM instance."""

    kind: DisplayKind = DisplayKind.VNC
    host: str = "127.0.0.1"
    port: int | None = None
    listen_address: str = "127.0.0.1"
    width: int = 1280
    height: int = 720

    def __post_init__(self) -> None:
        if self.port is not None and not 1 <= self.port <= 65535:
            raise ConfigurationError("VNC port must be between 1 and 65535.")
        if self.width < 64 or self.height < 64:
            raise ConfigurationError("Display dimensions must both be at least 64 pixels.")
        if self.kind is DisplayKind.NONE and self.port is not None:
            raise ConfigurationError("A disabled display cannot have a port.")


@dataclass(frozen=True, slots=True)
class MachineSpec:
    """Complete specification for a local QEMU Linux guest.

    The initial release deliberately supports a focused, transparent QEMU
    configuration. It does not attempt to be a general-purpose hypervisor
    abstraction; callers needing that breadth can provide a libvirt adapter
    in a later release.
    """

    name: str
    disk_image: Path
    work_dir: Path
    disk_mode: DiskMode = DiskMode.DIRECT
    qemu_binary: str = "qemu-system-x86_64"
    memory_mb: int = 2048
    cpus: int = 2
    acceleration: AccelerationMode = AccelerationMode.AUTO
    display: DisplayConfig = field(default_factory=DisplayConfig)
    ssh: SSHConfig | None = None
    guest_agent: GuestAgentConfig | None = None
    guest_utils: GuestUtilsConfig | None = None
    command_transport: CommandTransport = CommandTransport.GUEST_UTILS
    extra_qemu_args: tuple[str, ...] = ()
    boot_iso: Path | None = None
    network: NetworkMode = NetworkMode.NONE
    bridge_interface: str | None = None
    host_forwards: tuple[tuple[str, int, int], ...] = ()
    gui: bool = False
    max_output_bytes: int = 1024 * 1024
    cleanup_work_dir: bool = False
    machine_id: str | None = None
    description: str = ""
    labels: Mapping[str, str] = field(default_factory=dict)
    guest_policy: GuestOperationPolicy = field(default_factory=GuestOperationPolicy)
    guest_compatibility: GuestCompatibility = field(default_factory=GuestCompatibility)
    guest_bootstrap: GuestBootstrap = field(default_factory=GuestBootstrap)

    def __post_init__(self) -> None:
        if not self.name or any(c.isspace() for c in self.name):
            raise ConfigurationError("Machine name must be non-empty and contain no whitespace.")
        if self.machine_id is not None and (
            not isinstance(self.machine_id, str) or not _MACHINE_ID.fullmatch(self.machine_id)
        ):
            raise ConfigurationError("machine_id must be 12 lowercase hexadecimal characters.")
        if len(self.description) > 1000:
            raise ConfigurationError("machine description must not exceed 1000 characters.")
        if any(
            not key or not value or any(character.isspace() for character in key)
            for key, value in self.labels.items()
        ):
            raise ConfigurationError("machine labels must have non-empty, whitespace-free keys and non-empty values.")
        if self.memory_mb < 256:
            raise ConfigurationError("memory_mb must be at least 256.")
        if self.cpus < 1:
            raise ConfigurationError("cpus must be at least 1.")
        if not str(self.disk_image):
            raise ConfigurationError("disk_image must not be empty.")
        if not str(self.work_dir):
            raise ConfigurationError("work_dir must not be empty.")
        if not self.qemu_binary:
            raise ConfigurationError("qemu_binary must not be empty.")
        if self.extra_qemu_args and not all(
            isinstance(arg, str) and arg for arg in self.extra_qemu_args
        ):
            raise ConfigurationError("extra_qemu_args must contain non-empty strings.")
        if self.network is NetworkMode.BRIDGED and not self.bridge_interface:
            raise ConfigurationError("bridge_interface is required when network is 'bridged'.")
        if self.network is not NetworkMode.BRIDGED and self.bridge_interface:
            raise ConfigurationError("bridge_interface is valid only when network is 'bridged'.")
        seen_forwards: set[tuple[str, int]] = set()
        for entry in self.host_forwards:
            protocol, host_port, guest_port = entry
            if protocol not in {"tcp", "udp"}:
                raise ConfigurationError("host_forwards protocol must be 'tcp' or 'udp'.")
            if not (1 <= host_port <= 65535 and 1 <= guest_port <= 65535):
                raise ConfigurationError("host_forwards ports must be within 1-65535.")
            if self.network is not NetworkMode.USER:
                raise ConfigurationError("host_forwards requires network='user'.")
            key = (protocol, host_port)
            if key in seen_forwards:
                raise ConfigurationError(f"duplicate host forward for {protocol} port {host_port}.")
            seen_forwards.add(key)
        if self.max_output_bytes < 1024:
            raise ConfigurationError("max_output_bytes must be at least 1024.")
        if self.command_transport is CommandTransport.QEMU_GUEST_AGENT and self.guest_agent is None:
            raise ConfigurationError("command_transport='qemu-guest-agent' requires guest_agent configuration.")
        if self.command_transport is CommandTransport.SSH and self.ssh is None:
            raise ConfigurationError("command_transport='ssh' requires ssh configuration.")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MachineSpec:
        """Build a spec from JSON-compatible data without accepting unknown sections."""
        allowed = {
            "name",
            "disk_image",
            "work_dir",
            "disk_mode",
            "qemu_binary",
            "memory_mb",
            "cpus",
            "acceleration",
            "display",
            "ssh",
            "guest_agent",
            "guest_utils",
            "command_transport",
            "extra_qemu_args",
            "boot_iso",
            "network",
            "bridge_interface",
            "host_forwards",
            "gui",
            "max_output_bytes",
            "cleanup_work_dir",
            "machine_id",
            "description",
            "labels",
            "guest_policy",
            "guest_compatibility",
            "guest_bootstrap",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ConfigurationError(
                f"Unknown machine specification fields: {', '.join(sorted(unknown))}"
            )

        mutable = dict(data)
        try:
            if "machine_id" in mutable and mutable["machine_id"] is not None:
                # TOML authors occasionally write a digits-only ID as a bare integer.
                # Normalize it before the stable hexadecimal ID validation below.
                mutable["machine_id"] = str(mutable["machine_id"])
            if "disk_image" in mutable:
                mutable["disk_image"] = Path(mutable["disk_image"])
            if "work_dir" in mutable:
                mutable["work_dir"] = Path(mutable["work_dir"])
            if "boot_iso" in mutable and mutable["boot_iso"] is not None:
                mutable["boot_iso"] = Path(mutable["boot_iso"])
            if "acceleration" in mutable:
                mutable["acceleration"] = AccelerationMode(mutable["acceleration"])
            if "disk_mode" in mutable:
                mutable["disk_mode"] = DiskMode(mutable["disk_mode"])
            if "network" in mutable:
                mutable["network"] = NetworkMode(mutable["network"])
            if "host_forwards" in mutable:
                mutable["host_forwards"] = tuple(
                    (str(protocol), int(host_port), int(guest_port))
                    for protocol, host_port, guest_port in mutable["host_forwards"]
                )
            if "command_transport" in mutable:
                mutable["command_transport"] = CommandTransport(mutable["command_transport"])
            if "display" in mutable:
                display_data = dict(mutable["display"])
                if "kind" in display_data:
                    display_data["kind"] = DisplayKind(display_data["kind"])
                mutable["display"] = DisplayConfig(**display_data)
            if "ssh" in mutable and mutable["ssh"] is not None:
                ssh_data = dict(mutable["ssh"])
                for path_key in ("private_key_path", "known_hosts_path"):
                    if ssh_data.get(path_key) is not None:
                        ssh_data[path_key] = Path(ssh_data[path_key])
                mutable["ssh"] = SSHConfig(**ssh_data)
            if "guest_agent" in mutable and mutable["guest_agent"] is not None:
                agent_data = dict(mutable["guest_agent"])
                agent_data["socket_path"] = Path(agent_data["socket_path"])
                mutable["guest_agent"] = GuestAgentConfig(**agent_data)
            if "guest_utils" in mutable and mutable["guest_utils"] is not None:
                utils_data = dict(mutable["guest_utils"])
                if utils_data.get("socket_path") is not None:
                    utils_data["socket_path"] = Path(utils_data["socket_path"])
                if utils_data.get("token_file") is not None:
                    utils_data["token_file"] = Path(utils_data["token_file"])
                mutable["guest_utils"] = GuestUtilsConfig(**utils_data)
            if "guest_policy" in mutable and mutable["guest_policy"] is not None:
                policy_data = dict(mutable["guest_policy"])
                if "allowed_paths" in policy_data:
                    policy_data["allowed_paths"] = tuple(Path(path) for path in policy_data["allowed_paths"])
                if "allowed_environment_keys" in policy_data:
                    policy_data["allowed_environment_keys"] = tuple(policy_data["allowed_environment_keys"])
                if "allowed_working_directories" in policy_data:
                    policy_data["allowed_working_directories"] = tuple(
                        Path(path) for path in policy_data["allowed_working_directories"]
                    )
                mutable["guest_policy"] = GuestOperationPolicy(**policy_data)
            if "guest_compatibility" in mutable and mutable["guest_compatibility"] is not None:
                mutable["guest_compatibility"] = GuestCompatibility(**dict(mutable["guest_compatibility"]))
            if "guest_bootstrap" in mutable and mutable["guest_bootstrap"] is not None:
                bootstrap_data = dict(mutable["guest_bootstrap"])
                for sequence_key in ("packages", "services"):
                    if sequence_key in bootstrap_data:
                        bootstrap_data[sequence_key] = tuple(bootstrap_data[sequence_key])
                mutable["guest_bootstrap"] = GuestBootstrap(**bootstrap_data)
            if "labels" in mutable:
                mutable["labels"] = dict(mutable["labels"])
            if "extra_qemu_args" in mutable:
                mutable["extra_qemu_args"] = tuple(mutable["extra_qemu_args"])
            return cls(**mutable)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"Invalid machine specification: {exc}") from exc

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible, non-secret representation of the spec."""
        result = asdict(self)
        for path_key in ("disk_image", "work_dir", "boot_iso"):
            if result[path_key] is not None:
                result[path_key] = str(result[path_key])
        result["acceleration"] = self.acceleration.value
        result["disk_mode"] = self.disk_mode.value
        result["network"] = self.network.value
        result["host_forwards"] = [list(entry) for entry in self.host_forwards]
        result["command_transport"] = self.command_transport.value
        result["display"]["kind"] = self.display.kind.value
        if self.ssh:
            for path_key in ("private_key_path", "known_hosts_path"):
                if result["ssh"][path_key] is not None:
                    result["ssh"][path_key] = str(result["ssh"][path_key])
        if self.guest_agent:
            result["guest_agent"]["socket_path"] = str(result["guest_agent"]["socket_path"])
        if self.guest_utils and result["guest_utils"]["socket_path"] is not None:
            result["guest_utils"]["socket_path"] = str(result["guest_utils"]["socket_path"])
        if self.guest_utils and self.guest_utils.token_file is not None:
            result["guest_utils"]["token_file"] = str(self.guest_utils.token_file)
        result["labels"] = dict(self.labels)
        result["guest_policy"]["allowed_paths"] = [str(path) for path in self.guest_policy.allowed_paths]
        result["guest_policy"]["allowed_environment_keys"] = list(self.guest_policy.allowed_environment_keys)
        result["guest_policy"]["allowed_working_directories"] = [
            str(path) for path in self.guest_policy.allowed_working_directories
        ]
        result["guest_bootstrap"]["packages"] = list(self.guest_bootstrap.packages)
        result["guest_bootstrap"]["services"] = list(self.guest_bootstrap.services)
        return result


@dataclass(frozen=True, slots=True)
class CommandResult:
    """A completed command execution result from inside a guest VM."""

    command: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    started_at: float
    finished_at: float
    transport: str
    timed_out: bool = False
    output_truncated: bool = False

    @property
    def duration_seconds(self) -> float:
        return self.finished_at - self.started_at

    @property
    def succeeded(self) -> bool:
        return not self.timed_out and self.exit_code == 0


@dataclass(frozen=True, slots=True)
class Screenshot:
    """A captured guest display image and its dimensions."""

    png_bytes: bytes
    width: int
    height: int
    captured_at: float


@dataclass(frozen=True, slots=True)
class GuestFileInfo:
    """Metadata returned for a policy-approved guest file or directory."""

    path: str
    size_bytes: int
    is_directory: bool
    modified_at: float | None = None
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class HostDependency:
    """One named host dependency and the result of locating it."""

    name: str
    available: bool
    required: bool
    path: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class HostDependencyReport:
    """Structured host dependency diagnostic with required and optional tools."""

    dependencies: tuple[HostDependency, ...]

    @property
    def ready(self) -> bool:
        return all(item.available for item in self.dependencies if item.required)


@dataclass(frozen=True, slots=True)
class HostCapabilities:
    """Observed host capabilities; no capability is assumed from platform alone."""

    qemu_binary: str | None
    qemu_available: bool
    kvm_device_present: bool
    kvm_accessible: bool
    virsh_binary: str | None
    libvirt_available: bool
    x11_display: str | None
    x11_available: bool
    pyautogui_available: bool
    notes: tuple[str, ...] = ()

    @property
    def kvm_usable(self) -> bool:
        return self.kvm_device_present and self.kvm_accessible


Command = str | Sequence[str]
