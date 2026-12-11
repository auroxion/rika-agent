#!/usr/bin/env python3
"""desktopd: the in-container control agent for the aira desktop sandbox.

One unix socket carries everything the host needs: frames, synthetic input,
window state, process execution and file transfer. Nothing else has to be
exposed, so a container needs no published ports and no inbound network.

Wire format
-----------
Requests are one JSON object per line. Replies are one JSON object per line
optionally followed by a raw payload whose length the header carries:

    {"id": 7, "ok": true, "frame_bytes": 91234, "width": 1280, ...}\n
    <91234 raw bytes>

Binary payloads only travel when the method produces or consumes one
(screenshot, get_file, put_file), so ordinary calls stay human readable.
"""

from __future__ import annotations

import argparse
import fcntl
import io
import base64
import json
import os
import pty
import shlex
import shutil
import stat
import socket
import socketserver
import struct
import subprocess
import sys
import termios
import threading
import time
import traceback
import uuid
from typing import Any

PROTOCOL_VERSION = 1

try:  # python-xlib is the only hard requirement for input and frames
    from Xlib import X, XK, display as xdisplay, protocol
    from Xlib.ext import xtest
except Exception:  # pragma: no cover - reported through ping()
    X = None  # type: ignore[assignment]
    XK = None  # type: ignore[assignment]
    xdisplay = None  # type: ignore[assignment]
    protocol = None  # type: ignore[assignment]
    xtest = None  # type: ignore[assignment]

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]


class TerminalSession:
    """One shell on a pseudo-terminal, drained into a buffer by a reader thread."""

    def __init__(self, shell: str = "/bin/sh") -> None:
        pid, fd = pty.fork()
        if pid == 0:  # child
            os.environ["TERM"] = "xterm-256color"
            os.execv(shell, [shell])
        self.pid = pid
        self.fd = fd
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.alive = True
        threading.Thread(target=self._pump, name=f"pty-{pid}", daemon=True).start()

    def _pump(self) -> None:
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                break
            if not data:
                break
            with self.lock:
                self.buffer.extend(data)
        self.alive = False

    def read(self, timeout_seconds: float) -> bytes:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            with self.lock:
                if self.buffer:
                    data = bytes(self.buffer)
                    self.buffer.clear()
                    return data
            if not self.alive:
                break
            time.sleep(0.02)
        with self.lock:
            data = bytes(self.buffer)
            self.buffer.clear()
        return data

    def write(self, data: bytes) -> None:
        os.write(self.fd, data)

    def resize(self, columns: int, rows: int) -> None:
        packed = struct.pack("HHHH", int(rows), int(columns), 0, 0)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, packed)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass
        try:
            os.kill(self.pid, 9)
        except OSError:
            pass


TERMINALS: dict[str, TerminalSession] = {}


