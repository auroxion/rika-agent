#!/usr/bin/env python3
"""A handler that reports success while doing nothing has to fail this check.

The bridge's GUI tools used to build a shell command with a hardcoded
``DISPLAY=:0`` (the desktop runs on ``:99``) and end it with
``|| echo "... fallback"``. Every click moved nothing and returned a cheerful
string, and nothing noticed: the tests exercised the sandbox, not the tool that
was supposed to reach it.

This is the static half of that lesson, cheap enough to run on every change. It
does not prove the tools work (``src/external/desktopbox/tests/live_agent_ready.py``
does that against a real desktop); it proves they cannot quietly stop working.

    python3 src/bridge/tests/check_gui_channel.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

BACKEND = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "aira_backend.py"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def body_of(source: str, name: str) -> str:
    """The text of one handler, up to the next method at the same indent."""
    match = re.search(rf"\n    def {name}\(", source)
    if not match:
        return ""
    rest = source[match.end():]
    following = re.search(r"\n    def ", rest)
    return rest[: following.start()] if following else rest


source = BACKEND.read_text()
gui = body_of(source, "handler_gui_input")
browser = body_of(source, "handler_browser")

check("the GUI handler is still there", bool(gui))
check("the browser handler is still there", bool(browser))

code = "\n".join(
    line for line in gui.splitlines() if not line.strip().startswith("#") and "``" not in line
)
check("the GUI handler does not set a display of its own", "DISPLAY=" not in code)
check("the GUI handler does not mask a failed command", "|| echo" not in code)
for call, tool in (("client.click(", "gui_click"), ("client.type_text(", "gui_type"),
                   ("client.scroll(", "gui_scroll"), ("client.key(", "gui_key"),
                   ("client.windows(", "gui_observe")):
    check(f"{tool} drives the desktop channel", call in gui)
check("the browser tool drives CDP over the channel", "client.cdp(" in browser)

for tool in ("gui_click", "gui_type", "gui_scroll", "gui_key", "gui_observe", "browser"):
    entry = re.search(rf'\n        "{tool}": (handler_\w+),', source)
    check(f"{tool} is registered", bool(entry), entry.group(1) if entry else "not registered")

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
