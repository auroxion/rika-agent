#!/usr/bin/env python3
"""Host-side client for the in-container desktopd control channel.

Speaks the same unix socket from the host side: one JSON line per call, and an
optional raw payload whose length the reply header carries.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any


class DesktopChannelError(RuntimeError):
    """The control channel refused or broke a call."""


class PageInputError(RuntimeError):
    """Text could not be typed into a page, and saying so beats typing blind."""


#: Where a field is on the page, and whether it takes typed text at all.
_LOCATE_FIELD = """(() => {
  const el = document.querySelector(%s);
  if (!el) return JSON.stringify({found: false});
  el.scrollIntoView({block: 'center', inline: 'nearest'});
  const box = el.getBoundingClientRect();
  const editable = !!(el.isContentEditable || ['INPUT', 'TEXTAREA'].includes(el.tagName));
  return JSON.stringify({found: true, editable, tag: el.tagName, id: el.id || '',
                         x: box.x + box.width / 2, y: box.y + box.height / 2});
})()"""

#: What the page itself considers focused right now.
_FOCUSED_ELEMENT = """(() => {
  const el = document.activeElement;
  if (!el) return JSON.stringify({focused: false});
  const editable = !!(el.isContentEditable || ['INPUT', 'TEXTAREA'].includes(el.tagName));
  return JSON.stringify({focused: true, editable, tag: el.tagName, id: el.id || ''});
})()"""

#: What the focused field holds, which is how the caller knows the text arrived.
_FOCUSED_VALUE = """(() => {
  const el = document.activeElement;
  if (!el) return '';
  if (el.isContentEditable) return el.textContent || '';
  return typeof el.value === 'string' ? el.value : '';
})()"""


class DesktopClient:
    def __init__(self, socket_path: str | Path, *, timeout: float = 60.0) -> None:
        self.socket_path = str(socket_path)
        self.timeout = timeout
        self._socket: socket.socket | None = None
        self._buffer = b""
        self._counter = 0

    # -- plumbing -------------------------------------------------------
    def connect(self) -> "DesktopClient":
        if self._socket is None:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.settimeout(self.timeout)
            connection.connect(self.socket_path)
            self._socket = connection
            self._buffer = b""
        return self

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None
                self._buffer = b""

    def __enter__(self) -> "DesktopClient":
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _readline(self) -> bytes:
        assert self._socket is not None
        while b"\n" not in self._buffer:
            chunk = self._socket.recv(1 << 16)
            if not chunk:
                raise DesktopChannelError("control channel closed")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line

    def _read_exactly(self, count: int) -> bytes:
        assert self._socket is not None
        while len(self._buffer) < count:
            chunk = self._socket.recv(min(1 << 20, count - len(self._buffer)))
            if not chunk:
                raise DesktopChannelError("control channel closed mid-payload")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def call(self, method: str, params: dict[str, Any] | None = None,
             payload: bytes | None = None) -> tuple[dict[str, Any], bytes | None]:
        self.connect()
        assert self._socket is not None
        self._counter += 1
        request = {"id": self._counter, "method": method, "params": params or {}}
        if payload is not None:
            request["params"] = dict(request["params"], payload_bytes=len(payload))
        try:
            self._socket.sendall(json.dumps(request).encode("utf-8") + b"\n")
        except (BrokenPipeError, ConnectionResetError, OSError) as error:
            self.close()
            raise DesktopChannelError(f"control channel closed: {error}") from error
        if payload:
            self._socket.sendall(payload)
        try:
            header = json.loads(self._readline().decode("utf-8"))
        except (BrokenPipeError, ConnectionResetError, OSError) as error:
            # The container was restarted under us; the connection is dead and
            # the next call has to make a new one.
            self.close()
            raise DesktopChannelError(f"control channel closed: {error}") from error
        if header.get("id") != self._counter:
            raise DesktopChannelError(f"reply id mismatch: {header.get('id')} != {self._counter}")
        if not header.get("ok"):
            raise DesktopChannelError(f"{header.get('error_type')}: {header.get('error')}")
        size = int(header.get("payload_bytes") or 0)
        body = self._read_exactly(size) if size else None
        return header, body

    # -- operations -----------------------------------------------------
    def ping(self) -> dict[str, Any]:
        return self.call("ping")[0]

    def screenshot(self) -> tuple[bytes, dict[str, Any]]:
        header, payload = self.call("screenshot")
        if not payload or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            raise DesktopChannelError("screenshot did not return a PNG")
        return payload, header

    def click(self, x: int, y: int, *, button: int = 1, clicks: int = 1) -> dict[str, Any]:
        return self.call("click", {"x": x, "y": y, "button": button, "clicks": clicks})[0]

    def move(self, x: int, y: int) -> dict[str, Any]:
        return self.call("move", {"x": x, "y": y})[0]

    def type_text(self, text: str) -> dict[str, Any]:
        return self.call("type", {"text": text})[0]

    def key(self, combo: str) -> dict[str, Any]:
        return self.call("key", {"combo": combo})[0]

    def scroll(self, x: int, y: int, amount: int = 3, *, horizontal: bool = False) -> dict[str, Any]:
        return self.call("scroll", {"x": x, "y": y, "amount": amount, "horizontal": horizontal})[0]

    def drag(self, x1: int, y1: int, x2: int, y2: int, *, button: int = 1,
             steps: int = 12, duration_seconds: float = 0.25) -> dict[str, Any]:
        return self.call("drag", {"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                                  "button": button, "steps": steps,
                                  "duration_seconds": duration_seconds})[0]

    def focus(self, match: str = "") -> dict[str, Any]:
        return self.call("focus", {"match": match})[0]

    def windows(self) -> list[dict[str, Any]]:
        return self.call("windows")[0].get("windows", [])

    def clipboard_get(self) -> str:
        return str(self.call("clipboard_get")[0].get("text") or "")

    def clipboard_set(self, text: str) -> dict[str, Any]:
        return self.call("clipboard_set", {"text": text}, payload=text.encode())[0]

    def cdp_targets(self) -> list[dict[str, Any]]:
        """The pages Chromium is serving to the debugger, inside the sandbox."""
        return self.call("cdp_targets")[0].get("targets", [])

    def cdp(self, method: str, params: dict[str, Any] | None = None, *,
            target: str = "", timeout_seconds: float = 20.0) -> dict[str, Any]:
        """Run one Chrome DevTools Protocol command against a page in the sandbox."""
        header, _ = self.call("cdp", {
            "method": method,
            "params": params or {},
            "target": target,
            "timeout_seconds": timeout_seconds,
        })
        return header.get("result") or {}

    def _page_value(self, expression: str, *, target: str = "") -> str:
        """Evaluate one expression in the page and return its value as text."""
        result = self.cdp("Runtime.evaluate",
                          {"expression": expression, "returnByValue": True}, target=target)
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            raise DesktopChannelError(f"the page refused the script: {details.get('text') or details}")
        value = result.get("result", {}).get("value")
        return "" if value is None else str(value)

    def type_into_page(self, text: str, *, selector: str = "",
                       target: str = "") -> dict[str, Any]:
        """Type into a page's field, and say what that field holds afterwards.

        Keys sent to the desktop go wherever the browser keeps focus, and a browser
        keeps it in its own address bar until the page is clicked: an agent that
        types blind fills the omnibox and can navigate away instead of filling the
        field it meant. So this does what a person does. With a selector it clicks
        that element, because the click is what moves the browser's focus into the
        page; with no selector it types into whatever the page already has focused.
        Either way it refuses when the focus is on nothing or on something that does
        not take text, and it reads the field back rather than reporting success.
        """
        if not text:
            raise PageInputError("there is no text to type")
        url_before = self._page_value("location.href", target=target)
        if selector:
            located = json.loads(self._page_value(_LOCATE_FIELD % json.dumps(selector),
                                                  target=target) or "{}")
            if not located.get("found"):
                raise PageInputError(f"no element matches {selector!r}")
            if not located.get("editable"):
                raise PageInputError(
                    f"{selector!r} is a {located.get('tag')}, which does not take typed text"
                )
            self.cdp("Page.bringToFront", {}, target=target)
            for event, buttons in (("mousePressed", 1), ("mouseReleased", 0)):
                self.cdp("Input.dispatchMouseEvent", {
                    "type": event,
                    "x": located["x"],
                    "y": located["y"],
                    "button": "left",
                    "buttons": buttons,
                    "clickCount": 1,
                }, target=target)
        focused = json.loads(self._page_value(_FOCUSED_ELEMENT, target=target) or "{}")
        if not focused.get("focused"):
            raise PageInputError("nothing in the page has focus, so the text was not typed anywhere")
        if not focused.get("editable"):
            where = f"{focused.get('tag')}{' #' + focused['id'] if focused.get('id') else ''}"
            raise PageInputError(
                f"the page has focus on {where}, which does not take typed text: click the field first"
            )
        self.cdp("Input.insertText", {"text": text}, target=target)
        value = self._page_value(_FOCUSED_VALUE, target=target)
        url_after = self._page_value("location.href", target=target)
        if url_after != url_before:
            raise PageInputError(
                f"typing changed the page address from {url_before} to {url_after}, so the text did "
                "not go into the field"
            )
        if text not in value:
            raise PageInputError(
                f"the field did not take the text: it holds {value[:80]!r}"
            )
        return {
            "selector": selector,
            "tag": focused.get("tag"),
            "id": focused.get("id", ""),
            "characters": len(text),
            "value": value,
            "url_before": url_before,
            "url_after": url_after,
        }

    def exec(self, argv: list[str], *, timeout_seconds: float = 120.0,
             cwd: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"argv": argv, "timeout_seconds": timeout_seconds}
        if cwd:
            params["cwd"] = cwd
        return self.call("exec", params)[0]

    def launch(self, argv: list[str], *, cwd: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"argv": argv}
        if cwd:
            params["cwd"] = cwd
        return self.call("launch", params)[0]

    def put_file(self, path: str, data: bytes, *, mode: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"path": path}
        if mode is not None:
            params["mode"] = mode
        return self.call("put_file", params, payload=data)[0]

    def get_file(self, path: str, *, max_bytes: int = 64 << 20) -> bytes:
        header, payload = self.call("get_file", {"path": path, "max_bytes": max_bytes})
        return payload or b""

    def stat_file(self, path: str) -> dict[str, Any]:
        return self.call("stat_file", {"path": path})[0]

    def shutdown(self) -> dict[str, Any]:
        return self.call("shutdown")[0]
