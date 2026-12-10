"""Display capture and input injection interfaces for a single VM."""

from __future__ import annotations

import binascii
import importlib
import struct
import time
import zlib
from pathlib import Path
from typing import Final

from .capabilities import detect_host_capabilities
from .diagnostics import ArtifactStore
from .errors import CapabilityError, DisplayError
from .models import Screenshot
from .qmp import JsonUnixClient


class QmpDisplay:
    """Capture QEMU guest frames using the VM's private QMP socket."""

    def __init__(self, qmp_socket_path: Path, artifacts: ArtifactStore) -> None:
        self._qmp = JsonUnixClient(qmp_socket_path)
        self._artifacts = artifacts

    def capture(self) -> Screenshot:
        """Capture the guest framebuffer and return a PNG screenshot."""
        ppm_path = self._artifacts.root / f"capture-{int(time.time() * 1000)}.ppm"
        try:
            self._qmp.execute("screendump", {"filename": str(ppm_path)})
            ppm = ppm_path.read_bytes()
            width, height, rgb = _parse_ppm(ppm)
            png = _encode_png_rgb(width, height, rgb)
            self._artifacts.write_bytes(ppm_path.with_suffix(".png").name, png)
            return Screenshot(png_bytes=png, width=width, height=height, captured_at=time.time())
        except Exception as exc:
            raise DisplayError(f"Could not capture QEMU display: {exc}") from exc
        finally:
            try:
                ppm_path.unlink()
            except FileNotFoundError:
                pass


class QmpInput:
    """Inject keyboard and absolute pointer events into a single QEMU VM."""

    _QCODE_MAP: Final[dict[str, str]] = {
        " ": "spc",
        "\n": "ret",
        "\t": "tab",
        "-": "minus",
        "=": "equal",
        "/": "slash",
        ".": "dot",
        ",": "comma",
        ";": "semicolon",
        "'": "apostrophe",
        "[": "bracket_left",
        "]": "bracket_right",
        "\\": "backslash",
        "`": "grave_accent",
    }

    def __init__(self, qmp_socket_path: Path, *, width: int, height: int) -> None:
        self._qmp = JsonUnixClient(qmp_socket_path)
        self.width = width
        self.height = height

    def click(self, x: int, y: int, *, button: str = "left") -> None:
        """Click within the configured guest display bounds using absolute coordinates."""
        self.move(x, y)
        if button not in {"left", "middle", "right"}:
            raise DisplayError("button must be 'left', 'middle', or 'right'.")
        events: list[dict[str, object]] = [
            {"type": "btn", "data": {"down": True, "button": button}},
            {"type": "btn", "data": {"down": False, "button": button}},
        ]
        self._send_events(events)

    def move(self, x: int, y: int) -> None:
        """Move the guest pointer to bounded absolute display coordinates."""
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise DisplayError(
                f"Pointer coordinates ({x}, {y}) are outside guest display {self.width}x{self.height}."
            )
        self._send_events(
            [
                {"type": "abs", "data": {"axis": "x", "value": x}},
                {"type": "abs", "data": {"axis": "y", "value": y}},
            ]
        )

    def press(self, key: str, *, hold_time_milliseconds: int = 30) -> None:
        """Send one QEMU qcode key press to the VM."""
        qcode = self._to_qcode(key)
        try:
            self._qmp.execute(
                "send-key",
                {
                    "keys": [{"type": "qcode", "data": qcode}],
                    "hold-time": hold_time_milliseconds,
                },
            )
        except Exception as exc:
            raise DisplayError(f"Could not send guest key {key!r}: {exc}") from exc

    def type_text(self, text: str, *, interval_seconds: float = 0.03) -> None:
        """Type a constrained ASCII string through guest QMP key events."""
        if interval_seconds < 0:
            raise DisplayError("interval_seconds must be non-negative.")
        for char in text:
            if char.isupper():
                self._press_shifted(char.lower())
            else:
                self.press(char)
            if interval_seconds:
                time.sleep(interval_seconds)

    def _press_shifted(self, lower_key: str) -> None:
        try:
            self._qmp.execute(
                "send-key",
                {
                    "keys": [
                        {"type": "qcode", "data": "shift"},
                        {"type": "qcode", "data": self._to_qcode(lower_key)},
                    ],
                    "hold-time": 30,
                },
            )
        except Exception as exc:
            raise DisplayError(f"Could not send shifted guest key {lower_key!r}: {exc}") from exc

    def _send_events(self, events: list[dict[str, object]]) -> None:
        try:
            self._qmp.execute("input-send-event", {"events": events})
        except Exception as exc:
            raise DisplayError(f"Could not send guest pointer input: {exc}") from exc

    def _to_qcode(self, key: str) -> str:
        normalized = key.lower()
        if len(normalized) == 1 and normalized.isalnum():
            return normalized
        named = {
            "enter": "ret",
            "return": "ret",
            "escape": "esc",
            "esc": "esc",
            "backspace": "backspace",
            "delete": "delete",
            "home": "home",
            "end": "end",
            "pageup": "pgup",
            "pagedown": "pgdn",
            "up": "up",
            "down": "down",
            "left": "left",
            "right": "right",
        }
        if normalized in named:
            return named[normalized]
        if normalized in self._QCODE_MAP:
            return self._QCODE_MAP[normalized]
        raise DisplayError(
            f"Unsupported text key {key!r}. Use press() with a documented QEMU qcode for non-ASCII keys."
        )


