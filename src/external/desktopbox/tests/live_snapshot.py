#!/usr/bin/env python3
"""Live snapshot/restore check: snapshot, list, restore, and read the file back."""

from __future__ import annotations

import enum
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

if not hasattr(enum, "StrEnum"):
    class _StrEnum(str, enum.Enum):
        def __str__(self) -> str:
            return str(self.value)

    enum.StrEnum = _StrEnum  # type: ignore[attr-defined]

from desktopbox import (  # noqa: E402
    ContainerMachineManager,
    DockerEngine,
    MachineSpec,
    NetworkMode,
)

SOCKET = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[2] if len(sys.argv) > 2 else "localhost/aira-desktop:0.5"
ROOT = Path("/tmp/aira-machines")

engine = DockerEngine(SOCKET, timeout=180.0)
manager = ContainerMachineManager(ROOT, engine=engine)
spec = MachineSpec(
    name="aira-snapshot-probe",
    machine_id="snapprobe",
    image=IMAGE,
    work_dir=ROOT / "snapprobe",
    network=NetworkMode.HOST,
    start_url="about:blank",
    allow_unverified_image=True,
)

record = manager.start(spec)
machine = record.machine
try:
    machine.write_guest_file("/home/agent/before.txt", b"written before the snapshot\n")
    started = time.time()
    machine.snapshot("snap1")
    print(f"snapshot ok in {time.time() - started:.1f}s")
    print("list:", [item["name"] for item in machine.list_snapshots()])

    machine.write_guest_file("/home/agent/after.txt", b"written after the snapshot\n")
    started = time.time()
    machine.restore("snap1")
    print(f"restore ok in {time.time() - started:.1f}s")
    print("before.txt:", machine.read_guest_file("/home/agent/before.txt").decode().strip())
    try:
        print("after.txt still there:", machine.read_guest_file("/home/agent/after.txt").decode().strip())
    except Exception as error:  # noqa: BLE001 - the absence is the point
        print("after.txt gone as expected:", type(error).__name__)
    shot = machine.capture_screen()
    print("screen after restore:", shot.width, "x", shot.height, len(shot.png_bytes), "bytes")
    print("restore note:", record.machine.restore_note)
finally:
    machine.close()
    print("stopped")
