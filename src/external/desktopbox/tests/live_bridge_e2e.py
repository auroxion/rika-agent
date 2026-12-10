#!/usr/bin/env python3
"""The bridge itself, against a live sandbox.

Everything else in this directory drives the container layer. This one goes
through the bridge: it builds a real DesktopRuntime, asks it for a chat machine,
runs a command through the typed backend the tools call, captures the display,
reads machine_status and shuts the machine down. No HTTP: the point is the
wiring between the bridge and the sandbox, not the socket.

It needs the bridge's own dependencies (fastapi among them) and a live engine.
The development box installs fastapi with pip and runs Python 3.10, so the
3.11-only names the bridge uses are shimmed below; a real deployment has
neither problem.

usage: live_bridge_e2e.py [--socket PATH] [--image REF] [--no-internet]

  --internet     set computer.vm_internet=true first (the stock setting)
  --no-internet  set computer.vm_internet=false first

With internet on, a host whose engine cannot build a private network lands on
the sandbox network fallback: the sandbox still starts, and machine_status says
which network it got and what that costs.
"""

from __future__ import annotations

import datetime
import enum
import glob
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
if not hasattr(enum, "StrEnum"):  # Python 3.10
    class _StrEnum(str, enum.Enum):
        def __str__(self) -> str:
            return str(self.value)
    enum.StrEnum = _StrEnum  # type: ignore[attr-defined]
if not hasattr(datetime, "UTC"):
    datetime.UTC = datetime.timezone.utc
try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]
    sys.modules["tomllib"] = tomllib

SOCKET = sys.argv[sys.argv.index("--socket") + 1] if "--socket" in sys.argv else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[sys.argv.index("--image") + 1] if "--image" in sys.argv else "localhost/aira-desktop:0.5"
os.environ["AIRA_SANDBOX_SOCKET"] = SOCKET
os.environ["AIRA_DATA_DIR"] = os.environ.get("AIRA_E2E_DATA_DIR", "/tmp/aira-e2e/data")
os.environ["AIRA_SANDBOX_IMAGE"] = IMAGE

roots = [str(REPO / "src" / "bridge"), str(REPO / "src" / "external")]
roots += sorted(glob.glob(str(REPO / "src" / "micro" / "*" / "src")))
sys.path[:0] = [root for root in roots if root not in sys.path]

import aira_backend as ab  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


runtime = ab.DesktopRuntime()
chat = "e2e-chat"
if "--no-internet" in sys.argv:
    runtime.store.set_setting("computer.vm_internet", False)
elif "--internet" in sys.argv:
    runtime.store.set_setting("computer.vm_internet", True)

try:
    managed = runtime.ensure_chat_machine(chat)
except Exception as error:
    check("the bridge starts a sandbox", False, f"{type(error).__name__}: {error}")
    print()
    print(f"{len(failures)} failing: {', '.join(failures)}")
    sys.exit(1)

print(f"machine {managed.machine_id} state {managed.vm.state.value}")
check("the bridge starts a sandbox", managed.vm.state.value == "running")

result = managed.backend.execute(("sh", "-c", "echo bridge-e2e; hostname"))
check("a command runs through the backend the tools use",
      result["exit_code"] == 0 and "bridge-e2e" in result["stdout"], result["transport"])
check("the transport is the container one", result["transport"] == "container-exec", result["transport"])

png = managed.backend.capture_display()
check("the display captures a PNG", png[:4] == b"\x89PNG", f"{len(png)} bytes")

status = runtime.machine_status(chat)
check("machine_status reports the running machine", status["machine_running"] is True)
check("machine_status names the image", status["sandbox_image"] == IMAGE, str(status["sandbox_image"]))
check("machine_status carries the limits report", isinstance(status.get("limits"), dict),
      str(status.get("limits"))[:120])
check("machine_status says which network is in use",
      isinstance(status.get("network"), dict) and status["network"].get("in_use"),
      str(status.get("network"))[:160])
check("machine_status lists the ignored setting",
      any(entry["key"] == "computer.vm_kvm_mode" for entry in status.get("ignored_settings", [])))

runtime.shutdown_chat_machine(chat)
left = runtime.machine_manager.engine.list_containers(label=f"aira.machine_id={managed.machine_id}")
check("shutdown leaves no container", not left, f"{len(left)} left")

print()
if failures:
    print(f"{len(failures)} failing: {', '.join(failures)}")
    sys.exit(1)
print("the bridge drives a real sandbox end to end")
