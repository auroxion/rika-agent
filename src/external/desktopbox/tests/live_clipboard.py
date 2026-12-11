#!/usr/bin/env python3
"""Copy and paste between the agent and the desktop.

Two outcomes are both correct, and the point is that the machine says which:
an image with a clipboard tool round-trips text, and an image without one fails
loudly, naming the missing binary, instead of returning empty text that looks
like an empty clipboard.

usage: live_clipboard.py <engine.sock> <image>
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
NAME = "clipboard"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


manager = ContainerMachineManager("/tmp/aira-clipboard", socket_path=SOCKET)
for stale in manager.engine.list_containers(label=f"aira.machine_id={NAME}"):
    manager.engine.remove(stale["Id"], force=True)

record = manager.start(MachineSpec(
    name=NAME, machine_id=NAME, image=IMAGE, memory_mb=1024, cpus=1,
    network=NetworkMode.BRIDGE, allow_unverified_image=True,
))
try:
    # The image the development host has predates this method; a rebuilt image
    # ships it. Installing it over the shipped copy and restarting is the
    # rebuild stand-in used by the other live tests on this host.
    try:
        record.machine.client().put_file(
            "/opt/aira/desktopd.py",
            (Path(__file__).resolve().parents[1] / "desktopd" / "desktopd.py").read_bytes(), mode=0o755)
        manager.restart(NAME)
        record = manager.get(NAME)
    except Exception as error:
        # An image built from this repo already ships this file, owned by root:
        # overwriting it is a development-host workaround, not part of the test.
        print(f"not replacing the shipped control agent ({error}); using the image's own")
    client = record.machine.client()
    tools = record.machine.run(["sh", "-c", "command -v xclip || command -v xsel || echo none"],
                               timeout_seconds=20.0)
    available = (tools.stdout or "").strip()
    print(f"clipboard tool in the image: {available or 'none'}")
    if available in {"", "none"}:
        try:
            client.clipboard_set("aira clipboard probe")
        except Exception as error:
            check("a missing clipboard tool is named, not silent",
                  "xclip" in str(error) or "clipboard tool" in str(error), str(error)[:160])
        else:
            check("a missing clipboard tool is named, not silent", False,
                  "clipboard_set returned success with no tool present")
    else:
        client.clipboard_set("aira clipboard probe")
        check("text round-trips through the clipboard",
              client.clipboard_get() == "aira clipboard probe", repr(client.clipboard_get()[:40]))
        client.clipboard_set("second value")
        check("a second write replaces the first", client.clipboard_get() == "second value")
finally:
    manager.remove(NAME, force=True)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
