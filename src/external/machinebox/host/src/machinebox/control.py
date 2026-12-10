"""Control-plane operations over a VM-private QMP Unix socket."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .errors import ConfigurationError, MachineStateError
from .qmp import JsonUnixClient

_SNAPSHOT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class QemuControl:
    """Lifecycle controls that are separate from in-guest command execution."""

    # ``savevm``/``loadvm`` serialize guest RAM, so their duration scales with
    # configured memory rather than with a normal control round-trip.
    DEFAULT_SNAPSHOT_TIMEOUT_SECONDS = 300.0

    def __init__(
        self,
        qmp_socket_path: Path,
        *,
        snapshot_timeout_seconds: float = DEFAULT_SNAPSHOT_TIMEOUT_SECONDS,
    ) -> None:
        self.qmp_socket_path = qmp_socket_path
        self.snapshot_timeout_seconds = snapshot_timeout_seconds
        self._client = JsonUnixClient(qmp_socket_path)

    def status(self) -> dict[str, Any]:
        """Return QEMU's current run-state payload."""
        return self._client.execute("query-status")

    def pause(self) -> None:
        """Pause guest CPU execution without stopping the QEMU process."""
        self._client.execute("stop")

    def resume(self) -> None:
        """Resume guest CPU execution after a QMP pause."""
        self._client.execute("cont")

    def request_shutdown(self) -> None:
        """Ask the guest to perform an ACPI power-button shutdown."""
        self._client.execute("system_powerdown")

    def quit(self) -> None:
        """Request direct QEMU termination through its private QMP socket."""
        self._client.execute("quit")

    def force_reset(self) -> None:
        """Reset the guest without terminating the QEMU process."""
        self._client.execute("system_reset")

    def snapshot(self, name: str) -> None:
        """Create a named internal snapshot through QEMU's monitor command.

        Internal snapshots require a compatible qcow2 disk. The library does
        not claim atomic multi-disk snapshot support in this focused backend.
        """
        self._snapshot_command("savevm", name)

    def restore(self, name: str) -> None:
        """Restore a named internal snapshot through QEMU's monitor command."""
        self._snapshot_command("loadvm", name)

    def delete_snapshot(self, name: str) -> None:
        """Delete a named internal snapshot through QEMU's monitor command."""
        self._snapshot_command("delvm", name)

    def list_snapshots(self) -> tuple[dict[str, Any], ...]:
        """Return internal snapshots from ``info snapshots`` as typed dictionaries.

        Each entry carries ``id``, ``name``, ``vm_state_size_bytes``
        (or ``vm_state_size`` when QEMU reports it in sectors), ``date``, and
        ``vm_clock``. Only internal (savevm) snapshots are listed; the command
        requires a running or paused machine because it goes through QMP.
        """
        response = self._client.execute("human-monitor-command", {"command-line": "info snapshots"})
        # ``execute`` wraps a scalar HMP reply as ``{"value": "..."}``; the
        # monitor output is a string, not a dict, so unwrap before parsing.
        output = response.get("value") if isinstance(response, dict) else response
        if not isinstance(output, str):
            return ()
        snapshots: list[dict[str, Any]] = []
        # QEMU 11 prints internal snapshots with `--` in the ID column and a
        # trailing ICOUNT column:
        #   `--     probe1    1.86 MiB 2026-10-25 14:48:58  0000:00:00.000   --`
        # Older builds number the ID and omit ICOUNT; accept both shapes.
        pattern = re.compile(
            r"^(?P<id>--|\d+)\s+(?P<name>\S+)\s+.*?\s+"
            r"(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2}:\d{2})\s+"
            r"(?P<clock>\S+)(?:\s+\S+)?$"
        )
        for line in output.splitlines():
            match = pattern.match(line.strip())
            if match is None:
                continue
            snapshots.append(
                {
                    "id": match.group("id"),
                    "name": match.group("name"),
                    "date": f"{match.group('date')} {match.group('time')}",
                    "vm_clock": match.group("clock"),
                }
            )
        return tuple(snapshots)

    def _snapshot_command(self, operation: str, name: str) -> None:
        if not _SNAPSHOT_NAME.fullmatch(name):
            raise ConfigurationError(
                "Snapshot names must be 1–64 safe ASCII identifier characters."
            )
        response = self._client.execute(
            "human-monitor-command",
            {"command-line": f"{operation} {name}"},
            timeout_seconds=self.snapshot_timeout_seconds,
        )
        # The human monitor reports failures as text in a successful QMP reply
        # ("Error: No snapshot with tag ..."), so surface that as an error
        # instead of reporting a snapshot operation that never happened.
        message = response.get("value") if isinstance(response, dict) else response
        if isinstance(message, str) and message.strip().lower().startswith("error"):
            raise MachineStateError(f"QEMU rejected {operation} {name}: {message.strip()}")