class Desktop:
    """X11 side effects, kept behind one lock so frames and input never race."""

    def __init__(self, display_name: str) -> None:
        self.display_name = display_name
        self._lock = threading.RLock()
        self._display = None

    @property
    def display(self):
        if self._display is None:
            if xdisplay is None:
                raise RuntimeError("python-xlib is not installed in the image")
            self._display = xdisplay.Display(self.display_name)
        return self._display

    # -- frames ---------------------------------------------------------
    def screenshot(self) -> tuple[bytes, int, int]:
        with self._lock:
            d = self.display
            root = d.screen().root
            geometry = root.get_geometry()
            width, height = geometry.width, geometry.height
            raw = root.get_image(0, 0, width, height, X.ZPixmap, 0xFFFFFFFF)
            data = getattr(raw, "data", None)
            if isinstance(data, list):
                data = bytes(data)
            if not isinstance(data, (bytes, bytearray)):
                raise RuntimeError("X server returned an unexpected image payload")
            if Image is None:
                raise RuntimeError("Pillow is not installed in the image")
            image = Image.frombytes("RGB", (width, height), bytes(data), "raw", "BGRX")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", compress_level=1)
            return buffer.getvalue(), width, height

    # -- input ----------------------------------------------------------
    def _keycode(self, keysym_name: str) -> tuple[int, bool]:
        d = self.display
        keysym = XK.string_to_keysym(keysym_name)
        if keysym == 0 and len(keysym_name) == 1:
            keysym = ord(keysym_name)
        if keysym == 0:
            raise ValueError(f"unknown key: {keysym_name}")
        keycode = d.keysym_to_keycode(keysym)
        if keycode == 0:
            raise ValueError(f"key not on this keyboard: {keysym_name}")
        needs_shift = d.keycode_to_keysym(keycode, 0) != keysym
        return keycode, needs_shift

    def _tap(self, keycode: int, shift: bool) -> None:
        d = self.display
        shift_code = d.keysym_to_keycode(XK.string_to_keysym("Shift_L"))
        if shift:
            xtest.fake_input(d, X.KeyPress, shift_code)
        xtest.fake_input(d, X.KeyPress, keycode)
        xtest.fake_input(d, X.KeyRelease, keycode)
        if shift:
            xtest.fake_input(d, X.KeyRelease, shift_code)
        d.sync()

    def type_text(self, text: str) -> None:
        with self._lock:
            # Keys follow input focus, so a channel that types without one
            # reports success and delivers nothing.
            self._focus_target()
            for character in text:
                keycode, shift = self._keycode(character)
                self._tap(keycode, shift)
                time.sleep(0.008)

    def press(self, combo: str) -> None:
        """Press a chord such as ``ctrl+t`` or ``Return``."""
        with self._lock:
            d = self.display
            # A chord follows input focus exactly like typed text does.
            self._focus_target()
            names = [part.strip() for part in combo.split("+") if part.strip()]
            if not names:
                raise ValueError("empty key chord")
            modifiers = {
                "ctrl": "Control_L", "control": "Control_L",
                "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L",
            }
            codes: list[int] = []
            for name in names[:-1]:
                keysym = modifiers.get(name.lower(), name)
                codes.append(d.keysym_to_keycode(XK.string_to_keysym(keysym)))
            keycode, shift = self._keycode(names[-1])
            for code in codes:
                xtest.fake_input(d, X.KeyPress, code)
            if shift:
                codes.append(d.keysym_to_keycode(XK.string_to_keysym("Shift_L")))
                xtest.fake_input(d, X.KeyPress, codes[-1])
            xtest.fake_input(d, X.KeyPress, keycode)
            xtest.fake_input(d, X.KeyRelease, keycode)
            for code in reversed(codes):
                xtest.fake_input(d, X.KeyRelease, code)
            d.sync()

    def move(self, x: int, y: int) -> None:
        with self._lock:
            d = self.display
            xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y))
            d.sync()

    def click(self, x: int, y: int, button: int = 1, clicks: int = 1) -> None:
        with self._lock:
            d = self.display
            xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y))
            d.sync()
            for _ in range(max(1, clicks)):
                xtest.fake_input(d, X.ButtonPress, int(button))
                xtest.fake_input(d, X.ButtonRelease, int(button))
                d.sync()
                time.sleep(0.02)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: int = 1,
             steps: int = 12, duration_seconds: float = 0.25) -> None:
        """Press at one point, move with the button held, release at another.

        A click and a scroll cannot express a drag, and a drag is how a desktop
        is asked to do real work: select text, move a window, drag a slider,
        drop a file on a target. The pointer has to move while the button is
        held, so the motion is interpolated rather than teleported: an
        application that samples it (a canvas, a drag-and-drop target) sees
        nothing at all from one jump.
        """
        steps = max(1, min(60, int(steps)))
        with self._lock:
            d = self.display
            xtest.fake_input(d, X.MotionNotify, x=int(x1), y=int(y1))
            d.sync()
            xtest.fake_input(d, X.ButtonPress, int(button))
            d.sync()
            try:
                for step in range(1, steps + 1):
                    x = int(round(x1 + (x2 - x1) * step / steps))
                    y = int(round(y1 + (y2 - y1) * step / steps))
                    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
                    d.sync()
                    if duration_seconds > 0:
                        time.sleep(duration_seconds / steps)
            finally:
                # Release even if a move raised: a stuck button turns every
                # later pointer move into a selection nobody asked for.
                xtest.fake_input(d, X.ButtonRelease, int(button))
                d.sync()

    def scroll(self, x: int, y: int, amount: int, horizontal: bool = False) -> None:
        # X maps the wheel to buttons: 4/5 are up/down, 6/7 are left/right. A
        # tool that accepts a horizontal delta and silently scrolls vertically
        # is worse than one that does not accept it at all.
        if horizontal:
            button = 7 if amount > 0 else 6
        else:
            button = 4 if amount > 0 else 5
        with self._lock:
            d = self.display
            xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y))
            for _ in range(abs(amount)):
                xtest.fake_input(d, X.ButtonPress, button)
                xtest.fake_input(d, X.ButtonRelease, button)
            d.sync()

    # -- observation ----------------------------------------------------
    def _window_name(self, window) -> str:
        """A name from the first property that has one.

        Chromium sets _NET_WM_NAME (UTF-8) and leaves WM_NAME empty in some
        builds, and a window with no name is still a window on the desktop. The
        name is for a person reading a list, so it falls back to the class.
        """
        for property_name in ("_NET_WM_NAME", "WM_NAME"):
            try:
                value = window.get_full_property(self.display.intern_atom(property_name),
                                                 X.AnyPropertyType)
            except Exception:
                value = None
            if value is not None and value.value:
                raw = value.value
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                text = str(raw).strip()
                if text:
                    return text
        try:
            klass = window.get_wm_class()
        except Exception:
            klass = None
        if klass:
            return str(klass[-1])
        return ""

    def _window_entry(self, window) -> dict[str, Any] | None:
        try:
            attributes = window.get_attributes()
            geometry = window.get_geometry()
        except Exception:
            return None
        # A client window sits inside its manager's frame, so its own x/y are
        # relative to the frame: walk up to the root for a real position.
        x = y = 0
        node = window
        try:
            root_id = self.display.screen().root.id
            while node is not None and node.id != root_id:
                geom = node.get_geometry()
                x += geom.x
                y += geom.y
                node = node.query_tree().parent
        except Exception:
            pass
        return {
            "id": hex(window.id),
            "active": window.id == self._active_window_id(),
            "name": self._window_name(window),
            "x": x,
            "y": y,
            "width": geometry.width,
            "height": geometry.height,
            "mapped": attributes.map_state == X.IsViewable,
            "map_state": {X.IsUnmapped: "unmapped", X.IsUnviewable: "unviewable",
                          X.IsViewable: "viewable"}.get(attributes.map_state, str(attributes.map_state)),
        }

    def _active_window_id(self) -> int | None:
        """The window the manager says has focus, when it says anything."""
        try:
            value = self.display.screen().root.get_full_property(
                self.display.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
        except Exception:
            return None
        if value is None or not value.value:
            return None
        return int(value.value[0]) or None

    def focus(self, match: str) -> dict[str, Any]:
        """Give one window the focus, by a substring of its name.

        Keys reach whatever holds input focus. With one window on the desktop
        that is unambiguous; with several, an agent that can only type into
        "the active one" is typing into whatever was last clicked, which it did
        not choose. The window is raised through the manager as well as focused
        directly: openbox keeps its own idea of the active window, and a focus
        it does not know about is undone by the next pointer move.
        """
        wanted = match.strip().lower()
        with self._lock:
            d = self.display
            target = None
            for window_id in self._client_ids():
                window = d.create_resource_object("window", window_id)
                name = self._window_name(window).lower()
                if not wanted or wanted in name:
                    target = window
                    break
            if target is None:
                return {"focused": None, "reason": f"no window matches {match!r}"}
            try:
                target.set_input_focus(X.RevertToParent, X.CurrentTime)
            except Exception as error:
                return {"focused": None, "reason": f"the window refused focus: {error}"}
            try:
                event = protocol.event.ClientMessage(
                    window=target,
                    client_type=d.intern_atom("_NET_ACTIVE_WINDOW"),
                    data=(32, [1, X.CurrentTime, 0, 0, 0]),
                )
                d.screen().root.send_event(event, event_mask=X.SubstructureRedirectMask)
            except Exception:
                # The focus above already happened; a manager that will not
                # take the hint still leaves the window focused for XTEST.
                pass
            d.sync()
            return {"focused": self._window_name(target), "id": hex(target.id)}

    def _client_ids(self) -> list[int]:
        try:
            clients = self.display.screen().root.get_full_property(
                self.display.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
        except Exception:
            return []
        if clients is None or not clients.value:
            return []
        return [int(window_id) for window_id in clients.value]

    def clients(self) -> list[dict[str, Any]]:
        """Every window the manager manages, mapped or not, with the reason.

        This is the diagnostic view: when the desktop looks empty, this says
        whether the manager knows about a window that is not mapped, or whether
        there is no window at all.
        """
        with self._lock:
            entries = []
            for window_id in self._client_ids():
                entry = self._window_entry(self.display.create_resource_object("window", window_id))
                if entry:
                    entries.append(entry)
            return entries

    def windows(self) -> list[dict[str, Any]]:
        """The desktop's mapped top-level windows.

        A window manager reparents every client into a frame window, so walking
        the root's children finds the frames, not the applications: with openbox
        running that walk reports an empty desktop while the browser is right
        there. Ask the manager for its client list first, and walk the tree for
        named mapped windows only when there is no manager to ask. A client the
        manager lists without a name still counts: the name was the filter that
        hid a browser that was drawing.
        """
        with self._lock:
            d = self.display
            root = d.screen().root
            found: list[dict[str, Any]] = []
            client_ids = self._client_ids()
            if client_ids:
                for window_id in client_ids:
                    entry = self._window_entry(d.create_resource_object("window", window_id))
                    if entry and entry["mapped"]:
                        found.append(entry)
                return found

            def walk(window, depth: int = 0) -> None:
                if depth > 4:
                    return
                try:
                    children = window.query_tree().children
                except Exception:
                    return
                for child in children:
                    entry = self._window_entry(child)
                    if entry and entry["mapped"]:
                        found.append(entry)
                    walk(child, depth + 1)

            walk(root)
            return found

    def _focus_target(self):
        """The window keys should reach, focusing it when nothing has focus.

        XTEST keys go to whatever holds input focus. After a restart, or on a
        desktop nobody has clicked, that is the root window, so typed text goes
        nowhere while every call still succeeds. An agent needs to type without a
        person clicking first, so pick the window the manager calls active, or
        the last client it lists, and give it the focus.
        """
        d = self.display
        root = d.screen().root
        try:
            active = root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
        except Exception:
            active = None
        candidates: list[int] = []
        if active is not None and active.value:
            candidates.append(int(active.value[0]))
        candidates.extend(reversed(self._client_ids()))
        for window_id in candidates:
            if not window_id:
                continue
            try:
                window = d.create_resource_object("window", window_id)
                if window.get_attributes().map_state != X.IsViewable:
                    continue
                window.set_input_focus(X.RevertToParent, X.CurrentTime)
                d.sync()
                return window
            except Exception:
                continue
        return None


class DesktopHandler(socketserver.StreamRequestHandler):
    """One connection: JSON lines in, JSON lines (plus payloads) out."""

    desktop: Desktop  # injected on the server class

    def _reply(self, header: dict[str, Any], payload: bytes | None = None) -> None:
        header = dict(header)
        if payload is not None:
            header["payload_bytes"] = len(payload)
        self.wfile.write(json.dumps(header).encode("utf-8") + b"\n")
        if payload:
            self.wfile.write(payload)
        self.wfile.flush()

    def _read_payload(self, length: int) -> bytes:
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1 << 20))
            if not chunk:
                raise ConnectionError("client closed mid-payload")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def handle(self) -> None:  # noqa: C901 - one dispatch table, kept flat
        while True:
            line = self.rfile.readline()
            if not line:
                return
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except ValueError:
                self._reply({"id": None, "ok": False, "error": "malformed json"})
                continue
            request_id = request.get("id")
            method = request.get("method", "")
            params = request.get("params") or {}
            try:
                result, payload = self.dispatch(method, params)
                self._reply({"id": request_id, "ok": True, "method": method, **result}, payload)
            except Exception as exc:
                self._reply({
                    "id": request_id, "ok": False, "method": method,
                    "error": str(exc), "error_type": type(exc).__name__,
                    "traceback": traceback.format_exc(limit=3),
                })

    def dispatch(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any], bytes | None]:
        desktop = self.desktop
        if method == "ping":
            # ``windows`` is how many top-level windows are actually mapped. A
            # desktop whose control agent answers but draws nothing is not
            # ready, and only the display itself can say which it is.
            return {
                "protocol": PROTOCOL_VERSION,
                "pid": os.getpid(),
                "display": desktop.display_name,
                "geometry": self._geometry(),
                "windows": len(desktop.windows()),
                # The diagnostic view: every client the manager knows, with its
                # map state, so a blank desktop can say why it is blank.
                "clients": desktop.clients(),
                "browser_sandbox": _browser_sandbox_state(),
                "chromium": chromium_devtools(),
            }, None
        if method == "screenshot":
            started = time.time()
            png, width, height = desktop.screenshot()
            return {"width": width, "height": height, "captured_at": started,
                    "took_ms": int((time.time() - started) * 1000)}, png
        if method == "click":
            desktop.click(int(params["x"]), int(params["y"]),
                          int(params.get("button", 1)), int(params.get("clicks", 1)))
            return {"clicked": [int(params["x"]), int(params["y"])]}, None
        if method == "move":
            desktop.move(int(params["x"]), int(params["y"]))
            return {"moved": [int(params["x"]), int(params["y"])]}, None
        if method == "type":
            desktop.type_text(str(params.get("text", "")))
            return {"typed": len(str(params.get("text", "")))}, None
        if method == "key":
            desktop.press(str(params["combo"]))
            return {"pressed": params["combo"]}, None
        if method == "focus":
            return desktop.focus(str(params.get("match", ""))), None
        if method == "drag":
            desktop.drag(
                int(params["x1"]), int(params["y1"]), int(params["x2"]), int(params["y2"]),
                int(params.get("button", 1)),
                int(params.get("steps", 12)),
                float(params.get("duration_seconds", 0.25)),
            )
            return {"dragged": [[int(params["x1"]), int(params["y1"])],
                                [int(params["x2"]), int(params["y2"])]]}, None
        if method == "scroll":
            desktop.scroll(int(params["x"]), int(params["y"]), int(params.get("amount", 3)),
                           bool(params.get("horizontal", False)))
            return {"scrolled": int(params.get("amount", 3)),
                    "horizontal": bool(params.get("horizontal", False))}, None
        if method == "windows":
            return {"windows": desktop.windows()}, None
        if method == "clipboard_get":
            return {"text": clipboard_get()}, None
        if method == "clipboard_set":
            data = self._read_payload(int(params.get("payload_bytes", 0)))
            text = data.decode("utf-8", errors="replace") if data else str(params.get("text", ""))
            clipboard_set(text)
            return {"bytes": len(text.encode())}, None
        if method == "cdp_targets":
            return {"targets": cdp_targets()}, None
        if method == "cdp":
            result = cdp_call(
                str(params["method"]),
                params.get("params") or {},
                target=str(params.get("target") or ""),
                timeout=float(params.get("timeout_seconds", 20)),
            )
            return {"result": result}, None
        if method == "launch":
            argv = [str(part) for part in params["argv"]]
            if not shutil.which(argv[0]) and not os.path.exists(argv[0]):
                # A missing program has to read as a missing program: the image
                # ships chromium and the X tools, not every desktop app.
                raise ValueError(f"no such program on this desktop: {argv[0]}")
            process = subprocess.Popen(
                argv, cwd=params.get("cwd") or None,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"pid": process.pid, "argv": argv}, None
        if method == "exec":
            return self._exec(params), None
        if method == "put_file":
            data = self._read_payload(int(params["payload_bytes"]))
            path = str(params["path"])
            os.makedirs(os.path.dirname(path) or "/", exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(data)
            if "mode" in params:
                os.chmod(path, int(params["mode"]))
            return {"path": path, "bytes": len(data)}, None
        if method == "get_file":
            path = str(params["path"])
            with open(path, "rb") as handle:
                data = handle.read(int(params.get("max_bytes", 64 << 20)))
            return {"path": path}, data
        if method == "stat_file":
            path = str(params["path"])
            info = os.stat(path)
            return {"path": path, "size": info.st_size, "mode": oct(info.st_mode & 0o777),
                    "mtime": info.st_mtime, "exists": True}, None
        if method == "open_terminal":
            session_id = uuid.uuid4().hex
            TERMINALS[session_id] = TerminalSession(str(params.get("shell", "/bin/sh")))
            return {"session_id": session_id}, None
        if method == "read_terminal":
            session = TERMINALS[str(params["session_id"])]
            return {"alive": session.alive}, session.read(float(params.get("timeout_seconds", 15)))
        if method == "write_terminal":
            session = TERMINALS[str(params["session_id"])]
            data = self._read_payload(int(params["payload_bytes"]))
            session.write(data)
            return {"written": len(data)}, None
        if method == "resize_terminal":
            TERMINALS[str(params["session_id"])].resize(int(params["columns"]), int(params["rows"]))
            return {"resized": True}, None
        if method == "close_terminal":
            session = TERMINALS.pop(str(params["session_id"]), None)
            if session is not None:
                session.close()
            return {"closed": session is not None}, None
        if method == "shutdown":
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0)), daemon=True).start()
            return {"shutting_down": True}, None
        raise ValueError(f"unknown method: {method}")

    def _geometry(self) -> dict[str, int]:
        try:
            geometry = self.desktop.display.screen().root.get_geometry()
            return {"width": geometry.width, "height": geometry.height}
        except Exception:
            return {}

    def _exec(self, params: dict[str, Any]) -> dict[str, Any]:
        argv = [str(part) for part in params["argv"]]
        timeout = float(params.get("timeout_seconds", 120))
        started = time.time()
        try:
            completed = subprocess.run(
                argv, cwd=params.get("cwd") or None,
                input=(params.get("stdin") or "").encode() or None,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
            )
            return {
                "exit_code": completed.returncode,
                "stdout": completed.stdout.decode("utf-8", "replace"),
                "stderr": completed.stderr.decode("utf-8", "replace"),
                "duration_seconds": round(time.time() - started, 3),
                "timed_out": False,
            }
        except subprocess.TimeoutExpired as expired:
            return {
                "exit_code": None,
                "stdout": (expired.stdout or b"").decode("utf-8", "replace"),
                "stderr": (expired.stderr or b"").decode("utf-8", "replace"),
                "duration_seconds": round(time.time() - started, 3),
                "timed_out": True,
            }


