"""Domain-specific exceptions for Linux virtual computer control."""

from __future__ import annotations


class VirtualComputerError(RuntimeError):
    """Base class for all library errors."""


class ConfigurationError(VirtualComputerError):
    """Raised when a machine specification is invalid or incomplete."""


class CapabilityError(VirtualComputerError):
    """Raised when a required host capability is absent."""


class BackendUnavailableError(CapabilityError):
    """Raised when the requested VM backend is not installed or usable."""


class MachineStateError(VirtualComputerError):
    """Raised when an operation is invalid in the VM's current lifecycle state."""


class MachineStartError(VirtualComputerError):
    """Raised when a VM fails to launch successfully."""


class MachineStopError(VirtualComputerError):
    """Raised when a VM does not stop cleanly."""


class TransportError(VirtualComputerError):
    """Base class for guest command transport failures."""


class GuestNotReadyError(TransportError):
    """Raised when a guest command transport is not yet reachable."""


class GuestCommandError(TransportError):
    """Raised when a guest command cannot be launched or queried."""


class GuestCommandTimeout(GuestCommandError):
    """Raised when a guest command exceeds its configured timeout."""


class DisplayError(VirtualComputerError):
    """Raised for VM display capture and input-injection failures."""


class UnsupportedOperationError(VirtualComputerError):
    """Raised for an optional backend feature that is not implemented or configured."""
