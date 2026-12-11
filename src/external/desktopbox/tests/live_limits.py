#!/usr/bin/env python3
"""Does the memory and CPU setting reach the sandbox, and does anything enforce it?

Three questions, asked in order:

1. the engine records the limits the spec asks for (HostConfig Memory, NanoCpus)
2. the sandbox can read its own cgroup limits
3. where the host cannot give the container a cgroup of its own, the machine says
   so instead of implying the cap exists

This script passes when the report matches reality, and prints HOST GAP when the
reality is that nothing is capped.

usage: live_limits.py <engine.sock> <image> [--memory 256] [--cpus 2]
"""

from __future__ import annotations

import enum
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

if not hasattr(enum, "StrEnum"):  # Python 3.10
    class _StrEnum(str, enum.Enum):
        def __str__(self) -> str:
            return str(self.value)
    enum.StrEnum = _StrEnum  # type: ignore[attr-defined]

from desktopbox.manager import ContainerMachineManager  # noqa: E402
from desktopbox.models import MachineSpec, NetworkMode  # noqa: E402

SOCKET = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[2] if len(sys.argv) > 2 else "localhost/aira-desktop:0.5"
MEMORY_MB = int(sys.argv[sys.argv.index("--memory") + 1]) if "--memory" in sys.argv else 256
CPUS = int(sys.argv[sys.argv.index("--cpus") + 1]) if "--cpus" in sys.argv else 2

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


manager = ContainerMachineManager("/tmp/aira-live-limits", socket_path=SOCKET)
spec = MachineSpec(
    name="aira-limits",
    machine_id="limits",
    image=IMAGE,
    work_dir=Path("/tmp/aira-live-limits/limits"),
    memory_mb=MEMORY_MB,
    cpus=CPUS,
    network=NetworkMode.HOST,
    allow_unverified_image=True,
)
record = manager.start(spec)
machine = record.machine
print(f"started {record.container_id[:12]} in state {record.state.value}")

host_config = machine.engine.inspect(record.container_id)["HostConfig"]
check("engine records the memory limit",
      host_config.get("Memory") == MEMORY_MB * 1024 * 1024, f"got {host_config.get('Memory')}")
check("engine records the CPU limit",
      host_config.get("NanoCpus") == CPUS * 1_000_000_000, f"got {host_config.get('NanoCpus')}")

limits = machine.limits
check("machine reports its limits", isinstance(limits, dict) and limits.get("known") is True,
      str(limits)[:160])

if isinstance(limits, dict) and limits.get("known"):
    memory_enforced = bool(limits.get("memory_enforced"))
    cpu_enforced = bool(limits.get("cpu_enforced"))
    if memory_enforced:
        check("memory.max matches the request",
              limits.get("memory_max") == str(MEMORY_MB * 1024 * 1024), str(limits.get("memory_max")))
        result = machine.run(["python3", "-c",
                              f"b=bytearray({(MEMORY_MB + 256) * 1024 * 1024}); print('allocated')"])
        check("an allocation past the limit is refused", result.exit_code != 0,
              (result.stderr or "").strip().splitlines()[-1] if result.stderr else "")
    else:
        check("unenforced memory is reported, not implied", "memory" in limits.get("note", ""),
              limits.get("note", ""))
        meminfo = machine.run(["sh", "-c", "grep MemTotal /proc/meminfo"]).stdout.strip()
        print(f"HOST GAP  the sandbox sees the host's memory ({meminfo}), not {MEMORY_MB} MiB")
    if not cpu_enforced:
        check("unenforced CPU is reported, not implied", "CPU" in limits.get("note", ""),
              limits.get("note", ""))

manager.stop("limits")
manager.remove("limits")
left = machine.engine.list_containers(label="aira.machine_id=limits")
check("no container left behind", not left, f"{len(left)} left")

print()
if failures:
    print(f"{len(failures)} failing: {', '.join(failures)}")
    sys.exit(1)
print("limit reporting matches what the host does")
