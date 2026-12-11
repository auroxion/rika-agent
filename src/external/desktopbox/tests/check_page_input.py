#!/usr/bin/env python3
"""Typing into a page, checked without a browser or a container.

Typing at a desktop lands wherever the browser keeps keyboard focus, and a
browser keeps it in its own address bar until the page itself is clicked. The
first version of the live desktop check typed after a DOM focus() and read an
empty field, while the screenshot it saved showed "agen" sitting in the omnibox:
a tool reporting success while the text went somewhere else is the exact failure
this code exists to remove.

So the client clicks the field it was asked for, refuses when the focus is on
nothing or on something that takes no text, and reads the field back before it
reports success. A fake page stands in for Chromium here, which makes every one
of those refusals cheap enough to check on every change; the real desktop is
proven separately by ``live_agent_ready.py``.

    python3 src/external/desktopbox/tests/check_page_input.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from desktopbox import client as client_module  # noqa: E402
from desktopbox.client import DesktopClient, PageInputError  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


class FakePage(DesktopClient):
    """One page with fields, answering the same CDP calls the real client makes."""

    def __init__(self, *, fields: dict[str, dict[str, Any]] | None = None, focus: str = "BODY",
                 url: str = "file:///home/agent/page.html", swallow_text: bool = False,
                 navigate_on_type: bool = False) -> None:
        super().__init__("/nonexistent-channel", timeout=1.0)
        self.fields = fields if fields is not None else {
            "box": {"tag": "INPUT", "editable": True, "value": ""},
        }
        self.focus = focus
        self.url = url
        self.swallow_text = swallow_text
        self.navigate_on_type = navigate_on_type
        self.calls: list[str] = []
        self._pointing_at = ""

    def cdp(self, method: str, params: dict[str, Any] | None = None, *,
            target: str = "", timeout_seconds: float = 20.0) -> dict[str, Any]:
        params = params or {}
        self.calls.append(method)
        if method == "Page.bringToFront":
            return {}
        if method == "Input.dispatchMouseEvent":
            # A click is what moves the browser's focus into the page, so the fake
            # page focuses whatever the pointer landed on.
            if params.get("type") == "mousePressed" and self._pointing_at:
                self.focus = self._pointing_at
            return {}
        if method == "Input.insertText":
            if not self.swallow_text and self.focus in self.fields:
                self.fields[self.focus]["value"] += str(params.get("text") or "")
            if self.navigate_on_type:
                self.url = "https://elsewhere.example/"
            return {}
        if method == "Runtime.evaluate":
            return {"result": {"value": self._evaluate(str(params.get("expression") or ""))}}
        raise AssertionError(f"unexpected CDP method in this check: {method}")

    def _evaluate(self, expression: str) -> str:
        if expression == "location.href":
            return self.url
        if expression == client_module._FOCUSED_ELEMENT:
            if self.focus == "BODY" or self.focus not in self.fields:
                return json.dumps({"focused": True, "editable": False, "tag": "BODY", "id": ""})
            field = self.fields[self.focus]
            return json.dumps({"focused": True, "editable": bool(field["editable"]),
                               "tag": field["tag"], "id": self.focus})
        if expression == client_module._FOCUSED_VALUE:
            field = self.fields.get(self.focus)
            return str(field["value"]) if field else ""
        if expression.startswith(client_module._LOCATE_FIELD.split("%s")[0]):
            match = re.search(r"querySelector\((.*?)\);", expression)
            selector = json.loads(match.group(1)) if match else ""
            field_id = selector.lstrip("#")
            if field_id not in self.fields:
                return json.dumps({"found": False})
            field = self.fields[field_id]
            self._pointing_at = field_id
            return json.dumps({"found": True, "editable": bool(field["editable"]),
                               "tag": field["tag"], "id": field_id, "x": 96.5, "y": 124.0})
        raise AssertionError(f"unexpected expression in this check: {expression[:60]}")


def refused(name: str, fragment: str, call) -> None:
    try:
        call()
    except PageInputError as error:
        check(name, fragment in str(error), str(error)[:100])
    except Exception as error:  # noqa: BLE001 - any other error is a failure here
        check(name, False, f"{type(error).__name__}: {error}")
    else:
        check(name, False, "it returned without refusing")


page = FakePage()
typed = page.type_into_page("agent123", selector="#box")
check("typing into a field by selector works", typed["value"] == "agent123", f"value={typed['value']!r}")
check("it reports the field it filled", typed["tag"] == "INPUT" and typed["id"] == "box", str(typed))
check("it reports the character count", typed["characters"] == 8, str(typed["characters"]))
check("the address did not change", typed["url_before"] == typed["url_after"], typed["url_after"])
check("it clicked the field before typing, because a click moves the browser's focus",
      page.calls.index("Input.dispatchMouseEvent") < page.calls.index("Input.insertText"),
      " -> ".join(page.calls))

already = FakePage(focus="box")
already.type_into_page("hello")
check("with no selector it types into what the page has focused",
      already.fields["box"]["value"] == "hello", f"value={already.fields['box']['value']!r}")
check("and it does not click when nothing was named", "Input.dispatchMouseEvent" not in already.calls,
      " -> ".join(already.calls))

refused("typing at a field that is not there is refused", "no element matches",
        lambda: FakePage().type_into_page("x", selector="#missing"))
refused("typing at something that takes no text is refused", "does not take typed text",
        lambda: FakePage(fields={"h1": {"tag": "H1", "editable": False, "value": ""}})
        .type_into_page("x", selector="#h1"))
refused("typing with the focus on the page body is refused", "does not take typed text",
        lambda: FakePage().type_into_page("x"))
refused("empty text is refused", "no text to type", lambda: FakePage().type_into_page(""))
refused("a field that swallows the text is refused", "did not take the text",
        lambda: FakePage(swallow_text=True).type_into_page("x", selector="#box"))
refused("a page that navigates while typing is refused", "changed the page address",
        lambda: FakePage(navigate_on_type=True).type_into_page("x", selector="#box"))

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
