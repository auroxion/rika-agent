#!/usr/bin/env python3
"""Capture what a desktop looks like after a snapshot restore."""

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

from desktopbox import ContainerMachineManager, DockerEngine, MachineSpec, NetworkMode  # noqa: E402

SOCKET = sys.argv[1]
IMAGE = sys.argv[2]
OUT = Path(sys.argv[3])
ROOT = Path("/tmp/aira-machines")

engine = DockerEngine(SOCKET, timeout=180.0)
manager = ContainerMachineManager(ROOT, engine=engine)
spec = MachineSpec(name="aira-restore-proof", machine_id="restoreproof", image=IMAGE,
                   work_dir=ROOT / "restoreproof", network=NetworkMode.HOST, start_url="about:blank",
                       allow_unverified_image=True)
record = manager.start(spec)
machine = record.machine
try:
    machine.run(["sh", "-c", "echo 'state before the snapshot' > /home/agent/proof.txt"])
    machine.snapshot("proof")
    machine.run(["sh", "-c", "rm /home/agent/proof.txt && echo 'this must not survive' > /home/agent/after.txt"])
    machine.restore("proof")
    print("proof.txt:", machine.run(["cat", "/home/agent/proof.txt"]).stdout.strip())
    print("after.txt:", machine.run(["sh", "-c", "ls /home/agent/after.txt 2>&1 || true"]).stdout.strip())
    shot = machine.capture_screen()
    OUT.write_bytes(shot.png_bytes)
    print("screen:", shot.width, "x", shot.height, len(shot.png_bytes), "bytes ->", OUT)
finally:
    machine.close()
