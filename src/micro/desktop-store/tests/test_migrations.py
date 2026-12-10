"""A migration interrupted halfway must not stop the store from opening again.

A migration that commits its ``ALTER TABLE`` but never reaches its
``schema_migrations`` row leaves a database that has the column and not the
version. Before ``_add_column`` the next open died with
``duplicate column name`` and the store was bricked for good. These tests build
that exact state and require a clean open.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

STORE_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(STORE_SRC))

from desktop_store.store import _SCHEMA_VERSION, DesktopStore  # noqa: E402


def _version(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
    finally:
        connection.close()


def _columns(path: Path, table: str) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    finally:
        connection.close()


def test_a_fresh_store_migrates_to_the_current_version(tmp_path: Path) -> None:
    database = tmp_path / "aira.sqlite3"
    store = DesktopStore(database)
    assert _version(database) == _SCHEMA_VERSION
    assert {"project_id", "folder_id", "memory_scope", "prompt_id"} <= _columns(database, "conversations")
    assert "model" in _columns(database, "messages")
    store.close() if hasattr(store, "close") else None


@pytest.mark.parametrize("interrupted", [13, 14, 15])
def test_an_interrupted_migration_is_finished_on_the_next_open(tmp_path: Path, interrupted: int) -> None:
    database = tmp_path / "aira.sqlite3"
    DesktopStore(database)
    # The state a kill between ALTER and version row leaves behind: the columns
    # of the interrupted migration are there, its version row is not.
    connection = sqlite3.connect(database)
    try:
        connection.execute("DELETE FROM schema_migrations WHERE version >= ?", (interrupted,))
        connection.commit()
    finally:
        connection.close()

    reopened = DesktopStore(database)
    assert _version(database) == _SCHEMA_VERSION
    assert {"project_id", "folder_id", "memory_scope", "prompt_id"} <= _columns(database, "conversations")
    assert "model" in _columns(database, "messages")
    # The store is usable, not merely open.
    reopened.set_setting("general.setup_complete", True)
    assert reopened.get_setting("general.setup_complete") is not None