def _clipboard_tool() -> list[str]:
    for candidate in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard"]):
        if shutil.which(candidate[0]):
            return candidate
    raise RuntimeError(
        "no clipboard tool in the image: install xclip (or xsel) so copy and paste "
        "between the agent and the desktop have somewhere to happen"
    )


def clipboard_get() -> str:
    """The desktop's clipboard text, as a person would paste it."""
    tool = _clipboard_tool()
    command = [*tool, "-o"] if tool[0] == "xclip" else [*tool, "--output"]
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    if completed.returncode != 0:
        return ""
    return completed.stdout.decode("utf-8", errors="replace")


def clipboard_set(text: str) -> None:
    """Put text on the desktop's clipboard, owned by a process that stays alive."""
    tool = _clipboard_tool()
    command = [*tool, "-i"] if tool[0] == "xclip" else [*tool, "--input"]
    # xclip forks a child to hold the selection and the parent exits; that child
    # inherits any pipe we leave open, so waiting on one blocks until the timeout
    # even though the write succeeded. Both streams go to devnull and the exit
    # status is the report.
    completed = subprocess.run(command, input=text.encode(), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
    if completed.returncode != 0:
        raise RuntimeError(f"clipboard write failed: {tool[0]} exited {completed.returncode}")


def _chromium_port() -> int:
    try:
        return int(os.environ.get("AIRA_CHROMIUM_PORT", "9222"))
    except ValueError:
        return 9222


class _CdpSocket:
    """A minimal RFC 6455 client, enough to speak Chrome DevTools Protocol.

    The container ships no websocket library, and adding one to the image for a
    single protocol would be a dependency an agent cannot see. DevTools' HTTP
    endpoints only list targets; every useful command (navigate, read the DOM,
    evaluate script) needs a websocket, so this is the smallest honest client:
    one text frame out, frames in until the reply with our id arrives.
    """

    def __init__(self, host: str, port: int, path: str, *, timeout: float = 20.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("devtools closed the connection during the handshake")
            header += chunk
        status = header.split(b"\r\n", 1)[0]
        if b"101" not in status:
            raise RuntimeError(f"devtools refused the websocket: {status.decode(errors='replace')}")

    def send_text(self, text: str) -> None:
        payload = text.encode()
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < (1 << 16):
            header.append(0x80 | 126)
            header += length.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += length.to_bytes(8, "big")
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload)))

    def _read_frame(self) -> tuple[int, bytes]:
        def read_exactly(count: int) -> bytes:
            data = b""
            while len(data) < count:
                chunk = self.sock.recv(count - len(data))
                if not chunk:
                    raise RuntimeError("devtools closed the connection")
                data += chunk
            return data

        first, second = read_exactly(2)
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = int.from_bytes(read_exactly(2), "big")
        elif length == 127:
            length = int.from_bytes(read_exactly(8), "big")
        if second & 0x80:
            mask = read_exactly(4)
            data = bytes(byte ^ mask[index % 4] for index, byte in enumerate(read_exactly(length)))
        else:
            data = read_exactly(length)
        return opcode, data

    def command(self, method: str, params: dict[str, Any] | None = None, *,
                message_id: int = 1, timeout: float = 20.0) -> dict[str, Any]:
        self.send_text(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        buffer = b""
        while time.time() < deadline:
            opcode, data = self._read_frame()
            if opcode == 0x8:
                raise RuntimeError("devtools closed the websocket")
            if opcode == 0x9:  # ping
                continue
            if opcode in (0x1, 0x0):
                buffer += data
                try:
                    message = json.loads(buffer.decode())
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if message.get("id") == message_id:
                    if "error" in message:
                        raise RuntimeError(f"devtools error: {message['error']}")
                    return message.get("result", {})
                buffer = b""
        raise TimeoutError(f"no reply from devtools for {method}")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def cdp_targets(port: int | None = None) -> list[dict[str, Any]]:
    """The debuggable pages Chromium is serving, from its HTTP endpoint."""
    import urllib.request
    target_port = port or _chromium_port()
    with urllib.request.urlopen(f"http://127.0.0.1:{target_port}/json/list", timeout=5) as response:
        return json.loads(response.read().decode())


def cdp_call(method: str, params: dict[str, Any] | None = None, *,
             target: str = "", port: int | None = None, timeout: float = 20.0) -> dict[str, Any]:
    """Run one DevTools command against a page, and return its result.

    ``target`` is a substring of a target's url or title; the first page matches.
    Everything the agent needs to work a browser with a document rather than a
    screenshot goes through here.
    """
    port = port or _chromium_port()
    pages = [entry for entry in cdp_targets(port) if entry.get("type") == "page"]
    if not pages:
        raise RuntimeError("chromium is not exposing a debuggable page")
    chosen = pages[0]
    if target:
        needle = target.lower()
        chosen = next(
            (entry for entry in pages
             if needle in str(entry.get("url", "")).lower() or needle in str(entry.get("title", "")).lower()),
            pages[0],
        )
    websocket_url = str(chosen.get("webSocketDebuggerUrl") or "")
    if not websocket_url.startswith("ws://"):
        raise RuntimeError("the page has no debugger websocket")
    path = websocket_url.split("ws://", 1)[1]
    host_and_port, _, route = path.partition("/")
    host, _, port_text = host_and_port.partition(":")
    client = _CdpSocket(host or "127.0.0.1", int(port_text or port), "/" + route, timeout=timeout)
    try:
        return client.command(method, params, timeout=timeout)
    finally:
        client.close()


def chromium_devtools(port: int | None = None) -> dict[str, Any]:
    """Report whether Chromium's DevTools endpoint is answering.

    The port comes from the entrypoint's environment, because a sandbox that
    shares the host's network stack gets one of its own rather than the default.
    """
    if port is None:
        port = _chromium_port()
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        return {"available": False, "error": str(exc)}


class ThreadedUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def _browser_sandbox_state() -> str:
    """What the entrypoint decided about Chromium's own sandbox, in its words."""
    try:
        with open("/run/aira/browser-sandbox", "r", encoding="utf-8") as handle:
            return handle.read().strip() or "unknown"
    except OSError:
        return "unknown"


def _claim_socket_path(path: str) -> None:
    """Take the socket path, or refuse it out loud.

    The channel directory is sticky-writable so the desktop's own unprivileged
    user can bind in it. That means another local user can leave something at
    this exact path first, and in a sticky directory only its owner can remove
    it: binding would then fail with a bare PermissionError, or, worse, quietly
    serve on a path someone else prepared. Only our own stale socket may be
    replaced.
    """
    if os.path.islink(path):
        raise SystemExit(f"[desktopd] refusing to bind {path}: it is a symlink")
    if not os.path.lexists(path):
        return
    info = os.lstat(path)
    if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
        os.unlink(path)
        return
    raise SystemExit(
        f"[desktopd] refusing to bind {path}: it already exists and is not our socket "
        f"(uid {info.st_uid}, mode {oct(info.st_mode & 0o777)})"
    )


def _check_socket_owner(path: str) -> None:
    """After binding, the socket must be the one this process just made."""
    info = os.lstat(path)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise SystemExit(
            f"[desktopd] {path} is not the socket this process bound "
            f"(uid {info.st_uid}, mode {oct(info.st_mode & 0o777)})"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", default="/run/aira/desktop.sock")
    parser.add_argument("--display", default=os.environ.get("DISPLAY", ":99"))
    args = parser.parse_args()

    desktop = Desktop(args.display)
    handler = type("BoundHandler", (DesktopHandler,), {"desktop": desktop})

    directory = os.path.dirname(args.socket) or "."
    os.makedirs(directory, exist_ok=True)
    _claim_socket_path(args.socket)
    server = ThreadedUnixServer(args.socket, handler)
    # The host side connects as a different uid than the desktop runs as, and a
    # unix socket needs write permission to connect: 0660 locked the host out
    # with "Permission denied" while the desktop sat there listening. The
    # directory is already sticky-writable for the same reason, so the channel
    # is only as private as that directory, and this says so rather than
    # pretending the socket mode is a boundary.
    os.chmod(args.socket, 0o666)
    _check_socket_owner(args.socket)
    print(f"[desktopd] listening on {args.socket} display={args.display}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
