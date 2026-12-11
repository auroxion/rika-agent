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


def spec_of(source: str, tool: str) -> str:
    """The ToolSpec block for one tool: what the model is actually offered."""
    match = re.search(rf'ToolSpec\(\s*name="{tool}",', source)
    if not match:
        return ""
    rest = source[match.end():]
    following = re.search(r"ToolSpec\(", rest)
    return rest[: following.start()] if following else rest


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
                   ("client.drag(", "gui_drag"), ("client.focus(", "gui_focus"),
                   ("client.launch(", "gui_launch"),
                   ("client.windows(", "gui_observe")):
    check(f"{tool} drives the desktop channel", call in gui)
check("the browser tool drives CDP over the channel", "client.cdp(" in browser)
# The tool must not grow its own typing path: the click, the insert and the
# read-back live in the channel client, where the live check can prove them.
check("the browser tool types through the channel's page input", "client.type_into_page(" in browser)
for param in ('"text"', '"selector"'):
    spec = spec_of(source, "browser")
    check(f"browser offers {param} in its schema", param in spec)
check("the browser tool lists the type action", '"type"' in spec_of(source, "browser"))

# A handler can read an argument the tool's schema never declares, and then the
# model cannot ask for it: double-click and the scroll position both existed in
# the handler and nowhere a caller could see.
for tool, param in (("gui_click", '"clicks"'), ("gui_scroll", '"x"'), ("gui_scroll", '"y"'),
                    ("gui_drag", '"x1"'), ("gui_drag", '"y2"'), ("gui_drag", '"duration_ms"'),
                    ("clipboard", '"target"'), ("clipboard", '"direction"'),
                    ("gui_launch", '"argv"')):
    spec = spec_of(source, tool)
    check(f"{tool} offers {param} in its schema", param in spec)

# A screenshot the agent cannot see is a tool that reports a resolution. The GUI
# tools are advertised as needing vision, so the frame has to reach a model.
screenshot = body_of(source, "handler_screenshot")
check("screenshot asks a vision model to look at the frame", "describe_image(" in screenshot)
check("screenshot says why it cannot describe the frame",
      "no connected model can see images" in screenshot)

# The clipboard used to be the sandbox's alone, so "copy and paste" only worked
# when both sides were the same display. Both directions have to be wired.
clipboard = body_of(source, "handler_clipboard")
check("clipboard reads the host clipboard", "host_clipboard.read_text(" in clipboard)
check("clipboard writes the host clipboard", "host_clipboard.write_text(" in clipboard)
check("clipboard sync covers both directions",
      '"to_sandbox"' in clipboard and '"to_host"' in clipboard)

# The other half of the same failure: a tool that calls a channel method the
# container's own agent does not implement fails only at the far end, on a real
# desktop, at the moment somebody is trying to use it.
DESKTOP_PACKAGE = BACKEND.parents[1] / "external" / "desktopbox"
desktopd = (DESKTOP_PACKAGE / "desktopd" / "desktopd.py").read_text()
client = (DESKTOP_PACKAGE / "client.py").read_text()
# The channel client and the control agent do not share method names: a chord is
# ``key`` on the client and ``press`` on the agent, so both names are checked.
for client_method, agent_method in (("click", "click"), ("type_text", "type_text"),
                                    ("scroll", "scroll"), ("key", "press"),
                                    ("windows", "windows"), ("drag", "drag"),
                                    ("focus", "focus")):
    check(f"the control agent implements {agent_method}", f"def {agent_method}(" in desktopd)
    check(f"the channel client exposes {client_method}", f"def {client_method}(" in client)
# `launch` has no method of its own on the agent: it starts the process straight
# from the dispatch table, so that is what proves the far end exists.
for method in ("drag", "focus", "launch"):
    check(f"the control agent dispatches {method}", f'method == "{method}"' in desktopd)

# Typing into a page has to move the browser's focus into the page first, and has
# to refuse when the focus is on nothing that takes text. Both are the reason the
# method exists, so both are checked here rather than trusted.
page_input = client[client.index("def type_into_page("):] if "def type_into_page(" in client else ""
check("the channel client can type into a page", bool(page_input))
check("page typing inserts text through CDP", "Input.insertText" in page_input)
check("page typing clicks the field to move the browser's focus",
      "Input.dispatchMouseEvent" in page_input)
check("page typing refuses when nothing is focused", "nothing in the page has focus" in page_input)
check("page typing refuses a target that takes no text", "does not take typed text" in page_input)
check("page typing reads the field back", "_FOCUSED_VALUE" in page_input)
check("page typing refuses text that did not arrive", "did not take the text" in page_input)

for tool in ("gui_click", "gui_type", "gui_scroll", "gui_key", "gui_drag", "gui_focus",
             "gui_launch", "gui_observe", "browser", "clipboard"):
    entry = re.search(rf'\n        "{tool}": (handler_\w+),', source)
    check(f"{tool} is registered", bool(entry), entry.group(1) if entry else "not registered")

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
