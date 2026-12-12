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


def test_deleting_a_bot_marks_its_conversations_dead(tmp_path: Path) -> None:
    """A deleted bot's conversations stay, and say the bot is gone.

    The user keeps what was said, so the rows are not deleted or archived. They
    lose the bot that could answer in them, and the row is what the window and
    the bridge read to say so.
    """
    store = DesktopStore(tmp_path / 'aira.sqlite3')
    store.create_conversation('bot-bot-gone-9001', 'with the bot')
    store.create_conversation('bot-bot-gone-9002-42', 'a group member')
    store.create_conversation('chat-keep-me', 'a chat of my own')

    assert store.mark_bot_conversations_dead('bot-gone') == 2

    gone = store.get_conversation('bot-bot-gone-9001')
    assert gone is not None and gone.dead_bot_id == 'bot-gone'
    assert store.get_conversation('bot-bot-gone-9002-42').dead_bot_id == 'bot-gone'
    # The user's own chats are untouched, and marking twice changes nothing.
    assert store.get_conversation('chat-keep-me').dead_bot_id is None
    assert store.mark_bot_conversations_dead('bot-gone') == 0
