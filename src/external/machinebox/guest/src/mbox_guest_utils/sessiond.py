"""Systemd-friendly readiness daemon for Machinebox guest X11 automation."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event

_RUNTIME_BASE = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")).expanduser()
_DEBUG_LOG_DEFAULT = _RUNTIME_BASE / "mbox-guest-utils" / "sessiond.log"
_DEBUG_LOG_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class SessionState:
    """Machine-readable status of the guest's configured X11 agent session."""

    user: str
    display: str
    xauthority: str
    x11_ready: bool
    observed_at: float
    detail: str


def is_x11_ready(
    display: str,
    xauthority: Path,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[bool, str]:
    """Check X11 access through ``xset`` without sending any desktop input."""
    if not xauthority.is_file():
        return False, f"Xauthority file is unavailable: {xauthority}"
    environment = os.environ.copy()
    environment["DISPLAY"] = display
    environment["XAUTHORITY"] = str(xauthority)
    try:
        completed = run(
            ["xset", "q"],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError:
        return False, "xset is not installed; install x11-xserver-utils."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"X11 readiness check failed: {exc}"
    if completed.returncode == 0:
        return True, "X11 display accepts the configured agent session."
    detail = completed.stderr.strip() or completed.stdout.strip() or "xset returned a non-zero exit code."
    return False, detail[-500:]


def make_state(user: str, display: str, xauthority: Path) -> SessionState:
    """Create one non-invasive observation of the configured X11 session."""
    ready, detail = is_x11_ready(display, xauthority)
    return SessionState(
        user=user,
        display=display,
        xauthority=str(xauthority),
        x11_ready=ready,
        observed_at=time.time(),
        detail=detail,
    )


def write_state(path: Path, state: SessionState) -> None:
    """Atomically replace the state file, avoiding partially-read JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(state), sort_keys=True, separators=(",", ":")) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".session-", delete=False
    ) as temporary:
        temporary.write(payload)
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def append_debug_log(path: Path, state: SessionState) -> None:
    """Append one bounded diagnostic event without making logging a service dependency."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        if path.exists() and path.stat().st_size >= _DEBUG_LOG_MAX_BYTES:
            rotated = path.with_name(f"{path.name}.1")
            rotated.unlink(missing_ok=True)
            path.replace(rotated)
        record = json.dumps(asdict(state), sort_keys=True, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(record + "\n")
        path.chmod(0o600)
    except OSError as exc:
        print(f"mbox-guest-sessiond: debug logging failed: {exc}", file=sys.stderr, flush=True)


def run_daemon(
    *,
    user: str,
    display: str,
    xauthority: Path,
    state_file: Path,
    interval_seconds: float,
    debug_log: Path | None = _DEBUG_LOG_DEFAULT,
    stop_event: Event | None = None,
) -> int:
    """Publish readiness until the service is stopped by systemd."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive.")
    event = stop_event or Event()
    while not event.is_set():
        state = make_state(user, display, xauthority)
        write_state(state_file, state)
        if debug_log is not None:
            append_debug_log(debug_log, state)
        print(
            f"mbox-guest-sessiond: x11_ready={state.x11_ready} display={display} detail={state.detail}",
            flush=True,
        )
        event.wait(interval_seconds)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the service command parser."""
    parser = argparse.ArgumentParser(
        prog="mbox-guest-sessiond",
        description="Publish X11 session readiness for Machinebox in-guest agents.",
    )
    parser.add_argument("--user", default="agent", help="desktop account being observed")
    parser.add_argument("--display", default=":0", help="X11 display to validate")
    parser.add_argument(
        "--xauthority", type=Path, default=Path("/home/agent/.Xauthority"), help="Xauthority file"
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=Path("/run/mbox-guest-utils/session.json"),
        help="JSON state file published for guest agents",
    )
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between checks")
    parser.add_argument(
        "--debug-log",
        type=Path,
        default=_DEBUG_LOG_DEFAULT,
        help="diagnostic log path (default: %(default)s; rotated at 1 MiB)",
    )
    parser.add_argument(
        "--no-debug",
        dest="debug_log",
        action="store_const",
        const=None,
        help="disable file diagnostics",
    )
    parser.add_argument("--once", action="store_true", help="write one observation and exit")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the service foreground process for systemd supervision."""
    args = build_parser().parse_args(arguments)
    if args.interval <= 0:
        raise SystemExit("--interval must be positive")
    if args.once:
        state = make_state(args.user, args.display, args.xauthority)
        write_state(args.state_file, state)
        if args.debug_log is not None:
            append_debug_log(args.debug_log, state)
        print(json.dumps(asdict(state), sort_keys=True))
        return 0 if state.x11_ready else 1
    stop_event = Event()

    def request_stop(signum: int, frame: object) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    return run_daemon(
        user=args.user,
        display=args.display,
        xauthority=args.xauthority,
        state_file=args.state_file,
        interval_seconds=args.interval,
        debug_log=args.debug_log,
        stop_event=stop_event,
    )


if __name__ == "__main__":
    sys.exit(main())
