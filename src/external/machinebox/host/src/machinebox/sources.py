"""Display capture sources shared by VM and container-backed workspaces."""
from __future__ import annotations

import subprocess
import selectors
import time
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from .errors import DisplayError
from .models import Screenshot

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@runtime_checkable
class DisplaySource(Protocol):
    """Read-only source capable of producing a validated PNG screenshot."""

    def capture(self) -> Screenshot: ...


class CallableDisplaySource:
    """Adapt an existing capture callable to the DisplaySource contract."""

    def __init__(self, capture):
        if not callable(capture):
            raise TypeError("capture must be callable")
        self._capture = capture

    def capture(self) -> Screenshot:
        result = self._capture()
        if not isinstance(result, Screenshot) or not result.png_bytes.startswith(_PNG_SIGNATURE):
            raise DisplayError("Display source did not return a valid PNG screenshot.")
        return result


class CommandPngDisplaySource:
    """Capture a PNG emitted by a fixed command, without invoking a shell.

    This is a low-level adapter for container integrations (for example, a helper
    running inside a container). The caller must provide a trusted executable and
    fixed argument vector; user-controlled command strings are deliberately rejected.
    """

    def __init__(
        self,
        argv: Sequence[str | Path],
        *,
        timeout_seconds: float = 15.0,
        max_output_bytes: int = 16 * 1024 * 1024,
    ) -> None:
        args = tuple(str(part) for part in argv)
        if not args or any(not part or "\x00" in part for part in args):
            raise ValueError("argv must contain non-empty arguments")
        if not 0.1 <= timeout_seconds <= 60.0:
            raise ValueError("timeout_seconds must be between 0.1 and 60 seconds")
        if not 1024 <= max_output_bytes <= 64 * 1024 * 1024:
            raise ValueError("max_output_bytes must be between 1 KiB and 64 MiB")
        self.argv = args
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes

    def capture(self) -> Screenshot:
        process = None
        stdout = bytearray()
        stderr = bytearray()
        try:
            process = subprocess.Popen(
                self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, shell=False, close_fds=True,
            )
            assert process.stdout is not None and process.stderr is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, "stdout")
                selector.register(process.stderr, selectors.EVENT_READ, "stderr")
                deadline = time.monotonic() + self.timeout_seconds
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("capture command timed out")
                    for key, _ in selector.select(remaining):
                        chunk = key.fileobj.read1(65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                            continue
                        if key.data == "stdout":
                            stdout.extend(chunk)
                            if len(stdout) > self.max_output_bytes:
                                raise DisplayError("Display capture exceeded the configured output limit.")
                        elif len(stderr) < 2048:
                            stderr.extend(chunk[: 2048 - len(stderr)])
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("capture command timed out")
                return_code = process.wait(timeout=remaining)
        except (OSError, subprocess.TimeoutExpired, TimeoutError) as exc:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            raise DisplayError(f"Display capture command failed: {exc}") from exc
        except BaseException:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            raise
        detail = stderr.decode("utf-8", errors="replace").strip()
        if return_code != 0:
            raise DisplayError(f"Display capture command exited {return_code}: {detail}")
        png = bytes(stdout)
        if len(png) < 24 or not png.startswith(_PNG_SIGNATURE) or png[12:16] != b"IHDR":
            raise DisplayError("Display capture command did not emit a valid PNG image.")
        width = int.from_bytes(png[16:20], "big")
        height = int.from_bytes(png[20:24], "big")
        if not (1 <= width <= 16384 and 1 <= height <= 16384):
            raise DisplayError("Display capture PNG dimensions are invalid.")
        return Screenshot(png_bytes=png, width=width, height=height, captured_at=time.time())
