"""Read the X11 readiness state published by mbox-guest-sessiond."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def read_state(path: Path) -> dict[str, Any]:
    """Read and validate the state JSON emitted by the guest session service."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Guest session state file does not exist: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read guest session state: {exc}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("x11_ready"), bool):
        raise RuntimeError(f"Guest session state is malformed: {path}")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Build the status command parser."""
    parser = argparse.ArgumentParser(
        prog="mbox-guest-status",
        description="Read the X11 readiness state published by mbox-guest-sessiond.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=Path("/run/mbox-guest-utils/session.json"),
        help="JSON state file published by mbox-guest-sessiond",
    )
    parser.add_argument("--wait", type=float, default=0.0, help="seconds to wait for X11 readiness")
    parser.add_argument("--json", action="store_true", help="emit the complete JSON status")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Print state and return success only when the X11 agent session is ready."""
    args = build_parser().parse_args(arguments)
    if args.wait < 0:
        raise SystemExit("--wait must not be negative")
    deadline = time.monotonic() + args.wait
    while True:
        try:
            state = read_state(args.state_file)
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                print(f"mbox-guest-status: {exc}", file=sys.stderr)
                return 2
            time.sleep(0.5)
            continue
        if args.json:
            print(json.dumps(state, indent=2, sort_keys=True))
        else:
            detail = state.get("detail", "")
            print(f"x11_ready={state['x11_ready']} display={state.get('display', '')} detail={detail}")
        if state["x11_ready"]:
            return 0
        if time.monotonic() >= deadline:
            return 1
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
