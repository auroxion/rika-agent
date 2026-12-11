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
import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SHOT_DIR = Path(os.environ.get("AIRA_SHOT_DIR", "/tmp/aira-shots"))


def save_shot(name: str, png: bytes) -> None:
    """Keep the pixels. A claim about a display should come with a picture."""
    try:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        (SHOT_DIR / name).write_bytes(png)
        print(f"  saved {SHOT_DIR / name} ({len(png)} bytes)")
    except OSError as error:
        print(f"  could not save {name}: {error}")


def distinct_colours(png: bytes, steps: int = 64) -> int:
    """How many different RGB values a grid sample of the PNG contains.

    A screenshot of an empty root and one of a rendered page are both a valid
    PNG of the right size, so size proves nothing about whether anything was
    drawn. No image library is available to the test host, and PNG is simple
    enough to read here: parse the header, inflate the data, undo the filters.
    """
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    position = 8
    data = b""
    width = height = depth = colour = 0
    while position + 8 <= len(png):
        length = struct.unpack(">I", png[position:position + 4])[0]
        kind = png[position + 4:position + 8]
        chunk = png[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", chunk[:10])
        elif kind == b"IDAT":
            data += chunk
        elif kind == b"IEND":
            break
    if depth != 8 or colour not in (2, 6):
        raise ValueError(f"unsupported PNG (depth {depth}, colour type {colour})")
    channels = 3 if colour == 2 else 4
    stride = width * channels
    raw = zlib.decompress(data)
    previous = bytearray(stride)
    rows: list[bytes] = []
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        line = bytearray(raw[offset:offset + stride])
        offset += stride
        if filter_type == 1:
            for index in range(channels, stride):
                line[index] = (line[index] + line[index - channels]) & 0xFF
        elif filter_type == 2:
            for index in range(stride):
                line[index] = (line[index] + previous[index]) & 0xFF
        elif filter_type == 3:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                line[index] = (line[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif filter_type == 4:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                up = previous[index]
                upleft = previous[index - channels] if index >= channels else 0
                estimate = left + up - upleft
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - upleft)
                predictor = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upleft)
                line[index] = (line[index] + predictor) & 0xFF
        rows.append(bytes(line))
        previous = line
    seen: set[bytes] = set()
    for y in range(0, height, max(1, height // steps)):
        row = rows[y]
        for x in range(0, width, max(1, width // steps)):
            start = x * channels
            seen.add(row[start:start + 3])
    return len(seen)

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
    save_shot("after-restart.png", shot)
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
    # The pixels are the product. Save them, and check that loading the page
    # changed them: a blank root and a rendered page are both a valid PNG of
    # the right size, so size alone proves nothing was drawn.
    drawn, drawn_meta = client.screenshot()
    save_shot("agent-ready.png", drawn)
    try:
        colours = distinct_colours(drawn)
        detail = f"{colours} distinct colours across {drawn_meta.get('width')}x{drawn_meta.get('height')}"
    except Exception as error:
        colours = -1
        detail = f"could not read the screenshot: {error}"
    # One colour is an empty root. Black text on white is two, so the bar is
    # "not flat", not "colourful", and the byte comparison with the shot taken
    # before navigation says whether loading the page changed anything at all.
    check("the page is drawn, not a blank root", colours > 1, detail)
    changed = drawn != shot
    check("loading the page changed the display", changed,
          "" if changed else "the screenshot is identical to the one taken before navigation")
    clicked = client.cdp("Runtime.evaluate", {
        "expression": "(() => { const el = document.getElementById('marker');"
                      " el.click(); return el.tagName + ':' + el.id; })()",
        "returnByValue": True,
    })
    check("CDP clicks by element", clicked.get("result", {}).get("value") == "H1:marker",
          str(clicked.get("result", {}))[:80])
    # Input has to reach the desktop the screenshots come from, and a browser
    # keeps keyboard focus in its own address bar until the page is clicked.
    # Focusing the element in the DOM is not enough: the first version of this
    # check did that, typed, and read an empty box while the text went into the
    # omnibox (the screenshot it saved showed "agen" in the address bar). The
    # click is what moves the browser's focus into the page, which is also what a
    # person does. The typing itself goes through the control channel.
    geometry = evaluate(client, "(() => { const r = document.getElementById('box').getBoundingClientRect();"
                                " return JSON.stringify({x: r.x + r.width / 2, y: r.y + r.height / 2}); })()")
    try:
        centre = json.loads(geometry or "{}")
    except ValueError:
        centre = {}
    check("the page reports where its input is", isinstance(centre.get("x"), (int, float)),
          geometry[:80] or "no geometry")
    if isinstance(centre.get("x"), (int, float)):
        client.cdp("Page.bringToFront")
        for event in ("mousePressed", "mouseReleased"):
            client.cdp("Input.dispatchMouseEvent", {
                "type": event, "x": centre["x"], "y": centre["y"],
                "button": "left", "clickCount": 1,
            })
    client.type_text("agent123")
    # Keys reach the page through X, on the browser's own event loop, so the value
    # is read until it arrives rather than once, immediately after the last key.
    typed = ""
    deadline = time.time() + 10
    while time.time() < deadline:
        typed = evaluate(client, "document.getElementById('box').value")
        if typed == "agent123":
            break
        time.sleep(0.25)
    check("the channel types into the desktop", typed == "agent123", f"box={typed!r}")
    typed_shot, _ = client.screenshot()
    save_shot("after-typing.png", typed_shot)

    # The browser tool's own path. The click, the insert and the read-back live in
    # the channel client, so this exercises exactly the code the tool calls, and it
    # has to refuse the two ways a blind type goes wrong: a field that is not there,
    # and focus that is not on a field.
    evaluate(client, "document.getElementById('box').value = ''")
    page_typed = client.type_into_page("second run", selector="#box")
    check("the browser types into a field by its selector", page_typed["value"] == "second run",
          f"value={page_typed['value']!r}")
    check("typing left the page address alone",
          page_typed["url_before"] == page_typed["url_after"], page_typed["url_after"])
    try:
        client.type_into_page("nope", selector="#missing")
        check("typing at a field that is not there is refused", False, "it returned without an error")
    except Exception as error:
        check("typing at a field that is not there is refused", "no element matches" in str(error),
              str(error)[:90])
    evaluate(client, "document.activeElement && document.activeElement.blur()")
    try:
        client.type_into_page("nope")
        check("typing with nothing focused is refused", False, "it returned without an error")
    except Exception as error:
        check("typing with nothing focused is refused", "does not take typed text" in str(error),
              str(error)[:110])
    url = evaluate(client, "location.href")
    check("CDP reports the address", url.endswith("/home/agent/page.html"), url)
finally:
    manager.remove(NAME, force=True)

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