class X11HostInput:
    """Optional host-wide PyAutoGUI adapter for visible X11-only workflows.

    This adapter is intentionally separate from :class:`QmpInput`: it controls
    the host pointer and keyboard, not a VM-private input endpoint.
    """

    def __init__(self) -> None:
        capabilities = detect_host_capabilities()
        if not capabilities.x11_available or not capabilities.pyautogui_available:
            raise CapabilityError(
                "X11 host input requires DISPLAY, no Wayland session, and the optional 'x11' dependency."
            )
        self._pyautogui = importlib.import_module("pyautogui")

    def click(self, x: int, y: int, *, button: str = "left") -> None:
        """Click the visible host desktop. This is not VM-scoped."""
        self._pyautogui.click(x=x, y=y, button=button)

    def type_text(self, text: str, *, interval_seconds: float = 0.03) -> None:
        """Type on the visible host desktop. This is not VM-scoped."""
        self._pyautogui.write(text, interval=interval_seconds)

    def press(self, key: str) -> None:
        """Press one key on the visible host desktop. This is not VM-scoped."""
        self._pyautogui.press(key)


def _parse_ppm(data: bytes) -> tuple[int, int, bytes]:
    """Parse a QEMU P6 PPM screenshot without third-party imaging libraries."""
    if not data.startswith(b"P6"):
        raise DisplayError("QEMU screendump did not return a binary P6 PPM image.")
    tokens: list[bytes] = []
    position = 2
    while len(tokens) < 3:
        while position < len(data) and data[position : position + 1].isspace():
            position += 1
        if position < len(data) and data[position : position + 1] == b"#":
            newline = data.find(b"\n", position)
            if newline == -1:
                raise DisplayError("Malformed PPM comment.")
            position = newline + 1
            continue
        end = position
        while end < len(data) and not data[end : end + 1].isspace():
            end += 1
        if end == position:
            raise DisplayError("Malformed PPM header.")
        tokens.append(data[position:end])
        position = end
    while position < len(data) and data[position : position + 1].isspace():
        position += 1
    try:
        width, height, maximum = (int(token) for token in tokens)
    except ValueError as exc:
        raise DisplayError("PPM header dimensions are invalid.") from exc
    if width <= 0 or height <= 0 or maximum != 255:
        raise DisplayError("Only positive 8-bit P6 PPM images are supported.")
    rgb = data[position:]
    if len(rgb) != width * height * 3:
        raise DisplayError("PPM pixel data length does not match its dimensions.")
    return width, height, rgb


def _encode_png_rgb(width: int, height: int, rgb: bytes) -> bytes:
    """Encode RGB pixels as a standards-compliant PNG with no extra dependency."""
    scanlines = b"".join(
        b"\x00" + rgb[row * width * 3 : (row + 1) * width * 3] for row in range(height)
    )

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)
        )

    return b"\x89PNG\r\n\x1a\n" + b"".join(
        [
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(scanlines, level=6)),
            chunk(b"IEND", b""),
        ]
    )
