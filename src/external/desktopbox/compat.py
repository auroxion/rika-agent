"""The machinebox surface, backed by containers.

The bridge imports a fixed set of names from the VM backend. This module
re-exports those names against the container backend, so swapping the sandbox
is one import line rather than a rewrite of every call site. VM-only knobs
(disk images, QMP sockets, guest bootstrap) are accepted and ignored: there is
no guest to bootstrap and no disk to overlay.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .engine import EngineError
from .machine import (
    ContainerMachine,
    DisplayError,
    DisplayPreview,
    GuestNotReadyError,
    MachineStateError,
    TerminalFrame,
)
from .manager import ContainerMachineManager, MachineReadiness, ManagedMachineRecord
from .models import (
    CommandResult,
    DisplayConfig,
    DisplayKind,
    DisplayStream,
    GuestFileInfo,
    MachineSpec,
    MachineState,
    NetworkMode,
    PreviewFrame,
    Screenshot,
)


class DiskMode(StrEnum):
    """Accepted for compatibility; a container has no disk overlay."""

    DIRECT = "direct"
    GHOST = "ghost"
    COPY = "copy"


class AccelerationMode(StrEnum):
    AUTO = "auto"
    KVM = "kvm"
    TCG = "tcg"


class CommandTransport(StrEnum):
    GUEST_UTILS = "guest-utils"
    SSH = "ssh"


@dataclass(frozen=True, slots=True)
class GuestUtilsConfig:
    protocol_version: int = 2
    socket_path: Path | None = None
    token_file: Path | None = None


@dataclass(frozen=True, slots=True)
class GuestOperationPolicy:
    allowed_paths: tuple[Path, ...] = ()
    allowed_working_directories: tuple[Path, ...] = ()
    max_file_bytes: int | None = None
    max_command_seconds: float = 300.0
    allow_sudo: bool = False
    allowed_environment_keys: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class QemuRuntime:
    """Present so the old attach path type-checks; never used by containers."""

    qmp_socket_path: Path | None = None
    guest_agent_socket_path: Path | None = None
    guest_utils_socket_path: Path | None = None
    vnc_port: int | None = None
    kvm_enabled: bool = False
    command: tuple[str, ...] = ()


class VirtualMachine(ContainerMachine):
    """Alias so `VirtualMachine.attach` call sites keep a target."""

    @classmethod
    def attach(cls, spec: MachineSpec, runtime: QemuRuntime | None = None, *,
               effective_disk: Path | None = None) -> "VirtualMachine":  # pragma: no cover - bridge path
        raise MachineStateError(
            "VirtualMachine.attach is a VM-era entry point; adopt the container record instead"
        )


# The bridge names the manager `ManagedMachineManager`; the container manager
# already answers every call it makes (start, stop, remove, list, list_managed,
# list_definitions), so the VM-era name is an alias rather than a second class.
ManagedMachineManager = ContainerMachineManager


def sandbox_image(default: str = "aira/desktop:latest") -> str:
    return os.environ.get("AIRA_SANDBOX_IMAGE", default)


# Deliberate re-export shim: aira_backend.py imports this surface by name
# ("from desktopbox.compat import ..."), so the names below are the contract.
__all__ = [
    "AccelerationMode",
    "CommandResult",
    "CommandTransport",
    "ContainerMachine",
    "ContainerMachineManager",
    "DiskMode",
    "DisplayConfig",
    "DisplayError",
    "DisplayKind",
    "DisplayPreview",
    "DisplayStream",
    "EngineError",
    "GuestFileInfo",
    "GuestNotReadyError",
    "GuestOperationPolicy",
    "GuestUtilsConfig",
    "MachineReadiness",
    "MachineSpec",
    "MachineState",
    "MachineStateError",
    "ManagedMachineManager",
    "ManagedMachineRecord",
    "NetworkMode",
    "PreviewFrame",
    "QemuRuntime",
    "Screenshot",
    "TerminalFrame",
    "VirtualMachine",
    "sandbox_image",
]
