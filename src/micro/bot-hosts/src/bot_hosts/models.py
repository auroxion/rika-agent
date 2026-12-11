"""Immutable public records for Aira's bot hosts.

A bot host is the transport half of a bot: it owns one chat-app connection and
turns updates into Aira conversation turns. It never holds a raw token. The
record keeps only a credential reference, the same boundary the provider
profiles use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

TELEGRAM_POLLING = "telegram-polling"
SUPPORTED_TRANSPORTS = (TELEGRAM_POLLING,)

#: Telegram usernames are 5-32 characters and always end in "bot".
USERNAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,30}[Bb][Oo][Tt]$")
#: BotFather tokens are "<digits>:<35-ish base64url characters>".
TOKEN_PATTERN = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,64}$")
#: Credential references are resolved by the bridge, never by this package.
REFERENCE_PREFIXES = ("keyring://", "env://", "secret://")

_BOT_TOKEN_IN_TEXT = re.compile(r"\b\d{5,15}:[A-Za-z0-9_-]{30,64}\b")
_API_KEY_IN_TEXT = re.compile(r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abps]-[A-Za-z0-9-]{10,})\b")


class BotValidationError(ValueError):
    """A bot record, token or setting failed validation."""


@dataclass(frozen=True, slots=True)
class BotRecord:
    """One configured bot and everything needed to host it.

    ``owner_ids`` is the Telegram-side allow list. An empty list is not "allow
    everyone": the host answers strangers with their own numeric id and runs no
    agent work until an owner id is saved.
    """

    bot_id: str
    name: str
    username: str
    token_reference: str
    transport: str = TELEGRAM_POLLING
    agent_name: str = "Aira"
    instruction: str = ""
    skill_ids: tuple[str, ...] = ()
    owner_ids: tuple[int, ...] = ()
    enabled: bool = True
    #: "addressed" answers a group only when the bot is named, replied to or
    #: commanded; "every-message" follows the whole group.
    group_reply_mode: str = "addressed"
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def with_updates(self, **changes: Any) -> "BotRecord":
        """Return a copy with validated changes applied."""
        return replace(self, **changes)


@dataclass(frozen=True, slots=True)
class BotLogEntry:
    """One recorded inbound update or outbound message for a bot console."""

    log_id: str
    bot_id: str
    direction: str
    method: str
    payload: dict[str, Any]
    at: datetime


@dataclass(frozen=True, slots=True)
class BotStatus:
    """Live state of one host, as reported to the app."""

    bot_id: str
    state: str = "stopped"
    detail: str = ""
    started_at: datetime | None = None
    last_update_at: datetime | None = None
    last_error: str = ""
    active_runs: int = 0
    messages_in: int = 0
    messages_out: int = 0

    def as_payload(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "detail": self.detail,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_update_at": self.last_update_at.isoformat() if self.last_update_at else None,
            "last_error": self.last_error,
            "active_runs": self.active_runs,
            "messages_in": self.messages_in,
            "messages_out": self.messages_out,
        }


def validate_bot_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise BotValidationError("bot id must be 1-128 normalized identifier characters")
    return value


def normalize_username(value: str) -> str:
    """Accept "@name" or "name" and return the bare username Telegram stores."""
    username = (value or "").strip().lstrip("@")
    if not USERNAME_PATTERN.fullmatch(username):
        raise BotValidationError("Telegram bot usernames are 5-32 characters and end in 'bot'")
    return username


def validate_name(value: str) -> str:
    name = (value or "").strip()
    if not 2 <= len(name) <= 64:
        raise BotValidationError("bot name must be 2-64 characters")
    return name


def validate_agent_name(value: str) -> str:
    name = (value or "").strip() or "Aira"
    if len(name) > 32:
        raise BotValidationError("agent name must be at most 32 characters")
    return name


def validate_instruction(value: str) -> str:
    instruction = (value or "").strip()
    if len(instruction) > 4000:
        raise BotValidationError("bot instructions must be at most 4000 characters")
    return instruction


def normalize_owner_ids(values: Any) -> tuple[int, ...]:
    """Normalize the owner allow list; rejects anything that is not a user id."""
    if values in (None, ""):
        return ()
    items = values if isinstance(values, (list, tuple, set)) else str(values).replace(",", " ").split()
    owners: list[int] = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        if not text.isdigit():
            raise BotValidationError("owner ids are numeric Telegram user ids")
        owner = int(text)
        if owner <= 0 or owner > 10**15:
            raise BotValidationError("owner ids must be positive Telegram user ids")
        if owner not in owners:
            owners.append(owner)
    return tuple(owners)


def validate_token(value: str) -> str:
    token = (value or "").strip()
    if not TOKEN_PATTERN.fullmatch(token):
        raise BotValidationError("the token must look like the value BotFather gives you, 123456789:AA...")
    return token


def validate_reference(value: str) -> str:
    reference = (value or "").strip()
    if not reference.startswith(REFERENCE_PREFIXES) or len(reference) > 512:
        raise BotValidationError("a bot token must be stored as a keyring reference, never inline")
    return reference


def validate_transport(value: str) -> str:
    transport = (value or TELEGRAM_POLLING).strip().lower()
    if transport not in SUPPORTED_TRANSPORTS:
        raise BotValidationError(f"unsupported bot transport: {transport}")
    return transport


def mask_token(token: str) -> str:
    """Return a display hint that keeps the bot id and the last four characters."""
    bot_id, _, secret = (token or "").partition(":")
    if not secret:
        return "not set"
    return f"{bot_id[:4]}...:{secret[:2]}...{secret[-4:]}"


def redact_for_log(text: str, *, limit: int = 1000) -> str:
    """Redact token-shaped material before a message body is written to a log."""
    if not text:
        return ""
    redacted = _BOT_TOKEN_IN_TEXT.sub("<bot-token>", text)
    redacted = _API_KEY_IN_TEXT.sub("<secret>", redacted)
    return redacted[:limit]


def looks_like_owner(owner_ids: tuple[int, ...], sender_id: int | None) -> bool:
    return sender_id is not None and int(sender_id) in owner_ids
