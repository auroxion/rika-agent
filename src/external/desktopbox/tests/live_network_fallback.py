#!/usr/bin/env python3
"""A host whose engine cannot build a network still gets a sandbox.

The sandbox asks for a private network so it has internet without touching the
host's. On a host whose engine has no working network driver that request fails
outright (podman without netavark or pasta: "netavark: : EOF"), and before this
fallback existed the sandbox simply did not start.

Three things are checked:

1. the requested mode still fails here, so the fallback is genuinely exercised
   rather than the host quietly working
2. the default fallback starts the sandbox with no network and says so
3. the opt-in fallback starts it on the host's network, with internet, and says
   what that costs

usage: live_network_fallback.py <engine.sock> <image>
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

from desktopbox.engine import EngineError  # noqa: E402
from desktopbox.manager import ContainerMachineManager  # noqa: E402
from desktopbox.models import MachineSpec, NetworkMode  # noqa: E402

SOCKET = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[2] if len(sys.argv) > 2 else "localhost/aira-desktop:0.5"

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def internet(machine) -> str:
    result = machine.run(["sh", "-c",
                          "curl -sS -m 8 -o /dev/null -w '%{http_code}' https://example.com 2>/dev/null; echo"],
                         timeout_seconds=30.0)
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    return lines[-1] if lines else "000"


def spec_for(name: str) -> MachineSpec:
    return MachineSpec(name=name, machine_id=name, image=IMAGE, memory_mb=1024, cpus=1,
                       network=NetworkMode.BRIDGE,
                       allow_unverified_image=True)


# A previous run may have left containers behind; the engine refuses duplicate
# names, which would show up as the wrong failure.
cleanup = ContainerMachineManager("/tmp/aira-net-fallback/cleanup", socket_path=SOCKET)
for name in ("netfail-plain", "netfail-none", "netfail-host"):
    for stale in cleanup.engine.list_containers(label=f"aira.machine_id={name}"):
        cleanup.engine.remove(stale["Id"], force=True)

plain = ContainerMachineManager("/tmp/aira-net-fallback/plain", socket_path=SOCKET, network_fallback="")
try:
    plain.start(spec_for("netfail-plain"))
except EngineError as error:
    check("the private network request fails on this host", True, str(error)[:90])
else:
    check("the private network request fails on this host", False,
          "this host CAN build a bridge network, so the fallback is not exercised")
    plain.remove("netfail-plain")

isolated = ContainerMachineManager("/tmp/aira-net-fallback/none", socket_path=SOCKET,
                                   network_fallback="none")
record = isolated.start(spec_for("netfail-none"))
report = record.machine.network_report or {}
print(f"fallback none -> {report.get('in_use')}")
check("the sandbox starts with the default fallback", record.state.value == "running")
check("it reports the mode it is really on", report.get("in_use") == "none", str(report.get("in_use")))
check("it reports that it has no internet", report.get("internet") is False)
check("it reports that it is still isolated", report.get("isolated") is True)
check("the note names the cause", "network" in report.get("note", ""), report.get("note", "")[:90])
check("the engine's refusal is kept for diagnosis", bool(report.get("engine_error")),
      str(report.get("engine_error"))[:80])
code = internet(record.machine)
check("nothing in it reaches the internet", code == "000", f"curl exit code {code}")
isolated.stop("netfail-none")
isolated.remove("netfail-none")

shared = ContainerMachineManager("/tmp/aira-net-fallback/host", socket_path=SOCKET,
                                 network_fallback="host")
record = shared.start(spec_for("netfail-host"))
report = record.machine.network_report or {}
print(f"fallback host -> {report.get('in_use')}")
check("the sandbox starts on the host network when asked",
      record.state.value == "running" and report.get("in_use") == "host", str(report.get("in_use")))
check("it reports that it has internet", report.get("internet") is True)
check("it reports that it is not isolated", report.get("isolated") is False)
check("the note says what that costs", "loopback" in report.get("note", ""), report.get("note", "")[:90])
code = internet(record.machine)
check("it can reach the internet", code == "200", f"curl exit code {code}")
shared.stop("netfail-host")
shared.remove("netfail-host")

left = shared.engine.list_containers(label="aira.machine_id=netfail-host")
check("no container left behind", not left, f"{len(left)} left")

print()
if failures:
    print(f"{len(failures)} failing: {', '.join(failures)}")
    sys.exit(1)
print("a host without a network driver still gets a sandbox, and is told what it got")
