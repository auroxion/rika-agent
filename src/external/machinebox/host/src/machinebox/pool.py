"""Optional in-memory warm pool for reusable prestarted VM sandboxes."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

from .errors import MachineStateError
from .machine import VirtualMachine
from .models import MachineSpec, MachineState


class WarmPool:
    """Maintain a bounded, caller-owned set of prestarted virtual machines.

    The pool intentionally does not implement an eviction daemon or persistent
    registry. Applications choose when to call :meth:`warm`, :meth:`acquire`,
    and :meth:`close`, keeping lifecycle and resource ownership explicit.
    """

    def __init__(self, spec_factory: Callable[[], MachineSpec], *, target_size: int = 1) -> None:
        if target_size < 1:
            raise ValueError("target_size must be at least 1.")
        self.spec_factory = spec_factory
        self.target_size = target_size
        self._idle: deque[VirtualMachine] = deque()
        self._leased: set[int] = set()
        # Lease bookkeeping must be atomic when callers warm, acquire, and
        # release from multiple threads (the documented pool use case).
        self._lock = threading.RLock()

    @property
    def idle_count(self) -> int:
        """Number of running or paused machines ready for acquisition."""
        with self._lock:
            return len(self._idle)

    @property
    def leased_count(self) -> int:
        """Number of machines currently leased to callers."""
        with self._lock:
            return len(self._leased)

    def warm(self) -> None:
        """Start machines until the configured idle target is reached."""
        while True:
            with self._lock:
                if len(self._idle) >= self.target_size:
                    return
            machine = VirtualMachine.create(self.spec_factory())
            machine.start()
            with self._lock:
                self._idle.append(machine)

    def acquire(self) -> VirtualMachine:
        """Lease one warmed machine, starting a new one only if none is idle."""
        with self._lock:
            machine = self._idle.popleft() if self._idle else None
        if machine is None:
            machine = VirtualMachine.create(self.spec_factory())
            machine.start()
        else:
            if machine.state is MachineState.PAUSED:
                machine.resume()
            if machine.state is not MachineState.RUNNING:
                raise MachineStateError(
                    f"Warm pool encountered machine in unexpected state {machine.state.value!r}."
                )
        with self._lock:
            self._leased.add(id(machine))
        return machine

    def release(self, machine: VirtualMachine, *, pause: bool = True) -> None:
        """Return a leased machine to the pool, optionally pausing it first."""
        with self._lock:
            if id(machine) not in self._leased:
                raise MachineStateError(
                    "Cannot release a machine that was not acquired from this pool."
                )
            self._leased.remove(id(machine))
        if machine.state is MachineState.RUNNING and pause:
            machine.pause()
        if machine.state not in {MachineState.RUNNING, MachineState.PAUSED}:
            raise MachineStateError("Cannot return a stopped or failed machine to the warm pool.")
        with self._lock:
            if len(self._idle) < self.target_size:
                self._idle.append(machine)
                return
        machine.stop()

    def close(self) -> None:
        """Stop all idle machines; callers must release leased machines themselves first."""
        while True:
            with self._lock:
                if not self._idle:
                    return
                machine = self._idle.popleft()
            machine.stop()
