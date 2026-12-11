#!/usr/bin/env python3
"""The desktop is meant for an agent, not a person: prove the agent side works.

A screenshot plus a click at a pixel is what a person would do. An agent needs
the document behind the pixels, files it can move, and a desktop that comes back
after a restart in the middle of a task. This runs the sandbox and checks, live:

1. Chromium's DevTools endpoint answers from inside the sandbox
2. a CDP command over the control channel navigates the browser, reads the page
   text, and clicks an element by its document, not by coordinates
3. a file goes in and comes back byte for byte
4. after a restart in the middle of that work the control channel answers, the
   files written before it are still there, and the display and the browser are
   both live again

The restart also installs this repo's control agent over the one the image was
built with, because a host without a working build driver cannot rebuild the
image: same file, same interpreter, same entrypoint, one restart apart.

usage: live_agent_ready.py <engine.sock> <image>
"""

from __future__ import annotations

import enum
import sys
import time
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
NAME = "agentready"
REPO_DESKTOPD = Path(__file__).resolve().parents[1] / "desktopd" / "desktopd.py"
DESKTOPD_IN_IMAGE = "/opt/aira/desktopd.py"

PAGE = """<!doctype html><html><head><title>agent ready</title></head>
<body><h1 id="marker">hello from the sandbox page</h1>
<p>second line</p><input id="box" autocomplete="off"></body></html>
"""

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def wait_ready(machine, seconds: float = 60.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            machine.client().ping()
            return True
        except Exception:
            time.sleep(0.5)
    return False


def devtools_version(machine, seconds: float = 30.0) -> str:
    version = ""
    deadline = time.time() + seconds
    while time.time() < deadline and "webSocketDebuggerUrl" not in version:
        probe = machine.run(["sh", "-c",
                             "curl -sS -m 5 http://127.0.0.1:9222/json/version 2>&1; echo"],
                            timeout_seconds=30.0)
        version = (probe.stdout or "").strip()
        if "webSocketDebuggerUrl" not in version:
            time.sleep(1.0)
    return version


def evaluate(client, expression: str) -> str:
    result = client.cdp("Runtime.evaluate", {"expression": expression, "returnByValue": True})
    return str(result.get("result", {}).get("value") or "")


manager = ContainerMachineManager("/tmp/aira-agent-ready", socket_path=SOCKET)
for stale in manager.engine.list_containers(label=f"aira.machine_id={NAME}"):
    manager.engine.remove(stale["Id"], force=True)

spec = MachineSpec(name=NAME, machine_id=NAME, image=IMAGE, memory_mb=1024, cpus=1,
                   network=NetworkMode.BRIDGE,
                       allow_unverified_image=True)
machine = manager.start(spec).machine
try:
    ready = wait_ready(machine)
    check("the control agent answers", ready, str(machine.spec.socket_path))
    if not ready:
        raise SystemExit(1)

    version = devtools_version(machine)
    check("DevTools answers inside the sandbox", "webSocketDebuggerUrl" in version,
          (version.splitlines() or [""])[0][:120] or "no answer on 127.0.0.1:9222")
    if "webSocketDebuggerUrl" not in version:
        # A browser that is not listening is either not running or died at
        # startup, and the reason is inside the container, not in this script.
        probe = machine.run(["sh", "-c",
                             "ps aux | grep -c '[c]hromium'; echo ---; "
                             "tail -25 /tmp/chromium.log 2>&1; echo ---; "
                             "ls -ld /home/agent/.chromium 2>&1"], timeout_seconds=30.0)
        print("  chromium inside the sandbox:\n" + (probe.stdout or probe.stderr or "")[:3000])

    machine.client().put_file("/home/agent/page.html", PAGE.encode())
    check("a file goes in and comes back",
          machine.client().get_file("/home/agent/page.html").decode() == PAGE)

    # The repo's control agent goes in over the shipped one, then a restart.
    try:
        machine.client().put_file(DESKTOPD_IN_IMAGE, REPO_DESKTOPD.read_bytes(), mode=0o755)
        manager.restart(NAME)
        machine = manager.get(NAME).machine
    except Exception as error:
        # A real image ships this file, owned by root; replacing it is only a
        # development-host stand-in for a rebuild.
        print(f"not replacing the shipped control agent ({error}); using the image's own")
        machine = manager.get(NAME).machine
    check("the control agent answers after a restart", wait_ready(machine))
    check("files written before the restart survive",
          machine.client().get_file("/home/agent/page.html").decode() == PAGE)
    check("DevTools answers after the restart", "webSocketDebuggerUrl" in devtools_version(machine))
    shot, meta = machine.client().screenshot()
    check("the display is live after the restart", shot[:4] == b"\x89PNG" and meta.get("width", 0) > 0,
          f"{meta.get('width')}x{meta.get('height')}")
    # A screenshot of the empty root looks exactly like a working desktop from
    # the socket side. What matters is that something is mapped to look at.
    mapped = machine.client().ping().get("windows")
    check("a window is mapped after the restart", bool(mapped), f"mapped windows={mapped}")
    if not mapped:
        # Why nothing is mapped is inside the container: the browser's own log
        # says whether it drew, and the window manager's says whether it
        # managed. Without both, the next run reports the same two words again.
        probe = machine.run(["sh", "-c",
                             "echo display=$DISPLAY; "
                             "ps aux | grep -E '[o]penbox|[c]hromium|[X]vfb' | cut -c1-120; echo ---; "
                             "xwininfo -root -children 2>&1 | head -20; echo ---; "
                             "xprop -root _NET_CLIENT_LIST _NET_SUPPORTING_WM_CHECK 2>&1 | head -4; echo ---; "
                             "tail -30 /tmp/chromium.log 2>&1; echo ---; "
                             "tail -10 /tmp/openbox.log 2>&1"], timeout_seconds=30.0)
        print("  desktop inside the sandbox:\n" + (probe.stdout or probe.stderr or "")[:3000])
    readiness = manager.readiness(NAME)
    check("readiness says when the display is blank",
          (readiness.windows != 0) or ("blank" in readiness.detail), readiness.detail)

    client = machine.client()
    pages = [entry for entry in client.cdp_targets() if entry.get("type") == "page"]
    check("CDP lists the open page", bool(pages),
          ", ".join(f"{entry.get('title') or '(untitled)'} {entry.get('url')}" for entry in pages)[:140])

    client.cdp("Page.navigate", {"url": "file:///home/agent/page.html"}, timeout_seconds=30.0)
    title = body = ""
    deadline = time.time() + 30
    while time.time() < deadline:
        title = evaluate(client, "document.title")
        body = evaluate(client, "document.body ? document.body.innerText : ''")
        if "hello from the sandbox page" in body:
            break
        time.sleep(0.5)
    check("CDP navigates the browser", title == "agent ready", f"title={title!r}")
    check("CDP reads the page text", "hello from the sandbox page" in body, body.replace("\n", " ")[:90])
    clicked = client.cdp("Runtime.evaluate", {
        "expression": "(() => { const el = document.getElementById('marker');"
                      " el.click(); return el.tagName + ':' + el.id; })()",
        "returnByValue": True,
    })
    check("CDP clicks by element", clicked.get("result", {}).get("value") == "H1:marker",
          str(clicked.get("result", {}))[:80])
    # Input has to reach the desktop the screenshots come from. The typing goes
    # through the control channel; the page reports what it received.
    evaluate(client, "document.getElementById('box').focus()")
    client.type_text("agent123")
    typed = evaluate(client, "document.getElementById('box').value")
    check("the channel types into the desktop", typed == "agent123", f"box={typed!r}")
    url = evaluate(client, "location.href")
    check("CDP reports the address", url.endswith("/home/agent/page.html"), url)
finally:
    manager.remove(NAME, force=True)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
