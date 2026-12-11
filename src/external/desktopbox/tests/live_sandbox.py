#!/usr/bin/env python3
"""Live integration check: manager -> engine API -> container -> desktop.

Run it against a real engine socket. Everything it prints is a real round trip.
"""

from __future__ import annotations

import enum
import os
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# This box runs 3.10; aira itself needs 3.11+ for enum.StrEnum.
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
print("engine:", json.dumps({k: v for k, v in engine.version().items() if k in ("Version", "ApiVersion")}))

manager = ContainerMachineManager(ROOT, engine=engine)
spec = MachineSpec(
    name="aira-live-probe",
    machine_id="liveprobe",
    image=IMAGE,
    work_dir=ROOT / "liveprobe",
    memory_mb=2048,
    cpus=2,
    network=NetworkMode.HOST,
    shm_size_mb=1024,
    start_url="about:blank",
    labels={"aira.chat_ref": "live-probe"},
    allow_unverified_image=True,
)

started = time.time()
record = manager.start(spec)
print(f"started in {time.time() - started:.1f}s container={record.container_id[:12]} state={record.state.value}")
print("readiness:", manager.readiness("liveprobe").to_dict())

result = manager.exec("liveprobe", ["sh", "-c", "uname -sr; id -un; df -h /dev/shm | tail -1"])
print("exec:", result.exit_code, result.stdout.strip().replace("\n", " | "))

shot = record.machine.capture_screen()
print(f"screenshot: {shot.width}x{shot.height} {len(shot.png_bytes)} bytes")
SHOTS = Path(os.environ.get("AIRA_SHOT_DIR") or ("/downloads" if Path("/downloads").is_dir() else "/tmp"))
Path(SHOTS / "live-01-boot.png").write_bytes(shot.png_bytes)

client = record.machine.client()
client.key("ctrl+l")
time.sleep(0.2)
client.type_text("example.com")
client.key("Return")
time.sleep(5)
shot = record.machine.capture_screen()
Path(SHOTS / "live-02-web.png").write_bytes(shot.png_bytes)
print(f"after navigation: {len(shot.png_bytes)} bytes")

terminal = record.machine.open_guest_terminal()
record.machine.write_guest_terminal(terminal, b"echo terminal-through-pty\n")
time.sleep(0.8)
output = record.machine.read_guest_terminal(terminal, timeout_seconds=5)
print("terminal:", output.data.decode("utf-8", "replace").strip()[:120].replace("\n", " | "),
      f"closed={output.closed}")
record.machine.close_guest_terminal(terminal)

record.machine.write_guest_file("/tmp/probe.txt", b"file written through the engine archive API\n")
print("get_file:", record.machine.read_guest_file("/tmp/probe.txt").decode().strip())

record.machine.snapshot("snap1")
print("snapshots:", [item["name"] for item in record.machine.list_snapshots()])

stream = record.machine.display_stream(minimum_interval_seconds=0.3)
subscription = stream.subscribe()
frame = subscription.get(5.0)
print(f"stream frame: seq={frame.sequence} changed={frame.changed} {len(frame.png_bytes)} bytes")
subscription.close()
stream.close()

manager.stop("liveprobe")
print("stopped, state:", record.state.value)
manager.remove("liveprobe")
print("removed, containers left:",
      len([c for c in engine.list_containers(label="aira.machine_id=liveprobe")]))
