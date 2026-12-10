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
import json
import os
import pty
import shlex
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
    from Xlib import X, XK, display as xdisplay
    from Xlib.ext import xtest
except Exception:  # pragma: no cover - reported through ping()
    X = None  # type: ignore[assignment]
    XK = None  # type: ignore[assignment]
    xdisplay = None  # type: ignore[assignment]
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
            for character in text:
                keycode, shift = self._keycode(character)
                self._tap(keycode, shift)
                time.sleep(0.008)

    def press(self, combo: str) -> None:
        """Press a chord such as ``ctrl+t`` or ``Return``."""
        with self._lock:
            d = self.display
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

    def scroll(self, x: int, y: int, amount: int) -> None:
        button = 4 if amount > 0 else 5
        with self._lock:
            d = self.display
            xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y))
            for _ in range(abs(amount)):
                xtest.fake_input(d, X.ButtonPress, button)
                xtest.fake_input(d, X.ButtonRelease, button)
            d.sync()

    # -- observation ----------------------------------------------------
    def windows(self) -> list[dict[str, Any]]:
        with self._lock:
            d = self.display
            root = d.screen().root
            found: list[dict[str, Any]] = []
            for window in root.query_tree().children:
                try:
                    name = window.get_wm_name()
                    geometry = window.get_geometry()
                    attributes = window.get_attributes()
                except Exception:
                    continue
                if not name or attributes.map_state != X.IsViewable:
                    continue
                found.append({
                    "name": str(name),
                    "x": geometry.x, "y": geometry.y,
                    "width": geometry.width, "height": geometry.height,
                })
            return found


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
            return {
                "protocol": PROTOCOL_VERSION,
                "pid": os.getpid(),
                "display": desktop.display_name,
                "geometry": self._geometry(),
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
        if method == "scroll":
            desktop.scroll(int(params["x"]), int(params["y"]), int(params.get("amount", 3)))
            return {"scrolled": int(params.get("amount", 3))}, None
        if method == "windows":
            return {"windows": desktop.windows()}, None
        if method == "launch":
            argv = [str(part) for part in params["argv"]]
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


def chromium_devtools(port: int | None = None) -> dict[str, Any]:
    """Report whether Chromium's DevTools endpoint is answering.

    The port comes from the entrypoint's environment, because a sandbox that
    shares the host's network stack gets one of its own rather than the default.
    """
    if port is None:
        try:
            port = int(os.environ.get("AIRA_CHROMIUM_PORT", "9222"))
        except ValueError:
            port = 9222
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        return {"available": False, "error": str(exc)}


class ThreadedUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", default="/run/aira/desktop.sock")
    parser.add_argument("--display", default=os.environ.get("DISPLAY", ":99"))
    args = parser.parse_args()

    desktop = Desktop(args.display)
    handler = type("BoundHandler", (DesktopHandler,), {"desktop": desktop})

    directory = os.path.dirname(args.socket) or "."
    os.makedirs(directory, exist_ok=True)
    if os.path.exists(args.socket):
        os.unlink(args.socket)
    server = ThreadedUnixServer(args.socket, handler)
    os.chmod(args.socket, 0o660)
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
