"""The real machine's clipboard: what the person running the app can paste.

The sandbox has a clipboard of its own inside the container. A copy made there
is a copy the user cannot paste into their editor, and a copy they make on their
own desktop never reaches the sandbox, so "copy and paste" between the agent and
the person only worked when both sides happened to be the same display. This is
the other end: it reads and writes the clipboard of the session the app runs in.

Deliberately not a Python X binding. The bridge ships without python-xlib, and a
missing wheel would take the whole clipboard with it, so this uses the command
line tools a Linux desktop already has or can install in one command. The order
follows the session: on Wayland the native tool, because the X one only sees
what XWayland bridges; otherwise X11. When no tool is present the error names the
package instead of returning an empty string that reads like an empty clipboard.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

#: A clipboard is not a file transfer. Anything larger than this is refused with
#: the size, rather than being silently truncated into something that pastes
#: wrong.
MAX_TEXT_BYTES = 1 << 20

#: Reading a clipboard is instant; a tool that hangs is a tool that is not going
#: to answer, and the agent should hear that instead of waiting on it.
TIMEOUT_SECONDS = 5.0


class HostClipboardError(RuntimeError):
    """No usable clipboard on this machine, or the tool refused."""


@dataclass(frozen=True)
class Backend:
    name: str
    read: tuple[str, ...]
    write: tuple[str, ...]
    package: str


def session() -> str:
    """Which display session this process is in, from the environment it got.

    A clipboard belongs to a session, so a machine with the tool installed but
    no DISPLAY to point it at has no clipboard to reach. xclip is happy to be
    found on PATH and then says "Can't open display: (null)" when asked, which
    reads as a clipboard failure rather than the environment fact it is.
    """
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "none"


def _candidates() -> list[Backend]:
    wayland = [
        Backend("wl-clipboard", ("wl-paste", "--no-newline"), ("wl-copy",), "wl-clipboard"),
    ]
    x11 = [
        Backend("xclip", ("xclip", "-selection", "clipboard", "-o"),
                ("xclip", "-selection", "clipboard", "-i"), "xclip"),
        Backend("xsel", ("xsel", "--clipboard", "--output"),
                ("xsel", "--clipboard", "--input"), "xsel"),
    ]
    current = session()
    if current == "wayland":
        # The native tool first: on Wayland the X one only sees what XWayland
        # bridges, and a copy from a native app is not in that.
        return wayland + x11
    if current == "x11":
        return x11 + wayland
    return []


def backend() -> Backend | None:
    """The first tool that is actually installed, in session order."""
    for candidate in _candidates():
        if shutil.which(candidate.read[0]) and shutil.which(candidate.write[0]):
            return candidate
    return None


def available() -> dict[str, object]:
    """What the app can say about the host clipboard without touching it."""
    current = session()
    found = backend()
    if current == "none":
        return {
            "available": False,
            "backend": None,
            "session": "none",
            "reason": ("this process has no display session (DISPLAY and WAYLAND_DISPLAY are "
                       "both unset), so there is no clipboard on the machine to reach"),
        }
    if found is None:
        wanted = ", ".join(sorted({candidate.package for candidate in _candidates()}))
        return {
            "available": False,
            "backend": None,
            "session": current,
            "reason": (f"no clipboard tool on this machine: install one of {wanted} "
                       f"so copy and paste between the sandbox and the desktop can happen"),
        }
    return {
        "available": True,
        "backend": found.name,
        "session": current,
        "reason": None,
    }


def read_text() -> tuple[str, str]:
    """The host clipboard's text, and the tool that produced it."""
    found = backend()
    if found is None:
        raise HostClipboardError(str(available()["reason"]))
    try:
        completed = subprocess.run(
            list(found.read), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as expired:
        raise HostClipboardError(
            f"{found.name} did not answer within {TIMEOUT_SECONDS:g}s reading the clipboard"
        ) from expired
    except OSError as error:
        raise HostClipboardError(f"{found.name} could not run: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise HostClipboardError(
            f"{found.name} exited {completed.returncode} reading the clipboard"
            + (f": {detail}" if detail else "")
        )
    if len(completed.stdout) > MAX_TEXT_BYTES:
        raise HostClipboardError(
            f"the host clipboard holds {len(completed.stdout)} bytes, over the "
            f"{MAX_TEXT_BYTES} byte limit for moving text between the two sides"
        )
    return completed.stdout.decode("utf-8", "replace"), found.name


def write_text(text: str) -> str:
    """Put text on the host clipboard, owned by a process that stays alive."""
    found = backend()
    if found is None:
        raise HostClipboardError(str(available()["reason"]))
    payload = text.encode("utf-8")
    if len(payload) > MAX_TEXT_BYTES:
        raise HostClipboardError(
            f"{len(payload)} bytes is over the {MAX_TEXT_BYTES} byte limit for the host clipboard"
        )
    try:
        # xclip and wl-copy both fork a child to hold the selection and exit in
        # the parent; that child inherits any pipe left open, so waiting on one
        # blocks until the timeout even though the write worked. Both streams go
        # to devnull and the exit status is the report.
        completed = subprocess.run(
            list(found.write), input=payload, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as expired:
        raise HostClipboardError(
            f"{found.name} did not answer within {TIMEOUT_SECONDS:g}s writing the clipboard"
        ) from expired
    except OSError as error:
        raise HostClipboardError(f"{found.name} could not run: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise HostClipboardError(
            f"{found.name} exited {completed.returncode} writing the clipboard"
            + (f": {detail}" if detail else "")
        )
    return found.name
