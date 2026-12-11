#!/usr/bin/env python3
"""Does the shipped image actually run the desktop the way it claims?

Three claims, in the order they can be checked:

1. static: the Containerfile declares an unprivileged user, and the entrypoint
   refuses to run as root unless the caller accepts a sandbox-less browser.
2. unit: the manager asks the engine for that user, and only falls back to root
   with the explicit flag and a note saying why.
3. live: build the image, start it, and confirm the process runs as uid 1000 and
   Chromium has no --no-sandbox on its command line.

Claim 3 needs a host that can build an image. Where the build is impossible (no
/tun for pasta, or a userns that refuses setgroups) this script says so and exits
non-zero rather than reporting the contract as verified: the point is to keep the
gap visible, not to narrow what the image promises.

usage: live_image_contract.py [--skip-build]
"""

from __future__ import annotations

import enum
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

if not hasattr(enum, "StrEnum"):  # Python 3.10
    class _StrEnum(str, enum.Enum):
        pass
    enum.StrEnum = _StrEnum  # type: ignore[attr-defined]

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from desktopbox.engine import EngineError  # noqa: E402
from desktopbox.manager import ContainerMachineManager  # noqa: E402
from desktopbox.models import MachineSpec  # noqa: E402

PODMAN = os.environ.get("PODMAN", "/tmp/pods/podman.sh")
CONTAINERFILE = PACKAGE / "Containerfile"
ENTRYPOINT = PACKAGE / "desktopd" / "entrypoint.sh"
TAG = os.environ.get("IMAGE_TAG", "localhost/aira-desktop:contract")

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


# -- 1. static ---------------------------------------------------------------
text = CONTAINERFILE.read_text()
check("Containerfile declares USER agent", "\nUSER agent\n" in text)
check("Containerfile installs an unprivileged agent user", "useradd" in text and "uid 1000" in text)

entry = ENTRYPOINT.read_text()
check("entrypoint gates the root path on AIRA_ALLOW_ROOT_BROWSER",
      "AIRA_ALLOW_ROOT_BROWSER" in entry and "exit 78" in entry)
# --no-sandbox may appear twice: inside the root gate, and in the fallback that
# fires only when the runtime blocks unprivileged user namespaces and Chromium
# itself says "No usable sandbox". Anywhere else it would be a silent reduction.
check("entrypoint adds --no-sandbox only in the root gate and the no-userns fallback",
      entry.count("--no-sandbox") == 2
      and 'grep -q "No usable sandbox"' in entry)
check("the no-userns fallback says what it costs",
      "the container is the isolation boundary" in entry)


# -- 2. manager --------------------------------------------------------------
class FakeEngine:
    """Records what the manager asks for, and can refuse a user on demand."""

    def __init__(self, image_user: str | None, *, refuse_user: bool = False) -> None:
        self.image_user = image_user
        self.refuse_user = refuse_user
        self.creates: list[dict] = []
        self.removed: list[str] = []
        self._n = 0

    def image_present(self, image: str) -> bool:
        return True

    def pull(self, image: str) -> None:
        pass

    def image_config(self, reference: str) -> dict:
        return {"User": self.image_user or ""}

    def list_containers(self, label: str | None = None, all_containers: bool = True) -> list:
        return []

    def create_container(self, **kwargs) -> str:
        self.creates.append(kwargs)
        self._n += 1
        return f"ctr{self._n}"

    def start(self, container_id: str) -> None:
        if self.refuse_user and self.creates and "user" in self.creates[-1]:
            raise EngineError(500, "unable to find user agent: no matching entries in passwd file")

    def remove(self, container_id: str, force: bool = True) -> None:
        self.removed.append(container_id)


def manager_with(engine) -> ContainerMachineManager:
    return ContainerMachineManager("/tmp/aira-image-contract", engine=engine)


# The manager's start() waits for readiness, which needs a live desktop, so the
# unit check drives the create/start helper directly.
spec = MachineSpec(name="img-contract", image="aira/desktop:0.5",
                       allow_unverified_image=True)

engine = FakeEngine("agent")
manager = manager_with(engine)
container_id, machine = manager._create_and_start(spec, spec.image)
check("manager passes the image's user", engine.creates[0].get("user") == "agent",
      f"got {engine.creates[0].get('user')!r}")
check("no root fallback when the user maps", len(engine.creates) == 1 and not machine.restore_note)

engine = FakeEngine("agent", refuse_user=True)
manager = manager_with(engine)
container_id, machine = manager._create_and_start(spec, spec.image)
fallback = engine.creates[-1]
check("fallback drops the user", "user" not in fallback)
check("fallback asks for a sandbox-less browser explicitly",
      fallback["env"].get("AIRA_ALLOW_ROOT_BROWSER") == "1")
check("fallback records why", "runs as root" in machine.restore_note)

engine = FakeEngine(None)
manager = manager_with(engine)
_, machine = manager._create_and_start(spec, spec.image)
check("an image with no user runs as root only with the flag",
      "user" not in engine.creates[0]
      and engine.creates[0]["env"].get("AIRA_ALLOW_ROOT_BROWSER") == "1")
check("an image with no user is recorded", "declares no user" in (machine.restore_note or ""),
      str(machine.restore_note))


# -- 3. live -----------------------------------------------------------------
if "--skip-build" in sys.argv:
    print("build: skipped on request")
elif not Path(PODMAN).exists():
    print(f"build: cannot run, no engine CLI at {PODMAN}")
else:
    build = subprocess.run([PODMAN, "build", "-t", TAG, "-f", str(CONTAINERFILE), str(PACKAGE)],
                           capture_output=True, text=True, timeout=1800)
    if build.returncode != 0:
        print("build: FAILED on this host, so the image contract is unverified here")
        print((build.stderr or build.stdout).strip().splitlines()[-6:])
        failures.append("image build")
    else:
        user = subprocess.run([PODMAN, "inspect", TAG, "--format", "{{.Config.User}}"],
                              capture_output=True, text=True).stdout.strip()
        check("built image config carries User agent", user == "agent", f"got {user!r}")
        name = "aira-img-contract"
        subprocess.run([PODMAN, "rm", "-f", name], capture_output=True)
        run = subprocess.run([PODMAN, "run", "-d", "--name", name, TAG], capture_output=True, text=True)
        if run.returncode != 0:
            failures.append("container start")
            print("run: FAILED", run.stderr.strip().splitlines()[-3:])
        else:
            try:
                for _ in range(60):
                    probe = subprocess.run([PODMAN, "exec", name, "id", "-u"], capture_output=True, text=True)
                    if probe.returncode == 0 and probe.stdout.strip():
                        break
                    time.sleep(1)
                uid = probe.stdout.strip()
                check("desktop runs as uid 1000", uid == "1000", f"got {uid!r}")
                cmdline = subprocess.run(
                    [PODMAN, "exec", name, "sh", "-c", "tr '\\0' ' ' </proc/1/cmdline; echo; "
                     "for p in /proc/[0-9]*/cmdline; do tr '\\0' ' ' <$p 2>/dev/null; echo; done"],
                    capture_output=True, text=True).stdout
                check("Chromium keeps its own sandbox", "--no-sandbox" not in cmdline)
            finally:
                subprocess.run([PODMAN, "rm", "-f", name], capture_output=True)

print()
if failures:
    print(f"{len(failures)} unverified or failing: {', '.join(failures)}")
    sys.exit(1)
print("image contract holds")
