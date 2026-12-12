"""A bot with its own memory is walled off from the Aira the user chats with.

The bot is the same Aira behind another door, so by default it reads and writes
the same memory. Independent memory is the other setting, and it is only worth
anything if the wall holds both ways: the bot never sees the user's chats or
notes, and the user's Aira never sees what the bot was told.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

MICRO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MICRO / "desktop-store" / "src"))
sys.path.insert(0, str(MICRO / "global-memory" / "src"))

from desktop_store import DesktopStore  # noqa: E402
from global_memory import GlobalMemory, MemoryScopeError  # noqa: E402


@pytest.fixture()
def memory(tmp_path: Path) -> GlobalMemory:
    return GlobalMemory(DesktopStore(tmp_path / "aira.sqlite3"))


def _paths(entries) -> list[str]:
    paths: list[str] = []
    for entry in entries:
        if entry.kind != "directory":
            paths.append(entry.path)
        paths.extend(_paths(entry.children))
    return paths


def test_a_bot_note_stays_out_of_the_users_memory(memory: GlobalMemory) -> None:
    memory.capture("/profile/food", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.capture(
        "/bots/bot-1/notes/diet",
        memory.bot_scope("bot-1"),
        "note",
        "the bot was told about coriander too",
        consent_state="approved",
    )

    # The user's Aira searches everything it owns, and the bot's note is not in it.
    assert [item.path for item in memory.recall("coriander")] == ["/profile/food"]
    # The tree the memory panel renders leaves the bot out entirely.
    assert _paths(memory.tree()) == ["/profile/food"]


def test_a_bot_reads_only_its_own_memory(memory: GlobalMemory) -> None:
    memory.capture("/profile/food", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.capture(
        "/bots/bot-1/notes/diet",
        memory.bot_scope("bot-1"),
        "note",
        "the bot was told about coriander too",
        consent_state="approved",
    )

    assert [item.path for item in memory.recall("coriander", scopes=[memory.bot_scope("bot-1")])] == [
        "/bots/bot-1/notes/diet"
    ]
    assert _paths(memory.bot_tree("bot-1")) == ["/bots/bot-1/notes/diet"]


def test_two_bots_do_not_read_each_other(memory: GlobalMemory) -> None:
    memory.capture("/bots/bot-1/notes/a", memory.bot_scope("bot-1"), "note", "one bot's secret", consent_state="approved")
    memory.capture("/bots/bot-2/notes/b", memory.bot_scope("bot-2"), "note", "another bot's secret", consent_state="approved")

    assert [item.path for item in memory.recall("secret", scopes=[memory.bot_scope("bot-2")])] == ["/bots/bot-2/notes/b"]
    assert _paths(memory.bot_tree("bot-1")) == ["/bots/bot-1/notes/a"]


def test_a_bot_cannot_capture_outside_its_own_root(memory: GlobalMemory) -> None:
    with pytest.raises(MemoryScopeError):
        memory.capture("/profile/food", memory.bot_scope("bot-1"), "note", "written past the wall")


def test_a_bot_scope_needs_a_real_identifier(memory: GlobalMemory) -> None:
    with pytest.raises(MemoryScopeError):
        memory.bot_scope("../profile")
