#!/usr/bin/env python3
"""Live check of the surface the bridge actually calls: compat manager + preview."""

from __future__ import annotations

import enum
import sys
from pathlib import Path

sys.path.insert(0, "/tmp/aira/src/external")

if not hasattr(enum, "StrEnum"):
    class _StrEnum(str, enum.Enum):
        def __str__(self) -> str:
            return str(self.value)

    enum.StrEnum = _StrEnum  # type: ignore[attr-defined]

import desktopbox.compat as compat  # noqa: E402

SOCKET = sys.argv[1]
IMAGE = sys.argv[2]
ROOT = Path("/tmp/aira-machines")

manager = compat.ManagedMachineManager(ROOT, socket_path=SOCKET)
spec = compat.MachineSpec(
    name="aira-compat-probe",
    machine_id="compatprobe",
    image=IMAGE,
    work_dir=ROOT / "compatprobe",
    network=compat.NetworkMode.HOST,
)
record = manager.start(spec)
try:
    vm = record.machine
    print("manager is the bridge's name:", type(manager).__name__)
    print("list_managed:", len(manager.list_managed()), "list_definitions:", len(manager.list_definitions()))
    preview = vm.display_preview(minimum_interval_seconds=0.3)
    frame = preview.capture()
    print("preview frame:", frame.width, "x", frame.height, len(frame.png_bytes), "bytes")
    print("vm.state:", vm.state.value)
finally:
    manager.stop("compatprobe")
    manager.remove("compatprobe")
    print("removed")
