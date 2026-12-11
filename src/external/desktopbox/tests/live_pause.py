#!/usr/bin/env python3
"""Live check: pause and resume a running sandbox.

Freezer-cgroup control needs delegation from the host. Where the engine refuses
it, this script reports the refusal as a failure rather than skipping silently:
the sandbox documents pause/resume, so a host that cannot do it should be
visible, not quietly degraded.
"""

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

SOCKET = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[2] if len(sys.argv) > 2 else "localhost/aira-desktop:0.5"
ROOT = Path("/tmp/aira-machines")

engine = DockerEngine(SOCKET, timeout=120.0)
manager = ContainerMachineManager(ROOT, engine=engine)
spec = MachineSpec(name="aira-pause-probe", machine_id="pauseprobe", image=IMAGE,
                   work_dir=ROOT / "pauseprobe", network=NetworkMode.HOST,
                       allow_unverified_image=True)
record = manager.start(spec)
machine = record.machine
failures: list[str] = []
try:
    before = machine.run(["sh", "-c", "cat /proc/uptime | cut -d' ' -f1"]).stdout.strip()
    started = time.time()
    machine.pause()
    print(f"paused in {time.time() - started:.2f}s, state={machine.state().value}")
    frozen = machine.run(["sh", "-c", "cat /proc/uptime | cut -d' ' -f1"], timeout_seconds=5.0)
    if frozen.exit_code == 0:
        failures.append("a command still ran while the sandbox was paused")
    machine.resume()
    print(f"resumed, state={machine.state().value}")
    after = machine.run(["sh", "-c", "cat /proc/uptime | cut -d' ' -f1"]).stdout.strip()
    print("uptime before/after:", before, after)
    if float(after) <= float(before):
        failures.append("uptime did not advance across the pause, so the guest was not running")
except Exception as error:  # noqa: BLE001 - the failure is the result
    failures.append(f"{type(error).__name__}: {error}")
finally:
    try:
        machine.resume()
    except Exception:
        pass
    machine.close()

if failures:
    print("PAUSE/RESUME FAILED:")
    for line in failures:
        print(" -", line)
    raise SystemExit(1)
print("pause/resume ok")
