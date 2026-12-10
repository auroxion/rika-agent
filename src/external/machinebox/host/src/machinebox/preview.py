"""Rate-bounded, change-aware previews for a running MachineBox display."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass

from .errors import DisplayError
from .models import Screenshot


@dataclass(frozen=True, slots=True)
class PreviewFrame:
    """One verified PNG frame suitable for a read-only remote work-surface preview."""

    sequence: int
    screenshot: Screenshot
    digest: str
    changed: bool

    @property
    def png_bytes(self) -> bytes:
        """Return the captured PNG without exposing the VM display transport."""
        return self.screenshot.png_bytes

    @property
    def width(self) -> int:
        return self.screenshot.width

    @property
    def height(self) -> int:
        return self.screenshot.height

    @property
    def captured_at(self) -> float:
        return self.screenshot.captured_at


class DisplayPreview:
    """Create bounded, de-duplicated read-only snapshots from one VM display.

    The caller owns scheduling. This object deliberately has no pointer or keyboard
    API: consumers such as desktop activity lenses can observe guest GUI work but
    cannot turn a preview channel into an unapproved input channel.
    """

    def __init__(
        self,
        capture: Callable[[], Screenshot],
        *,
        minimum_interval_seconds: float = 0.2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0.05 <= minimum_interval_seconds <= 60.0:
            raise ValueError("minimum_interval_seconds must be between 0.05 and 60 seconds")
        self._capture = capture
        self._minimum_interval_seconds = minimum_interval_seconds
        self._clock = clock
        self._last_capture_at: float | None = None
        self._last_digest: str | None = None
        self._sequence = 0

    @property
    def minimum_interval_seconds(self) -> float:
        return self._minimum_interval_seconds

    def capture(self, *, include_unchanged: bool = False) -> PreviewFrame | None:
        """Capture one PNG frame or return ``None`` when the frame is unchanged.

        Calls made faster than the configured interval are rejected explicitly. This
        prevents a GUI observer from accidentally creating an unbounded QMP capture
        loop or a high-bandwidth desktop stream.
        """
        now = self._clock()
        if self._last_capture_at is not None:
            elapsed = now - self._last_capture_at
            remaining = self._minimum_interval_seconds - elapsed
            if remaining > 1e-9:
                raise DisplayError(
                    f"Display preview is rate limited; wait at least {remaining:.3f} seconds."
                )
        screenshot = self._capture()
        if not isinstance(screenshot, Screenshot) or not screenshot.png_bytes:
            raise DisplayError("Display capture did not return a non-empty PNG screenshot.")
        digest = hashlib.sha256(screenshot.png_bytes).hexdigest()
        changed = digest != self._last_digest
        self._last_capture_at = now
        if not changed and not include_unchanged:
            return None
        self._last_digest = digest
        self._sequence += 1
        return PreviewFrame(self._sequence, screenshot, digest, changed)
