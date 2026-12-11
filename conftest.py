"""Import path for the suites in this tree.

Every micro package keeps its code under `<package>/src`, and the tests import
the package by name. Rather than ask a contributor to export a PYTHONPATH that
lists two dozen directories, add them here: `pytest` and `check.py` both end up
with the same import path.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

for base in (ROOT / "src", ROOT / "src" / "micro", ROOT / "src" / "external"):
    for candidate in [base, *sorted(base.glob("*/src"))]:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
