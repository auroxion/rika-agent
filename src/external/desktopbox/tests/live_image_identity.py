#!/usr/bin/env python3
"""A container that answers ping is not proof of a sandbox.

The development stand-in image answers the control channel, serves screenshots
of the empty root and has no window manager at all, and for a while it passed
for the real thing. The image now says what it is in a label; this checks that
the manager refuses anything else, and that accepting one is a deliberate act
that shows up in the machine's status.

usage: live_image_identity.py <engine.sock> <image>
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

from desktopbox.manager import ContainerMachineManager, StaleImageError  # noqa: E402
from desktopbox.models import MachineSpec, NetworkMode  # noqa: E402

SOCKET = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pods/podman-api.sock"
IMAGE = sys.argv[2] if len(sys.argv) > 2 else "localhost/aira-desktop:0.5"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def spec(allow: bool) -> MachineSpec:
    return MachineSpec(name="imgid", machine_id="imgid", image=IMAGE, memory_mb=1024, cpus=1,
                       network=NetworkMode.BRIDGE, allow_unverified_image=allow)


manager = ContainerMachineManager("/tmp/aira-image-identity", socket_path=SOCKET)
for stale in manager.engine.list_containers(label="aira.machine_id=imgid"):
    manager.engine.remove(stale["Id"], force=True)

labels = dict((manager.engine.image_config(IMAGE).get("Labels") or {}))
labelled = labels.get("aira.sandbox.api") == "1"
print(f"image {IMAGE} aira.sandbox.api={labels.get('aira.sandbox.api')!r}")

if labelled:
    record = manager.start(spec(False))
    check("a labelled image starts without a flag", record.state.value == "running")
    check("the machine reports its image as verified",
          record.machine.status().get("image_verified") is True)
    manager.remove("imgid", force=True)
else:
    try:
        manager.start(spec(False))
    except StaleImageError as error:
        check("an unlabelled image is refused", True, str(error)[:150])
    except Exception as error:  # noqa: BLE001 - any other failure is a failure
        check("an unlabelled image is refused", False, f"{type(error).__name__}: {error}")
    else:
        check("an unlabelled image is refused", False, "it started")
        manager.remove("imgid", force=True)

    record = manager.start(spec(True))
    check("the same image starts when the spec accepts it", record.state.value == "running")
    status = record.machine.status()
    check("the machine reports the image as unverified", status.get("image_verified") is False,
          str(status.get("image_labels"))[:80])
    manager.remove("imgid", force=True)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
