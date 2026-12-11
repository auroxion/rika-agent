"""The bridge has to say why it did not start, not only that it did not.

The runtime is built while ``aira_backend`` is imported, before uvicorn listens,
so a data directory it cannot use kills the process. With the child's output
discarded that reached the user as "connection refused", which is true and
useless. These tests pin the message that replaces it.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]


def _import_bridge(data_dir: Path) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "AIRA_DATA_DIR": str(data_dir), "PYTHONUNBUFFERED": "1"}
    return subprocess.run(
        [sys.executable, "-c", "import aira_backend"],
        cwd=BRIDGE_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_a_database_it_cannot_open_names_the_file_and_the_way_out(tmp_path: Path) -> None:
    data_dir = tmp_path / "bridge-data"
    data_dir.mkdir()
    database = data_dir / "aira.sqlite3"
    database.write_bytes(b"this is not a database")

    completed = _import_bridge(data_dir)

    assert completed.returncode != 0, "a bridge with an unusable database must not pretend to run"
    output = completed.stdout + completed.stderr
    assert "the local data directory could not be opened" in output, output
    assert str(data_dir) in output, output
    assert f"mv '{database}' '{database}.broken'" in output, output
    # The original failure stays in the output: whoever reads the log wants both.
    assert "DatabaseError" in output or "not a database" in output, output
    # And the shell reads this rather than the tail of a traceback.
    reported = (data_dir / "bridge.startup-error").read_text(encoding="utf-8")
    assert "the local data directory could not be opened" in reported, reported
    assert f"mv '{database}' '{database}.broken'" in reported, reported


def test_a_fresh_data_directory_still_starts(tmp_path: Path) -> None:
    completed = _import_bridge(tmp_path / "fresh")

    assert completed.returncode == 0, completed.stdout + completed.stderr
