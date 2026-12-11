#!/usr/bin/env python3
"""The host clipboard, exercised without a display or a real clipboard tool.

``host_clipboard`` is the only path by which a copy made in the sandbox reaches
the person's own desktop, and it is the one part of that path a CI machine can
check: the tools it drives (wl-paste, xclip, xsel) are ordinary programs, so a
fake one on PATH is enough to prove the module reads, writes, refuses what it
should refuse, and says why when there is no clipboard to reach at all.

    python3 src/bridge/tests/check_host_clipboard.py
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import host_clipboard  # noqa: E402

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def fake_tool(directory: Path, name: str, *, store: Path, fail: bool = False) -> None:
    """A clipboard tool that keeps its clipboard in a file.

    argv shape follows the real ones: ``-o`` / ``--output`` reads, ``-i`` /
    ``--input`` writes, anything else exits non-zero the way a tool does when it
    cannot reach a display.
    """
    path = directory / name
    path.write_text(
        f"""#!{sys.executable}
import pathlib, sys
store = pathlib.Path({str(store)!r})
args = sys.argv[1:]
if {fail!r}:
    sys.stderr.write("{name}: can't open display\\n")
    sys.exit(1)
if args and args[-1] in ("-o", "--output"):
    sys.stdout.write(store.read_text() if store.is_file() else "")
    sys.exit(0)
if args and args[-1] in ("-i", "--input"):
    store.write_text(sys.stdin.read())
    sys.exit(0)
sys.stderr.write("{name}: bad arguments\\n")
sys.exit(2)
"""
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


with tempfile.TemporaryDirectory() as workdir:
    root = Path(workdir)
    bin_dir = root / "bin"
    bin_dir.mkdir()
    store = root / "clipboard.txt"
    fake_tool(bin_dir, "xclip", store=store)

    saved_path = os.environ.get("PATH", "")
    saved_display = os.environ.pop("DISPLAY", None)
    saved_wayland = os.environ.pop("WAYLAND_DISPLAY", None)
    try:
        # No session at all: the tool is on PATH and still unreachable, and the
        # reason has to say that rather than blaming the tool.
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{saved_path}"
        report = host_clipboard.available()
        check("no display session reads as unavailable", report["available"] is False, str(report))
        check("the reason names the session, not the tool",
              "display session" in str(report["reason"]), str(report["reason"]))
        try:
            host_clipboard.read_text()
            check("reading without a session raises", False, "it returned instead")
        except host_clipboard.HostClipboardError as error:
            check("reading without a session raises", "display session" in str(error), str(error))

        # With an X session and a tool, both directions work.
        os.environ["DISPLAY"] = ":0"
        report = host_clipboard.available()
        check("an X session with xclip reads as available",
              report["available"] is True and report["backend"] == "xclip", str(report))

        tool = host_clipboard.write_text("hello from the sandbox")
        check("writing reports the tool that took it", tool == "xclip", tool)
        check("the text reached the clipboard", store.read_text() == "hello from the sandbox")
        text, source = host_clipboard.read_text()
        check("reading returns what was written", text == "hello from the sandbox", repr(text))
        check("reading reports the tool that produced it", source == "xclip", source)

        # A clipboard is not a file transfer: over the limit is refused with the
        # size, not truncated into something that pastes wrong.
        try:
            host_clipboard.write_text("x" * (host_clipboard.MAX_TEXT_BYTES + 1))
            check("an oversized write is refused", False, "it was accepted")
        except host_clipboard.HostClipboardError as error:
            check("an oversized write is refused", "over the" in str(error), str(error))

        # A tool that cannot reach the display must surface its own words.
        broken = root / "broken"
        broken.mkdir()
        fake_tool(broken, "xclip", store=store, fail=True)
        os.environ["PATH"] = f"{broken}{os.pathsep}{saved_path}"
        try:
            host_clipboard.read_text()
            check("a failing tool raises", False, "it returned instead")
        except host_clipboard.HostClipboardError as error:
            check("a failing tool raises", "can't open display" in str(error), str(error))

        # No tool at all on an X session: the error names what to install.
        os.environ["PATH"] = str(root / "empty")
        (root / "empty").mkdir()
        try:
            host_clipboard.read_text()
            check("a missing tool raises", False, "it returned instead")
        except host_clipboard.HostClipboardError as error:
            check("a missing tool names the package", "install one of" in str(error), str(error))
    finally:
        os.environ["PATH"] = saved_path
        if saved_display is not None:
            os.environ["DISPLAY"] = saved_display
        else:
            os.environ.pop("DISPLAY", None)
        if saved_wayland is not None:
            os.environ["WAYLAND_DISPLAY"] = saved_wayland

print()
if failures:
    print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
