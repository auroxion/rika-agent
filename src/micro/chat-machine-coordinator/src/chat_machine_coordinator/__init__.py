"""Thread-safe per-chat MachineBox approval and lifecycle coordination.

This module is intentionally transport-agnostic.  It records the authoritative
in-process lifecycle required by the bridge; durable approval records are stored
by the bridge before it calls :meth:`approve`.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from threading import RLock


class MachineBindingError(ValueError):
    """Raised when a chat machine lifecycle transition is invalid."""


class MachineBindingState(StrEnum):
    NONE = "none"
    REQUESTED = "requested"
    APPROVED = "approved"
    STARTING = "starting"
    ATTACHED = "attached"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STOPPING = "stopping"
    STOPPED = "stopped"


_TERMINAL_STATES = {
    MachineBindingState.NONE,
    MachineBindingState.FAILED,
    MachineBindingState.CANCELLED,
    MachineBindingState.STOPPED,
}


@dataclass(frozen=True, slots=True)
class MachineBinding:
    chat_id: str
    state: MachineBindingState
    request_id: str | None = None
    approval_nonce: str | None = None
    machine_id: str | None = None
    failure_code: str | None = None

    @property
    def terminal_ready(self) -> bool:
        return self.state is MachineBindingState.ATTACHED and self.machine_id is not None


class ChatMachineCoordinator:
    """Own serialized, per-chat machine binding transitions.

    A terminal input frame must never be interpreted as approval.  Callers must
    first obtain a request, then submit the matching one-use approval nonce.
    """

    def __init__(self) -> None:
        self._bindings: dict[str, MachineBinding] = {}
        self._lock = RLock()

    def binding(self, chat_id: str) -> MachineBinding:
        with self._lock:
            return self._bindings.get(chat_id, MachineBinding(chat_id=chat_id, state=MachineBindingState.NONE))

    def request(self, chat_id: str, request_id: str, approval_nonce: str) -> MachineBinding:
        self._validate_identifiers(chat_id, request_id, approval_nonce)
        with self._lock:
            current = self.binding(chat_id)
            if current.state not in _TERMINAL_STATES:
                if current.state is MachineBindingState.REQUESTED:
                    return current
                raise MachineBindingError("machine binding already exists for chat")
            binding = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.REQUESTED,
                request_id=request_id,
                approval_nonce=approval_nonce,
            )
            self._bindings[chat_id] = binding
            return binding

    def approve(self, chat_id: str, request_id: str, approval_nonce: str) -> MachineBinding:
        self._validate_identifiers(chat_id, request_id, approval_nonce)
        with self._lock:
            current = self.binding(chat_id)
            if current.state is not MachineBindingState.REQUESTED:
                raise MachineBindingError("machine request is not awaiting approval")
            if current.request_id != request_id or current.approval_nonce != approval_nonce:
                raise MachineBindingError("machine approval does not match the active request")
            approved = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.APPROVED,
                request_id=request_id,
                approval_nonce=approval_nonce,
            )
            self._bindings[chat_id] = approved
            return approved

    def begin_start(self, chat_id: str, request_id: str) -> MachineBinding:
        with self._lock:
            current = self.binding(chat_id)
            if current.state is not MachineBindingState.APPROVED or current.request_id != request_id:
                raise MachineBindingError("machine has not been approved for startup")
            starting = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.STARTING,
                request_id=current.request_id,
            )
            self._bindings[chat_id] = starting
            return starting

    def recover_attached(self, chat_id: str, machine_id: str) -> MachineBinding:
        """Restore an attached binding only after the bridge verifies durable guest ownership."""
        self._validate_identifiers(chat_id, machine_id)
        with self._lock:
            current = self.binding(chat_id)
            if current.state not in _TERMINAL_STATES:
                raise MachineBindingError("machine binding already exists for chat")
            recovered = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.ATTACHED,
                request_id=f"recovered-{machine_id}",
                machine_id=machine_id,
            )
            self._bindings[chat_id] = recovered
            return recovered

    def attach(self, chat_id: str, request_id: str, machine_id: str) -> MachineBinding:
        self._validate_identifiers(chat_id, request_id, machine_id)
        with self._lock:
            current = self.binding(chat_id)
            if current.state is not MachineBindingState.STARTING or current.request_id != request_id:
                raise MachineBindingError("machine startup does not match the approved request")
            attached = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.ATTACHED,
                request_id=request_id,
                machine_id=machine_id,
            )
            self._bindings[chat_id] = attached
            return attached

    def fail(self, chat_id: str, request_id: str | None, failure_code: str) -> MachineBinding:
        if not failure_code or len(failure_code) > 64:
            raise MachineBindingError("machine failure code is invalid")
        with self._lock:
            current = self.binding(chat_id)
            if current.state not in {
                MachineBindingState.REQUESTED,
                MachineBindingState.APPROVED,
                MachineBindingState.STARTING,
            }:
                raise MachineBindingError("machine binding cannot fail from its current state")
            if request_id is not None and current.request_id != request_id:
                raise MachineBindingError("machine failure does not match the active request")
            failed = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.FAILED,
                request_id=current.request_id,
                failure_code=failure_code,
            )
            self._bindings[chat_id] = failed
            return failed

    def cancel(self, chat_id: str, request_id: str | None = None) -> MachineBinding:
        with self._lock:
            current = self.binding(chat_id)
            if current.state not in {
                MachineBindingState.REQUESTED,
                MachineBindingState.APPROVED,
                MachineBindingState.STARTING,
            }:
                raise MachineBindingError("machine binding cannot be cancelled from its current state")
            if request_id is not None and current.request_id != request_id:
                raise MachineBindingError("machine cancellation does not match the active request")
            cancelled = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.CANCELLED,
                request_id=current.request_id,
            )
            self._bindings[chat_id] = cancelled
            return cancelled

    def begin_stop(self, chat_id: str) -> MachineBinding:
        with self._lock:
            current = self.binding(chat_id)
            if current.state is MachineBindingState.NONE:
                return current
            if current.state is MachineBindingState.STOPPED:
                return current
            if current.state is not MachineBindingState.ATTACHED:
                raise MachineBindingError("only an attached machine can be stopped")
            stopping = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.STOPPING,
                request_id=current.request_id,
                machine_id=current.machine_id,
            )
            self._bindings[chat_id] = stopping
            return stopping

    def stopped(self, chat_id: str) -> MachineBinding:
        with self._lock:
            current = self.binding(chat_id)
            if current.state is MachineBindingState.NONE:
                return current
            if current.state is not MachineBindingState.STOPPING:
                raise MachineBindingError("machine is not stopping")
            stopped = MachineBinding(
                chat_id=chat_id,
                state=MachineBindingState.STOPPED,
                request_id=current.request_id,
            )
            self._bindings[chat_id] = stopped
            return stopped

    def clear(self, chat_id: str) -> MachineBinding:
        """Drop terminal lifecycle state after durable cleanup has completed."""
        with self._lock:
            self._bindings.pop(chat_id, None)
            return MachineBinding(chat_id=chat_id, state=MachineBindingState.NONE)

    @staticmethod
    def _validate_identifiers(*values: str) -> None:
        if any(not isinstance(value, str) or not value or len(value) > 128 for value in values):
            raise MachineBindingError("machine binding identifier is invalid")


__all__ = [
    "ChatMachineCoordinator",
    "MachineBinding",
    "MachineBindingError",
    "MachineBindingState",
]
