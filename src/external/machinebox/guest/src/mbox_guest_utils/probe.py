"""Minimal module-availability probe used by the portable guest installer."""

from __future__ import annotations

import argparse
import importlib
import re
import sys
from collections.abc import Sequence

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for one safe import check."""
    parser = argparse.ArgumentParser(description="Check whether a Python module can be imported.")
    parser.add_argument("module", help="dotted Python module name")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Return zero only when the requested safe module imports successfully."""
    module = build_parser().parse_args(arguments).module
    if not _NAME.fullmatch(module):
        print("Invalid module name.", file=sys.stderr)
        return 2
    try:
        importlib.import_module(module)
    except Exception as exc:  # Import errors from optional GUI dependencies are an unavailable module.
        print(f"{module} is unavailable: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
