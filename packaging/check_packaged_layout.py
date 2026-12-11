#!/usr/bin/env python3
"""Boot the bridge the way the package ships it, and run a turn.

Every other check runs the bridge from the source tree, where its modules are
next to it and its dependencies are whatever the developer installed. A package
is a different world: one directory of copied files, one site-packages tree, and
no source checkout to fall back on. The old AppImage builder shipped only
aira_backend.py and web_search.py until it was replaced, which would have produced an
AppImage that dies on ``from backend_config import ...`` while every test passed.

So this assembles the packaged Python layout the way the bundles do,
verifies it with verify_release_surface.py, then runs the live bridge harness
*from inside the layout*: the harness resolves the bridge from its own directory,
so a turn that completes here is a turn that completed on packaged files only.

    /tmp/airaenv/bin/python packaging/check_packaged_layout.py

Exit 0 means the packaged layout booted, answered a turn, and shipped every
module the bridge imports. It fails loudly when a step cannot run (a missing
wheelhouse, a missing interpreter); it never skips.

The GTK runtime, the AppImage container and the desktop app itself are outside
what this can prove: they need meson, ninja and a GTK 4.22.4 build this host
does not have. packaging/the bundle stops there with its own message.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYOUT = Path(os.environ.get("AIRA_PACKAGE_LAYOUT", "/tmp/aira-packaged"))
PYTHON = os.environ.get("PYTHON", "/tmp/airaenv/bin/python")
SHARE = LAYOUT / "usr" / "share" / "aira-desktop"
BACKEND = SHARE / "bridge"
SITE = LAYOUT / "usr" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
WHEELHOUSE = ROOT / "resources" / "wheels" / "site-packages"
HARNESS = ROOT / "src" / "bridge" / "tests" / "live_bridge.py"

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def assemble() -> None:
    """Copy what the bundle copies, and nothing else."""
    if not WHEELHOUSE.is_dir():
        raise SystemExit(
            f"no prepared wheelhouse at {WHEELHOUSE}: run "
            "`PYTHON=<3.12+> bash packaging/prepare-wheelhouse.sh` first"
        )
    shutil.rmtree(LAYOUT, ignore_errors=True)
    BACKEND.mkdir(parents=True)
    SITE.parent.mkdir(parents=True)
    # The one packaged layout both packages install:
    #   share/aira-desktop/bridge, /micro/<name>/src, /external/desktopbox
    shutil.copytree(ROOT / "src" / "bridge", BACKEND, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "tests"))
    shutil.copytree(ROOT / "src" / "external" / "desktopbox", SHARE / "external" / "desktopbox",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in _reviewed_packages():
        source = ROOT / "src" / "micro" / name
        if not source.is_dir():  # tree directories use hyphens
            source = ROOT / "src" / "micro" / name.replace("_", "-")
        shutil.copytree(source, SHARE / "micro" / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(WHEELHOUSE, SITE, dirs_exist_ok=True)
    # The harness is the check, not the product: the real build excludes tests/.
    (BACKEND / "tests").mkdir()
    shutil.copy2(HARNESS, BACKEND / "tests" / "live_bridge.py")


def _reviewed_packages() -> list[str]:
    """The reviewed package list, read from the builder so the two cannot drift."""
    text = (ROOT / "packaging" / "the bundle").read_text()
    block = text.split("AIRA_RUNTIME_WHEEL_NAMES=(", 1)[1].split(")", 1)[0]
    return [line.strip().strip('"') for line in block.splitlines() if line.strip().strip('"')]


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=kwargs.pop("timeout", 600), **kwargs)


def main() -> int:
    print(f"layout: {LAYOUT}")
    assemble()
    check("the packaged bridge carries its sibling modules",
          {"aira_backend.py", "backend_config.py", "host_clipboard.py", "skill_capabilities.py",
           "web_search.py"}
          <= {path.name for path in BACKEND.glob("*.py")},
          ", ".join(sorted(path.name for path in BACKEND.glob("*.py"))))
    check("the packaged sandbox sits at share/aira-desktop/external",
          (SHARE / "external" / "desktopbox" / "__init__.py").is_file())
    check("the reviewed contract packages sit at share/aira-desktop/micro",
          (SHARE / "micro" / "desktop_store" / "src" / "desktop_store" / "__init__.py").is_file(),
          f"{len(_reviewed_packages())} packages")

    surface = run([PYTHON, str(ROOT / "packaging" / "verify_release_surface.py"), "--appdir", str(LAYOUT)])
    check("the release surface check passes on the assembled layout", surface.returncode == 0,
          (surface.stdout or surface.stderr).strip()[-300:])

    # A user's machine may have no engine socket at all: podman's is absent
    # until `podman system service` runs, and a fresh install has no engine.
    # The application must still start, so the import must not need one.
    offline = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": f"{BACKEND}:{SITE}",
        "AIRA_SANDBOX_SOCKET": str(LAYOUT / "no-engine-here.sock"),
        "AIRA_DATA_DIR": str(LAYOUT / "offline-data"),
    }
    probe = run([PYTHON, "-c",
                 "import aira_backend, desktopbox, bot_hosts, web_search, backend_config, skill_capabilities;"
                 "print(aira_backend.__file__); print(desktopbox.__file__); print(bot_hosts.__file__)"],
                cwd=str(BACKEND), env=offline)
    check("the bridge imports from the packaged layout with no container engine",
          probe.returncode == 0
          and str(LAYOUT) in probe.stdout
          and str(ROOT / "src") not in probe.stdout,
          (probe.stdout or probe.stderr).strip()[-400:])

    environment = dict(offline)
    environment.pop("AIRA_SANDBOX_SOCKET")
    harness = run([PYTHON, str(BACKEND / "tests" / "live_bridge.py")], cwd=str(BACKEND), env=environment)
    print((harness.stdout or "").strip())
    # The harness's first check deliberately imports with an empty PYTHONPATH,
    # which is the right question for a source checkout and the wrong one here:
    # a package has no tree to fall back on, and its site-packages is the only
    # place fastapi exists. Every other check must pass.
    tree_only = "the bridge imports from the tree with no PYTHONPATH"
    tolerated = harness.returncode == 0 or (
        "RESULT: 1 failed" in harness.stdout and f"'{tree_only}'" in harness.stdout
    )
    check("the packaged bridge boots and answers a turn", tolerated,
          (harness.stderr or "").strip()[-400:])
    if harness.returncode != 0 and tolerated:
        print("note: the harness's source-tree import check does not apply to a package "
              "(no PYTHONPATH by design); it is the only one allowed to fail here")

    print()
    if failures:
        print(f"{len(failures)} failing: {', '.join(failures)}")
        print(f"layout kept for inspection: {LAYOUT}")
        return 1
    print("the packaged layout boots, ships its modules, and runs a turn")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
