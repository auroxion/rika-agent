import pytest
from unittest.mock import MagicMock
from telegram.ext import ApplicationHandlerStop

from src.bot.app import _auth_gate


def _update(uid):
    u = MagicMock()
    u.effective_user.id = uid
    u.effective_user.username = "x"
    return u


async def test_no_owner_fails_closed(monkeypatch):
    monkeypatch.delenv("OWNER_USER_ID", raising=False)
    monkeypatch.delenv("RIKA_ALLOW_OPEN", raising=False)
    with pytest.raises(ApplicationHandlerStop):
        await _auth_gate(_update(1), MagicMock())


async def test_open_mode_needs_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("OWNER_USER_ID", raising=False)
    monkeypatch.setenv("RIKA_ALLOW_OPEN", "1")
    assert await _auth_gate(_update(1), MagicMock()) is None


async def test_owner_allowed_stranger_rejected(monkeypatch):
    monkeypatch.setenv("OWNER_USER_ID", "42")
    assert await _auth_gate(_update(42), MagicMock()) is None
    with pytest.raises(ApplicationHandlerStop):
        await _auth_gate(_update(7), MagicMock())
