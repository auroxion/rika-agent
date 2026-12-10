"""Container sandbox for aira: the desktop an agent can see and drive.

Replaces the QEMU/MachineBox virtual machine with a rootless container served
over the Docker Engine API, so Kiri, podman and docker are interchangeable.
"""

from .client import DesktopChannelError, DesktopClient
from .engine import DockerEngine, EngineError
from .machine import (
    ContainerMachine,
    DisplayError,
    GuestNotReadyError,
    MachineStateError,
    create_kwargs,
)
from .manager import (
    BootTimeoutError,
    ContainerMachineManager,
    MachineReadiness,
    ManagedMachineRecord,
)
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

__all__ = [
    "BootTimeoutError",
    "CommandResult",
    "ContainerMachine",
    "ContainerMachineManager",
    "DesktopChannelError",
    "DesktopClient",
    "DisplayConfig",
    "DisplayError",
    "DisplayKind",
    "DisplayStream",
    "DockerEngine",
    "EngineError",
    "GuestFileInfo",
    "GuestNotReadyError",
    "MachineReadiness",
    "MachineSpec",
    "MachineState",
    "MachineStateError",
    "ManagedMachineRecord",
    "NetworkMode",
    "PreviewFrame",
    "Screenshot",
    "create_kwargs",
]
