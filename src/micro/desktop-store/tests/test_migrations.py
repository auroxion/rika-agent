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


def test_processes_opening_one_fresh_database_at_once_all_succeed(tmp_path: Path) -> None:
    """Two builds racing to migrate the same fresh file must both come up.

    The version is read outside any write transaction, so without the migration
    lock both processes run the same steps and the loser dies on a duplicate
    column it never expected.
    """
    import os
    import subprocess
    import sys as _sys

    database = tmp_path / "aira.sqlite3"
    script = (
        "import sys; sys.path.insert(0, %r)\n"
        "from desktop_store.store import DesktopStore\n"
        "store = DesktopStore(%r)\n"
        "store.set_setting('general.setup_complete', True)\n"
        "print('ok')\n" % (str(STORE_SRC), str(database))
    )
    environment = {**os.environ, "PYTHONPATH": str(STORE_SRC)}
    children = [
        subprocess.Popen(
            [_sys.executable, "-c", script],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    results = [(child.wait(timeout=120), child.stdout.read(), child.stderr.read()) for child in children]
    for code, out, err in results:
        assert code == 0, f"a concurrent open failed: {err[-800:]}"
        assert "ok" in out
    assert _version(database) == _SCHEMA_VERSION


def test_a_bot_answers_a_group_only_when_addressed_by_default(tmp_path: Path) -> None:
    store = DesktopStore(tmp_path / "aira.sqlite3")
    record = store.upsert_bot(
        "bot-one",
        name="Fixture bot",
        username="aira_fixture_bot",
        token_reference="env://AIRA_FIXTURE_BOT_TOKEN",
        owner_ids=(1,),
    )
    assert record.group_reply_mode == "addressed"
    assert store.get_bot("bot-one").group_reply_mode == "addressed"

    changed = store.upsert_bot(
        "bot-one",
        name="Fixture bot",
        username="aira_fixture_bot",
        token_reference="env://AIRA_FIXTURE_BOT_TOKEN",
        owner_ids=(1,),
        group_reply_mode="every-message",
    )
    assert changed.group_reply_mode == "every-message"
    assert store.get_bot("bot-one").group_reply_mode == "every-message"

    with pytest.raises(Exception):
        store.upsert_bot(
            "bot-one",
            name="Fixture bot",
            username="aira_fixture_bot",
            token_reference="env://AIRA_FIXTURE_BOT_TOKEN",
            group_reply_mode="sometimes",
        )
