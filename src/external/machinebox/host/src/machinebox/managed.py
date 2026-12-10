"""Durable lifecycle management for Machinebox VMs started across CLI invocations."""

from __future__ import annotations

import builtins
import fcntl
import json
import os
import re
import shutil
import shlex
import signal
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .control import QemuControl
from .errors import ConfigurationError, GuestNotReadyError, MachineStateError
from .machine import VirtualMachine
from .models import (
    Command,
    CommandResult,
    CommandTransport,
    DiskMode,
    GuestFileInfo,
    GuestOperationPolicy,
    GuestUtilsConfig,
    MachineSpec,
)
from .overlays import discard_overlay
from .storage import DataDirectory
from .transports import GuestAgentTransport, GuestAsyncStatus, GuestTransport, GuestUtilsTransport, SSHTransport

_MACHINE_ID = re.compile(r"^[a-f0-9]{12}$")
# Path components that must be refused when the policy forbids sudo, so
# ``/usr/bin/sudo``, ``env sudo`` and friends cannot smuggle it past a
# literal-token check (audit M2).
_SUDO_BANNED_TOKENS = frozenset({"sudo", "sudoedit"})
_SUDO_BANNED_BASENAMES = frozenset(
    {name + "/sudo" for name in ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin")}
)


@dataclass(frozen=True, slots=True)
class ManagedMachineDefinition:
    """Desired persistent VM configuration, independent of a running QEMU process."""

    machine_id: str
    spec: MachineSpec
    created_at: float
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "machine_id": self.machine_id,
            "spec": self.spec.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ManagedMachineDefinition:
        try:
            machine_id = str(value["machine_id"])
            if not _MACHINE_ID.fullmatch(machine_id):
                raise ValueError("invalid machine ID")
            spec = MachineSpec.from_dict(dict(value["spec"]))
            if spec.machine_id not in {None, machine_id}:
                raise ValueError("definition machine ID does not match its specification")
            return cls(
                machine_id=machine_id,
                spec=replace(spec, machine_id=machine_id),
                created_at=float(value["created_at"]),
                updated_at=float(value["updated_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigurationError("Invalid managed machine definition.") from exc


@dataclass(frozen=True, slots=True)
class ManagedMachineInfo:
    """One persistent VM definition paired with its optional active runtime record."""

    definition: ManagedMachineDefinition
    record: ManagedMachineRecord | None

    @property
    def state(self) -> str:
        """Return a simple Docker-shaped state name for display and JSON consumers."""
        return "running" if self.record else "stopped"


@dataclass(frozen=True, slots=True)
class MachineReadiness:
    """Independent readiness observations for a managed guest."""

    qemu_ready: bool
    guest_channel_ready: bool
    command_ready: bool
    desktop_ready: bool | None
    network_ready: bool | None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "qemu_ready": self.qemu_ready,
            "guest_channel_ready": self.guest_channel_ready,
            "command_ready": self.command_ready,
            "desktop_ready": self.desktop_ready,
            "network_ready": self.network_ready,
            "detail": self.detail,
        }


class BootTimeoutError(GuestNotReadyError):
    """Raised when watch_boot() exhausts its deadline before the guest is ready."""


@dataclass(frozen=True, slots=True)
class MachinePing:
    """One fast, non-blocking boot-status observation for a managed guest."""

    machine_id: str
    qemu_alive: bool
    channel_connectable: bool
    command_ready: bool | None
    uptime_seconds: float
    detail: str = ""

    @property
    def booted(self) -> bool:
        """True once guest commands are known to execute."""
        return self.command_ready is True

    def to_dict(self) -> dict[str, Any]:
        return {
            "machine_id": self.machine_id,
            "qemu_alive": self.qemu_alive,
            "channel_connectable": self.channel_connectable,
            "command_ready": self.command_ready,
            "uptime_seconds": round(self.uptime_seconds, 3),
            "booted": self.booted,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class ManagedMachineRecord:
    """The minimal durable data needed to control one verified QEMU process."""

    machine_id: str
    pid: int
    process_start_ticks: str
    started_at: float
    spec: MachineSpec
    effective_disk: Path
    qmp_socket_path: Path
    guest_agent_socket_path: Path | None
    guest_utils_socket_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "machine_id": self.machine_id,
            "pid": self.pid,
            "process_start_ticks": self.process_start_ticks,
            "started_at": self.started_at,
            "spec": self.spec.to_dict(),
            "effective_disk": str(self.effective_disk),
            "qmp_socket_path": str(self.qmp_socket_path),
            "guest_agent_socket_path": (
                str(self.guest_agent_socket_path) if self.guest_agent_socket_path else None
            ),
            "guest_utils_socket_path": (
                str(self.guest_utils_socket_path) if self.guest_utils_socket_path else None
            ),
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ManagedMachineRecord:
        try:
            machine_id = str(value["machine_id"])
            if not _MACHINE_ID.fullmatch(machine_id):
                raise ValueError("invalid machine ID")
            guest_socket = value.get("guest_agent_socket_path")
            guest_utils_socket = value.get("guest_utils_socket_path")
            return cls(
                machine_id=machine_id,
                pid=int(value["pid"]),
                process_start_ticks=str(value["process_start_ticks"]),
                started_at=float(value["started_at"]),
                spec=MachineSpec.from_dict(dict(value["spec"])),
                effective_disk=Path(str(value["effective_disk"])),
                qmp_socket_path=Path(str(value["qmp_socket_path"])),
                guest_agent_socket_path=Path(str(guest_socket)) if guest_socket else None,
                guest_utils_socket_path=Path(str(guest_utils_socket)) if guest_utils_socket else None,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigurationError("Invalid managed machine runtime record.") from exc


class ManagedMachineManager:
    """Manage durable QEMU lifecycles through records held below a private data directory.

    Starting a machine returns after QEMU is launched; the process is deliberately
    independent of the calling CLI process. Subsequent commands select the same
    active machine through its generated ``machine_id`` and its private QMP/QGA
    sockets. Records are accepted only while the PID and Linux process-start time
    still match, protecting stop operations from a recycled PID.
    """

    def __init__(self, data_dir: Path) -> None:
        self.data = DataDirectory(data_dir)
        self.records_dir = self.data.root / "active-machines"
        self.definitions_dir = self.data.root / "machine-definitions"
        self.locks_dir = self.data.root / "machine-locks"
        self.quarantine_dir = self.data.root / "quarantine"
        for directory in (self.records_dir, self.definitions_dir, self.locks_dir, self.quarantine_dir):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.chmod(0o700)
        # Long-lived guest transports keyed by machine ID. Reusing one channel
        # per guest avoids per-call connection churn, which the virtio-serial
        # path handles unreliably (responses can be lost across rapid
        # connect/handle/close cycles).
        self._transport_cache: dict[str, GuestTransport] = {}

    def start(
        self,
        spec: MachineSpec,
        *,
        machine_id: str | None = None,
        wait_ready: bool = False,
        timeout_seconds: float = 180.0,
    ) -> ManagedMachineRecord:
        """Launch QEMU independently of this manager process and save its runtime record."""
        identifier = machine_id or spec.machine_id or self._new_machine_id()
        self._validate_machine_id(identifier)
        with self._machine_lock(identifier):
            definition = self._create_unlocked(spec, identifier)
            record_path = self._record_path(identifier)
            if record_path.exists():
                record = self._read_record(identifier)
                if self.is_active(record):
                    raise MachineStateError(f"Machine ID {identifier} is already active.")
                self._discard_record(record)

            runtime_spec = self._runtime_spec(definition.spec, identifier)
            machine = VirtualMachine.create(runtime_spec)
            try:
                machine.start()
                runtime = machine.runtime
                pid = machine.process_id
                if runtime is None or pid is None:
                    raise MachineStateError("QEMU started without runtime metadata or a process ID.")
                start_ticks = self._process_start_ticks(pid)
                if start_ticks is None:
                    raise MachineStateError("QEMU exited before Machinebox could persist its runtime record.")
                record = ManagedMachineRecord(
                    machine_id=identifier,
                    pid=pid,
                    process_start_ticks=start_ticks,
                    started_at=time.time(),
                    spec=runtime_spec,
                    effective_disk=machine.effective_disk or runtime_spec.disk_image,
                    qmp_socket_path=runtime.qmp_socket_path,
                    guest_agent_socket_path=runtime.guest_agent_socket_path,
                    guest_utils_socket_path=runtime.guest_utils_socket_path,
                )
                self._write_record(record)
                self._write_bootstrap_declaration(identifier, runtime_spec)
                self._append_event(identifier, "started", {"pid": pid, "transport": runtime_spec.command_transport.value})
            except Exception:
                try:
                    machine.stop()
                except Exception:
                    pass
                raise
        if wait_ready:
            self.wait_ready(identifier, timeout_seconds=timeout_seconds)
        return record

    def create(
        self,
        spec: MachineSpec,
        *,
        machine_id: str | None = None,
    ) -> ManagedMachineDefinition:
        """Create or resolve a durable definition without starting QEMU."""
        identifier = machine_id or spec.machine_id or self._new_machine_id()
        self._validate_machine_id(identifier)
        with self._machine_lock(identifier):
            return self._create_unlocked(spec, identifier)

    def _create_unlocked(self, spec: MachineSpec, identifier: str) -> ManagedMachineDefinition:
        """Create or resolve a definition while the caller owns its machine lock."""
        normalized = replace(spec, machine_id=identifier)
        path = self._definition_path(identifier)
        if path.exists():
            existing = self._read_definition(identifier)
            if existing.spec != normalized:
                raise MachineStateError(
                    f"Machine ID {identifier} already has a different persisted definition."
                )
            return existing
        now = time.time()
        definition = ManagedMachineDefinition(
            machine_id=identifier,
            spec=normalized,
            created_at=now,
            updated_at=now,
        )
        self._write_definition(definition)
        return definition

    def get_definition(self, machine_id: str) -> ManagedMachineDefinition:
        """Return one durable VM definition by its stable machine ID."""
        return self._read_definition(machine_id)

    def list_definitions(self) -> list[ManagedMachineDefinition]:
        """Return readable definitions and quarantine malformed recovery evidence."""
        definitions: list[ManagedMachineDefinition] = []
        for path in sorted(self.definitions_dir.glob("*.json")):
            try:
                definitions.append(ManagedMachineDefinition.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, json.JSONDecodeError, ConfigurationError):
                self._quarantine(path, "invalid-definition")
        return definitions

    def start_id(
        self,
        machine_id: str,
        *,
        wait_ready: bool = False,
        timeout_seconds: float = 180.0,
    ) -> ManagedMachineRecord:
        """Start a persisted stopped definition under its existing stable ID."""
        definition = self.get_definition(machine_id)
        return self.start(
            definition.spec,
            machine_id=definition.machine_id,
            wait_ready=wait_ready,
            timeout_seconds=timeout_seconds,
        )

    def run(
        self,
        spec: MachineSpec,
        *,
        machine_id: str | None = None,
        wait_ready: bool = False,
        timeout_seconds: float = 180.0,
    ) -> ManagedMachineRecord:
        """Create-or-resolve a definition and start it, like a VM-scoped ``docker run``."""
        return self.start(
            spec,
            machine_id=machine_id,
            wait_ready=wait_ready,
            timeout_seconds=timeout_seconds,
        )

    def restart(
        self,
        machine_id: str,
        *,
        wait_ready: bool = False,
        timeout_seconds: float = 180.0,
    ) -> ManagedMachineRecord:
        """Stop an active definition when necessary and start it again under the same ID."""
        try:
            self.get(machine_id)
        except MachineStateError:
            pass
        else:
            self.stop(machine_id)
        return self.start_id(machine_id, wait_ready=wait_ready, timeout_seconds=timeout_seconds)

    def list_managed(
        self, *, include_stopped: bool = False, labels: dict[str, str] | None = None
    ) -> list[ManagedMachineInfo]:
        """Return managed definitions filtered by optional exact labels."""
        active = {record.machine_id: record for record in self.list()}
        if not include_stopped:
            infos = [
                ManagedMachineInfo(self.get_definition(machine_id), record)
                for machine_id, record in sorted(active.items())
                if self._definition_path(machine_id).exists()
            ]
        else:
            infos = [
                ManagedMachineInfo(definition, active.pop(definition.machine_id, None))
                for definition in self.list_definitions()
            ]
            # Preserve 0.5.0 records whose definition has not yet been created.
            for machine_id, record in sorted(active.items()):
                definition = ManagedMachineDefinition(
                    machine_id=machine_id,
                    spec=record.spec,
                    created_at=record.started_at,
                    updated_at=record.started_at,
                )
                infos.append(ManagedMachineInfo(definition, record))
        if labels:
            infos = [
                item
                for item in infos
                if all(item.definition.spec.labels.get(key) == value for key, value in labels.items())
            ]
        return sorted(infos, key=lambda item: item.definition.machine_id)

    def logs(self, machine_id: str, *, tail_lines: int = 100) -> dict[str, str]:
        """Return bounded retained QEMU stdout/stderr log tails without attaching to the guest."""
        self._validate_machine_id(machine_id)
        if tail_lines < 1 or tail_lines > 10000:
            raise ConfigurationError("tail_lines must be between 1 and 10000.")
        artifacts = self._runtime_dir(machine_id) / "artifacts"
        return {
            "stdout": self._tail_log(artifacts / "qemu-stdout.log", tail_lines),
            "stderr": self._tail_log(artifacts / "qemu-stderr.log", tail_lines),
        }

    def remove(self, machine_id: str, *, force: bool = False) -> None:
        self._drop_transport(machine_id)
        """Remove a stopped definition and Machinebox-owned artifacts, never its base disk image."""
        self.get_definition(machine_id)
        try:
            self.get(machine_id)
        except MachineStateError:
            pass
        else:
            if not force:
                raise MachineStateError(
                    f"Machine ID {machine_id} is active; stop it first or use force=True."
                )
            self.stop(machine_id)
        self._definition_path(machine_id).unlink(missing_ok=True)
        self._record_path(machine_id).unlink(missing_ok=True)
        shutil.rmtree(self._runtime_dir(machine_id), ignore_errors=True)

    def get(self, machine_id: str) -> ManagedMachineRecord:
        """Return a verified record without destroying recoverable running state."""
        record = self._read_record(machine_id)
        if not self._pid_matches(record):
            self._discard_record(record)
            raise MachineStateError(f"Machine ID {machine_id} is not active (the runtime record was stale).")
        if not record.qmp_socket_path.exists():
            raise MachineStateError(
                f"Machine ID {machine_id} still owns a matching QEMU PID, but its QMP endpoint is unavailable; the runtime record was retained for recovery."
            )
        return record

    def list(self) -> list[ManagedMachineRecord]:
        """Return matching-PID records and quarantine malformed recovery evidence."""
        records: list[ManagedMachineRecord] = []
        for path in sorted(self.records_dir.glob("*.json")):
            try:
                record = ManagedMachineRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, ConfigurationError):
                self._quarantine(path, "invalid-runtime-record")
                continue
            if self._pid_matches(record):
                # Preserve a matching-PID record with a missing endpoint for
                # recovery, but never misreport it as an active controllable VM.
                if record.qmp_socket_path.exists():
                    records.append(record)
                continue
            self._discard_record(record)
        return records

    def is_active(self, record: ManagedMachineRecord) -> bool:
        """Verify PID identity and the private QMP socket before an ID is trusted."""
        return self._pid_alive(record) and record.qmp_socket_path.exists()

    def _pid_matches(self, record: ManagedMachineRecord) -> bool:
        return self._process_start_ticks(record.pid) == record.process_start_ticks

    def _pid_alive(self, record: ManagedMachineRecord) -> bool:
        """True while the exact QEMU process exists and is not a zombie.

        A zombie means the process already exited and only awaits reaping by
        its parent; treating it as alive made ``stop()`` wait out its whole
        deadline and report a failed stop even though QEMU had terminated.
        """
        if not self._pid_matches(record):
            return False
        state = self._process_state(record.pid)
        return state is not None and state not in {"Z", "X", "x"}

    @staticmethod
    def _process_state(pid: int) -> str | None:
        try:
            payload = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            closing = payload.rfind(")")
            return payload[closing + 2 :].split()[0]
        except (OSError, IndexError):
            return None

    def status(self, machine_id: str) -> dict[str, Any]:
        """Return durable and QMP-reported status for one active managed machine."""
        record = self.get(machine_id)
        status = QemuControl(record.qmp_socket_path).status()
        return {
            "machine_id": record.machine_id,
            "pid": record.pid,
            "started_at": record.started_at,
            "disk_mode": record.spec.disk_mode.value,
            "effective_disk": str(record.effective_disk),
            "qmp_socket_path": str(record.qmp_socket_path),
            "guest_agent_socket_path": (
                str(record.guest_agent_socket_path) if record.guest_agent_socket_path else None
            ),
            "guest_utils_socket_path": (
                str(record.guest_utils_socket_path) if record.guest_utils_socket_path else None
            ),
            "qemu_status": status,
        }

    def exec(
        self,
        machine_id: str,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        environment: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> CommandResult:
        """Run a policy-bounded command through an existing active machine."""
        record = self.get(machine_id)
        policy = record.spec.guest_policy
        if timeout_seconds > policy.max_command_seconds:
            raise ConfigurationError("Command timeout exceeds the managed machine guest_policy limit.")
        if environment and "*" not in policy.allowed_environment_keys and any(key not in policy.allowed_environment_keys for key in environment):
            raise ConfigurationError("guest_policy forbids one or more requested environment variable keys.")
        if cwd is not None:
            self._ensure_allowed_working_directory(record.spec, cwd)
        command_parts = (command,) if isinstance(command, str) else tuple(command)
        self._ensure_sudo_policy(policy, command_parts)
        transport = self._cached_transport(machine_id, record.spec)
        if transport is None:
            raise GuestNotReadyError("This managed machine has no configured guest command transport.")
        result = transport.run(
            command,
            timeout_seconds=timeout_seconds,
            environment=environment,
            cwd=cwd,
        )
        self._append_event(
            machine_id,
            "command",
            {
                "argv": list(result.command),
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "duration_seconds": result.duration_seconds,
            },
        )
        return result

    def exec_iter(
        self,
        machine_id: str,
        command: Command,
        *,
        timeout_seconds: float = 60.0,
        poll_interval_seconds: float = 0.3,
        environment: dict[str, str] | None = None,
        cwd: str | None = None,
        cancel_event: object | None = None,
    ) -> Iterator[GuestAsyncStatus]:
        """Run a policy-bounded command asynchronously, yielding status.

        Long agent commands must use this instead of :meth:`exec` so the
        single virtio-serial channel stays responsive for terminal and
        preview operations. The final status carries ``running=False``.
        """
        record = self.get(machine_id)
        policy = record.spec.guest_policy
        if timeout_seconds > policy.max_command_seconds:
            raise ConfigurationError("Command timeout exceeds the managed machine guest_policy limit.")
        if environment and "*" not in policy.allowed_environment_keys and any(key not in policy.allowed_environment_keys for key in environment):
            raise ConfigurationError("guest_policy forbids one or more requested environment variable keys.")
        if cwd is not None:
            self._ensure_allowed_working_directory(record.spec, cwd)
        command_parts = (command,) if isinstance(command, str) else tuple(command)
        self._ensure_sudo_policy(policy, command_parts)
        transport = self._cached_transport(machine_id, record.spec)
        if transport is None:
            raise GuestNotReadyError("This managed machine has no configured guest command transport.")
        started_at = time.time()
        final_status: GuestAsyncStatus | None = None
        for status in transport.run_iter(
            command,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
            environment=environment,
            cwd=cwd,
            cancel_event=cancel_event,
        ):
            if not status.running:
                final_status = status
            yield status
        assert final_status is not None
        self._append_event(
            machine_id,
            "command",
            {
                "argv": list(final_status.operation_id and command_parts),
                "exit_code": final_status.exit_code,
                "timed_out": final_status.timed_out,
                "duration_seconds": round(time.time() - started_at, 3),
            },
        )

    def put_file(self, machine_id: str, local_path: Path, guest_path: str) -> GuestFileInfo:
        """Transfer a bounded host file into the configured guest policy roots."""
        record = self.get(machine_id)
        content = local_path.read_bytes()
        limit = record.spec.guest_policy.max_file_bytes
        if limit is not None and len(content) > limit:
            raise ConfigurationError("Local file exceeds the managed machine guest_policy file limit.")
        self._ensure_allowed_guest_path(record.spec, guest_path)
        info = self._guest_utils_transport_cached(machine_id, record).write_file(guest_path, content)
        self._append_event(machine_id, "file_put", {"guest_path": guest_path, "size_bytes": len(content)})
        return info

    def get_file(self, machine_id: str, guest_path: str, local_path: Path) -> GuestFileInfo:
        """Transfer one bounded guest file to a host path using an atomic local write."""
        record = self.get(machine_id)
        self._ensure_allowed_guest_path(record.spec, guest_path)
        content = self._guest_utils_transport_cached(machine_id, record).read_file(guest_path)
        limit = record.spec.guest_policy.max_file_bytes
        if limit is not None and len(content) > limit:
            raise ConfigurationError("Guest file exceeded the managed machine guest_policy file limit.")
        local_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".machinebox-", dir=local_path.parent)
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(local_path)
            local_path.chmod(0o600)
        finally:
            temporary.unlink(missing_ok=True)
        info = self._guest_utils_transport_cached(machine_id, record).stat(guest_path, checksum=True)
        self._append_event(machine_id, "file_get", {"guest_path": guest_path, "size_bytes": len(content)})
        return info

    def stat_file(self, machine_id: str, guest_path: str, *, checksum: bool = False) -> GuestFileInfo:
        """Return structured metadata for a guest file under configured policy roots."""
        record = self.get(machine_id)
        self._ensure_allowed_guest_path(record.spec, guest_path)
        return self._guest_utils_transport_cached(machine_id, record).stat(guest_path, checksum=checksum)

    def list_files(self, machine_id: str, guest_path: str) -> tuple[GuestFileInfo, ...]:
        """List a guest directory under configured policy roots."""
        record = self.get(machine_id)
        self._ensure_allowed_guest_path(record.spec, guest_path)
        return self._guest_utils_transport_cached(machine_id, record).listdir(guest_path)

    def make_directory(self, machine_id: str, guest_path: str, *, parents: bool = True) -> GuestFileInfo:
        """Create a guest directory under configured policy roots."""
        record = self.get(machine_id)
        self._ensure_allowed_guest_path(record.spec, guest_path)
        return self._guest_utils_transport_cached(machine_id, record).mkdir(guest_path, parents=parents)

    def readiness(self, machine_id: str) -> MachineReadiness:
        """Probe QEMU, guest channel, command, desktop, and guest network independently."""
        record = self.get(machine_id)
        channel_ready = False
        command_ready = False
        desktop_ready: bool | None = None
        network_ready: bool | None = None
        detail = ""
        try:
            guest_utils = self._guest_utils_transport_cached(machine_id, record)
            guest_utils.ping(timeout_seconds=10.0)
            channel_ready = True
            command_ready = self.exec(machine_id, ["true"], timeout_seconds=15).exit_code == 0
            desktop = self.exec(machine_id, ["mbox-guest-status", "--json"], timeout_seconds=15)
            if desktop.succeeded:
                try:
                    desktop_ready = bool(json.loads(desktop.stdout).get("x11_ready"))
                except json.JSONDecodeError:
                    desktop_ready = False
            if record.spec.network.value != "none":
                network_result = self.exec(
                    machine_id,
                    ["sh", "-lc", "ip route get 1.1.1.1 >/dev/null"],
                    timeout_seconds=15,
                )
                network_ready = network_result.succeeded
        except Exception as exc:
            detail = str(exc)
        readiness = MachineReadiness(
            qemu_ready=True,
            guest_channel_ready=channel_ready,
            command_ready=command_ready,
            desktop_ready=desktop_ready,
            network_ready=network_ready,
            detail=detail,
        )
        self._append_event(machine_id, "readiness", readiness.to_dict())
        return readiness

    def events(self, machine_id: str, *, limit: int = 200) -> builtins.list[dict[str, Any]]:
        """Return a bounded newest-last managed event timeline."""
        self._validate_machine_id(machine_id)
        if limit < 1 or limit > 10000:
            raise ConfigurationError("event limit must be between 1 and 10000.")
        path = self._runtime_dir(machine_id) / "artifacts" / "events.jsonl"
        try:
            with path.open("r", encoding="utf-8") as source:
                lines = source.readlines()[-limit:]
            records = [json.loads(line) for line in lines if line]
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError) as exc:
            raise MachineStateError(f"Could not read managed event history for {machine_id}.") from exc
        return [item for item in records if isinstance(item, dict)]

    def artifacts(self, machine_id: str) -> builtins.list[str]:
        """List Machinebox-owned artifact files for one machine without exposing its base disk."""
        self._validate_machine_id(machine_id)
        directory = self._runtime_dir(machine_id) / "artifacts"
        if not directory.exists():
            return []
        return [str(path) for path in sorted(path for path in directory.rglob("*") if path.is_file())]

    def provenance(self, machine_id: str) -> dict[str, Any]:
        """Return stable image, transport, label, and declarative bootstrap provenance."""
        definition = self.get_definition(machine_id)
        spec = definition.spec
        return {
            "machine_id": machine_id,
            "name": spec.name,
            "labels": dict(spec.labels),
            "disk_image": str(spec.disk_image),
            "disk_mode": spec.disk_mode.value,
            "command_transport": spec.command_transport.value,
            "guest_utils_protocol_version": spec.guest_utils.protocol_version if spec.guest_utils else None,
            "guest_compatibility": {
                "os_profile": spec.guest_compatibility.os_profile,
                "init_system": spec.guest_compatibility.init_system,
                "desktop": spec.guest_compatibility.desktop,
                "guest_utils_version": spec.guest_compatibility.guest_utils_version,
            },
            "bootstrap": {
                "packages": list(spec.guest_bootstrap.packages),
                "services": list(spec.guest_bootstrap.services),
                "desktop": spec.guest_bootstrap.desktop,
                "marker_name": spec.guest_bootstrap.marker_name,
            },
            "created_at": definition.created_at,
            "updated_at": definition.updated_at,
        }

    def ping(self, machine_id: str, *, probe_commands: bool = True) -> MachinePing:
        """Return one fast boot-status observation without blocking on the guest.

        Stages are cumulative and cheap: QEMU liveness is a PID/QMP check, the
        channel check is a short hello handshake, and only ``probe_commands``
        runs a harmless guest command. Nothing here ever waits longer than one
        command timeout; callers should poll ping()/watch_boot() instead of
        open-ended sleeps.
        """
        self._validate_machine_id(machine_id)
        record = self._read_record(machine_id)
        started = record.started_at
        alive = self.is_active(record)
        if not alive:
            return MachinePing(
                machine_id=machine_id,
                qemu_alive=False,
                channel_connectable=False,
                command_ready=None,
                uptime_seconds=max(0.0, time.time() - started),
                detail="QEMU process or its QMP endpoint is gone.",
            )
        channel_ok = False
        detail = ""
        if record.guest_utils_socket_path is not None and record.guest_utils_socket_path.exists():
            try:
                transport = self._guest_utils_transport_cached(machine_id, record)
                transport.ping(timeout_seconds=5.0)
                channel_ok = True
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
        else:
            detail = "guest-utils socket does not exist yet."
        if not channel_ok:
            return MachinePing(
                machine_id=machine_id,
                qemu_alive=True,
                channel_connectable=False,
                command_ready=None,
                uptime_seconds=max(0.0, time.time() - started),
                detail=detail,
            )
        if not probe_commands:
            return MachinePing(
                machine_id=machine_id,
                qemu_alive=True,
                channel_connectable=True,
                command_ready=None,
                uptime_seconds=max(0.0, time.time() - started),
                detail="command probe skipped",
            )
        ready: bool | None = False
        try:
            result = self.exec(machine_id, ["true"], timeout_seconds=10.0)
            ready = result.exit_code == 0
            if not ready:
                detail = f"'true' exited {result.exit_code}."
        except Exception as exc:
            ready = None
            detail = f"{type(exc).__name__}: {exc}"
        return MachinePing(
            machine_id=machine_id,
            qemu_alive=True,
            channel_connectable=True,
            command_ready=ready,
            uptime_seconds=max(0.0, time.time() - started),
            detail="" if ready else detail,
        )

    def watch_boot(
        self,
        machine_id: str,
        *,
        timeout_seconds: float = 180.0,
        poll_interval_seconds: float = 3.0,
        on_progress: "builtins.Callable[[MachinePing], None] | None" = None,
    ) -> MachinePing:
        """Poll ping() until guest commands execute, or raise BootTimeoutError.

        Returns immediately once a ping reports ``booted``. Aborts early with
        the last observation when QEMU dies mid-boot so callers never wait for
        a process that no longer exists.
        """
        self._validate_machine_id(machine_id)
        if poll_interval_seconds <= 0:
            raise ConfigurationError("poll_interval_seconds must be positive.")
        deadline = time.monotonic() + timeout_seconds
        last: MachinePing | None = None
        while time.monotonic() < deadline:
            last = self.ping(machine_id)
            if on_progress is not None:
                try:
                    on_progress(last)
                except Exception:
                    pass
            if last.booted:
                self._append_event(
                    machine_id,
                    "boot.ready",
                    {"uptime_seconds": round(last.uptime_seconds, 3)},
                )
                return last
            if last.qemu_alive is False:
                raise BootTimeoutError(
                    f"Managed machine {machine_id} lost QEMU during boot; last ping: {json.dumps(last.to_dict())}"
                )
            remaining = deadline - time.monotonic()
            time.sleep(min(poll_interval_seconds, max(0.0, remaining)))
        raise BootTimeoutError(
            f"Managed machine {machine_id} did not become command-ready within "
            f"{timeout_seconds:g} seconds; last ping: {json.dumps(last.to_dict()) if last else 'none'}"
        )

    def wait_ready(self, machine_id: str, *, timeout_seconds: float = 180.0) -> None:
        """Wait until an existing managed machine can execute a harmless guest command."""
        self.watch_boot(machine_id, timeout_seconds=timeout_seconds)

    def stop(self, machine_id: str, *, timeout_seconds: float = 15.0) -> None:
        """Stop exactly the verified QEMU process and retain evidence on failure."""
        self._validate_machine_id(machine_id)
        self._drop_transport(machine_id)
        with self._machine_lock(machine_id):
            record = self.get(machine_id)
            control = QemuControl(record.qmp_socket_path)
            try:
                control.quit()
            except Exception:
                # QMP may already be unavailable; process identity remains authoritative.
                pass
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline and self._pid_alive(record):
                time.sleep(0.1)
            if self._pid_alive(record):
                try:
                    os.killpg(record.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and self._pid_alive(record):
                    time.sleep(0.1)
            if self._pid_alive(record):
                try:
                    os.killpg(record.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and self._pid_alive(record):
                    time.sleep(0.1)
            if self._pid_alive(record):
                raise MachineStateError("Could not confirm that the managed QEMU process stopped; runtime evidence was retained.")
            # Reap-then-verify: a kill signal delivered just before /proc was
            # read can land after the check, leaving a dying process behind.
            # Re-read the process state once after a short settle delay before
            # trusting the stop (audit M4, PID-reuse race). A zombie counts as
            # stopped: an exited process holds no file descriptors, so no
            # further disk writes are possible.
            time.sleep(0.2)
            if self._pid_alive(record):
                raise MachineStateError(
                    "The managed QEMU process vanished after the stop check; "
                    "runtime evidence was retained for recovery."
                )
            self._discard_record(record)

    def reset_to_origin(self, machine_id: str, *, restart: bool = True) -> ManagedMachineRecord | None:
        """Stop a managed overlay VM, discard its writes, and optionally restart under the same ID."""
        record = self.get(machine_id)
        if record.spec.disk_mode is DiskMode.DIRECT:
            raise MachineStateError("reset_to_origin requires a persistent or Ghost managed disk mode.")
        spec = record.spec
        self.stop(machine_id)
        if record.effective_disk != spec.disk_image:
            discard_overlay(record.effective_disk)
        return self.start(spec, machine_id=machine_id) if restart else None

    def _runtime_spec(self, spec: MachineSpec, machine_id: str) -> MachineSpec:
        runtime_dir = self.data.machine_dir(machine_id)
        guest_agent = spec.guest_agent
        if guest_agent is not None:
            guest_agent = replace(guest_agent, socket_path=runtime_dir / "qga.sock")
        guest_utils = spec.guest_utils or GuestUtilsConfig()
        guest_utils = replace(guest_utils, socket_path=runtime_dir / "guest-utils.sock")
        return replace(
            spec,
            work_dir=runtime_dir,
            guest_agent=guest_agent,
            guest_utils=guest_utils,
        )

    @contextmanager
    def _machine_lock(self, machine_id: str):
        """Hold an owner-only inter-process exclusive lock for one machine ID."""
        self._validate_machine_id(machine_id)
        path = self.locks_dir / f"{machine_id}.lock"
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
        except OSError as exc:
            raise MachineStateError("Could not acquire the MachineBox lifecycle lock.") from exc
        try:
            os.fchmod(descriptor, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def _new_machine_id(self) -> str:
        while True:
            identifier = uuid.uuid4().hex[:12]
            if not self._record_path(identifier).exists():
                return identifier

    def _runtime_dir(self, machine_id: str) -> Path:
        self._validate_machine_id(machine_id)
        return self.data.root / "machines" / machine_id

    @staticmethod
    def _tail_log(path: Path, tail_lines: int) -> str:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return ""
        except OSError as exc:
            raise MachineStateError(f"Could not read machine log {path}: {exc}") from exc
        return "\n".join(lines[-tail_lines:]) + ("\n" if lines else "")

    def _definition_path(self, machine_id: str) -> Path:
        self._validate_machine_id(machine_id)
        return self.definitions_dir / f"{machine_id}.json"

    def _record_path(self, machine_id: str) -> Path:
        self._validate_machine_id(machine_id)
        return self.records_dir / f"{machine_id}.json"

    def _read_definition(self, machine_id: str) -> ManagedMachineDefinition:
        path = self._definition_path(machine_id)
        try:
            return ManagedMachineDefinition.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError as exc:
            raise MachineStateError(f"No managed machine definition with ID {machine_id} exists.") from exc
        except (OSError, json.JSONDecodeError, ConfigurationError) as exc:
            raise MachineStateError(f"Could not read managed machine definition {machine_id}.") from exc

    def _read_record(self, machine_id: str) -> ManagedMachineRecord:
        path = self._record_path(machine_id)
        try:
            return ManagedMachineRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError as exc:
            raise MachineStateError(f"No managed machine with ID {machine_id} exists.") from exc
        except (OSError, json.JSONDecodeError, ConfigurationError) as exc:
            raise MachineStateError(f"Could not read managed machine ID {machine_id}.") from exc

    def _write_definition(self, definition: ManagedMachineDefinition) -> None:
        path = self._definition_path(definition.machine_id)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(definition.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.chmod(0o600)
        temporary.replace(path)

    def _write_record(self, record: ManagedMachineRecord) -> None:
        path = self._record_path(record.machine_id)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(record.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(path)

    def _discard_record(self, record: ManagedMachineRecord) -> None:
        """Discard state only after PID identity proves the original guest is gone.

        A zombie process still matches its start ticks but has already exited
        and holds no file descriptors, so its record and overlay are discardable.
        """
        if self._pid_matches(record) and not self._is_zombie(record.pid):
            raise MachineStateError("Refusing to discard a runtime record for a still-matching QEMU process.")
        self._record_path(record.machine_id).unlink(missing_ok=True)
        if record.spec.disk_mode is DiskMode.GHOST and record.effective_disk != record.spec.disk_image:
            discard_overlay(record.effective_disk)

    def _quarantine(self, path: Path, reason: str) -> None:
        """Preserve malformed lifecycle evidence for safe manual recovery."""
        if not path.exists():
            return
        target = self.quarantine_dir / f"{path.name}.{int(time.time() * 1000)}.{reason}"
        try:
            path.replace(target)
            target.chmod(0o600)
        except OSError as exc:
            raise MachineStateError("Could not quarantine an invalid MachineBox record.") from exc

    def _write_bootstrap_declaration(self, machine_id: str, spec: MachineSpec) -> None:
        """Persist the declarative bootstrap marker without executing privileged setup implicitly."""
        declaration = {
            "machine_id": machine_id,
            "marker_name": spec.guest_bootstrap.marker_name,
            "packages": list(spec.guest_bootstrap.packages),
            "services": list(spec.guest_bootstrap.services),
            "desktop": spec.guest_bootstrap.desktop,
            "declared_at": time.time(),
        }
        directory = self._runtime_dir(machine_id) / "artifacts"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"bootstrap-{spec.guest_bootstrap.marker_name}.json"
        path.write_text(json.dumps(declaration, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        path.chmod(0o600)
        self._append_event(machine_id, "bootstrap.declared", declaration)

    def _append_event(self, machine_id: str, kind: str, payload: dict[str, Any]) -> None:
        directory = self._runtime_dir(machine_id) / "artifacts"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        event = {"at": time.time(), "kind": kind, **payload}
        path = directory / "events.jsonl"
        with path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(event, sort_keys=True) + "\n")
        path.chmod(0o600)

    @staticmethod
    def _ensure_sudo_policy(policy: GuestOperationPolicy, command_parts: tuple[str, ...]) -> None:
        """Refuse sudo-shaped commands when guest_policy forbids them (audit M2).

        Catches the literal token, absolute paths like ``/usr/bin/sudo``, and
        common wrappers (``env sudo …``, ``nohup sudo …``).
        """
        if policy.allow_sudo:
            return

        def contains_sudo(parts: tuple[str, ...]) -> bool:
            if len(parts) == 1 and any(character.isspace() for character in parts[0]):
                try:
                    parts = tuple(shlex.split(parts[0], posix=True))
                except ValueError:
                    return True
            for index, part in enumerate(parts):
                base = Path(part).name
                if part in _SUDO_BANNED_TOKENS or part in _SUDO_BANNED_BASENAMES or base in _SUDO_BANNED_TOKENS:
                    return True
                if part in {"env", "nohup", "command"} and index + 1 < len(parts):
                    if contains_sudo(parts[index + 1:]):
                        return True
                if Path(part).name in {"bash", "sh", "dash", "zsh"}:
                    # Shell scripts passed through -c/-lc are still commands
                    # governed by the managed guest policy.
                    for option_index in range(index + 1, len(parts) - 1):
                        option = parts[option_index]
                        if option == "-c" or (option.startswith("-") and "c" in option[1:]):
                            try:
                                nested = tuple(shlex.split(parts[option_index + 1], posix=True))
                            except ValueError:
                                return True  # malformed/ambiguous shell text fails closed
                            if contains_sudo(nested):
                                return True
                            break
            return False

        if contains_sudo(command_parts):
            raise ConfigurationError("guest_policy forbids sudo in managed guest commands, including shell command strings.")

    @staticmethod
    def _ensure_allowed_guest_path(spec: MachineSpec, guest_path: str) -> None:
        candidate = Path(guest_path)
        if not candidate.is_absolute() or not any(
            candidate == root or root in candidate.parents for root in spec.guest_policy.allowed_paths
        ):
            raise ConfigurationError("guest path is outside the configured guest_policy allowed_paths.")

    @staticmethod
    def _ensure_allowed_working_directory(spec: MachineSpec, cwd: str) -> None:
        candidate = Path(cwd)
        if not candidate.is_absolute() or not any(
            candidate == root or root in candidate.parents
            for root in spec.guest_policy.allowed_working_directories
        ):
            raise ConfigurationError("cwd is outside the configured guest_policy allowed_working_directories.")

    def _guest_utils_transport_cached(self, machine_id: str, record: ManagedMachineRecord) -> GuestUtilsTransport:
        """Return the machine's single shared transport for file RPCs.

        The virtio-serial chardev serves exactly one host connection at a
        time; a second connection would steal the channel and strand the
        first. Every operation on one machine must therefore share the same
        transport instance.
        """
        if record.spec.command_transport is not CommandTransport.GUEST_UTILS:
            raise GuestNotReadyError("Structured guest file operations require command_transport='guest-utils'.")
        if record.spec.guest_utils is None or record.spec.guest_utils.socket_path is None:
            raise GuestNotReadyError("The managed machine has no active guest-utils socket.")
        cached = self._transport_cache.get(machine_id)
        if isinstance(cached, GuestUtilsTransport):
            return cached
        if cached is not None:
            raise GuestNotReadyError("This managed machine's command transport is not guest-utils.")
        transport = GuestUtilsTransport(record.spec.guest_utils)
        self._transport_cache[machine_id] = transport
        return transport

    def _cached_transport(self, machine_id: str, spec: MachineSpec) -> GuestTransport | None:
        """Return one long-lived transport per active machine, creating it once."""
        cached = self._transport_cache.get(machine_id)
        if cached is not None:
            return cached
        transport = self._transport(spec)
        if transport is not None:
            self._transport_cache[machine_id] = transport
        return transport

    def _drop_transport(self, machine_id: str) -> None:
        transport = self._transport_cache.pop(machine_id, None)
        if transport is not None:
            try:
                close = getattr(transport, "close", None)
                if close is not None:
                    close()
            except Exception:
                pass

    @staticmethod
    def _transport(spec: MachineSpec) -> GuestTransport | None:
        if spec.command_transport is CommandTransport.GUEST_UTILS:
            if spec.guest_utils is None or spec.guest_utils.socket_path is None:
                return None
            return GuestUtilsTransport(spec.guest_utils)
        if spec.command_transport is CommandTransport.QEMU_GUEST_AGENT and spec.guest_agent:
            return GuestAgentTransport(spec.guest_agent)
        if spec.command_transport is CommandTransport.SSH and spec.ssh:
            return SSHTransport(spec.ssh)
        return None

    @staticmethod
    def _process_start_ticks(pid: int) -> str | None:
        try:
            # Field 22 is the process start time. Split only after the command name,
            # because it may contain spaces or closing parentheses.
            payload = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            closing = payload.rfind(")")
            fields = payload[closing + 2 :].split()
            return fields[19]
        except (OSError, IndexError):
            return None

    @staticmethod
    def _is_zombie(pid: int) -> bool:
        """True when /proc reports the process as zombie or dead."""
        try:
            payload = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            closing = payload.rfind(")")
            return payload[closing + 2 :].split()[0] in {"Z", "X", "x"}
        except (OSError, IndexError):
            return False

    @staticmethod
    def _validate_machine_id(machine_id: str) -> None:
        if not _MACHINE_ID.fullmatch(machine_id):
            raise ConfigurationError("Machine IDs must be 12 lowercase hexadecimal characters.")
