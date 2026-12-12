"""The switch that gives a bot a memory of its own is stored, and survives a save.

A bot row is rewritten whole on every save, so a field that is not carried
through the update is a field that silently resets. Independent memory is the
setting that must not reset on its own: a bot that quietly starts reading the
user's chats again is the failure this column exists to prevent.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

STORE_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(STORE_SRC))

from desktop_store import DesktopStore, StoreValidationError  # noqa: E402


def _create(store: DesktopStore, **overrides) -> None:
    fields = {
        "name": "Notes",
        "username": "notesbot",
        "token_reference": "keyring://aira-desktop/bot-token-bot-1",
    }
    fields.update(overrides)
    store.upsert_bot("bot-1", **fields)


def test_a_new_bot_shares_memory_until_it_is_told_otherwise(tmp_path: Path) -> None:
    store = DesktopStore(tmp_path / "aira.sqlite3")
    _create(store)
    assert store.get_bot("bot-1").memory_mode == "shared"


def test_independent_memory_is_stored_and_kept_on_the_next_save(tmp_path: Path) -> None:
    store = DesktopStore(tmp_path / "aira.sqlite3")
    _create(store, memory_mode="independent")
    assert store.get_bot("bot-1").memory_mode == "independent"

    # A save that does not mention the mode is a save from a surface that has not
    # learned about it yet; it must not put the bot back on the shared memory.
    store.upsert_bot(
        "bot-1",
        name="Notes",
        username="notesbot",
        token_reference="keyring://aira-desktop/bot-token-bot-1",
        instruction="keep it short",
    )
    assert store.get_bot("bot-1").memory_mode == "independent"


def test_an_unknown_memory_mode_is_refused(tmp_path: Path) -> None:
    store = DesktopStore(tmp_path / "aira.sqlite3")
    with pytest.raises(StoreValidationError):
        _create(store, memory_mode="sealed")
