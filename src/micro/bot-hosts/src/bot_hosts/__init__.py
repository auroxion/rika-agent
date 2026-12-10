"""Telegram bot hosts that run Aira's own conversation runtime.

A bot is a transport, not a second agent: one record, one long-polling host, and
every accepted message becomes a real Aira conversation turn through the
bridge's frame protocol. The package holds no Aira internals, so the bridge owns
the runtime and this package owns the chat-app side.
"""

from .host import BotHost, BotLogWriter, BotRunner
from .manager import BotHostManager, TokenResolver
from .models import (
    TELEGRAM_POLLING,
    BotLogEntry,
    BotRecord,
    BotStatus,
    BotValidationError,
    mask_token,
    normalize_owner_ids,
    normalize_username,
    redact_for_log,
    validate_agent_name,
    validate_bot_id,
    validate_instruction,
    validate_name,
    validate_reference,
    validate_token,
    validate_transport,
)
from .render import (
    MAX_MESSAGE_CHARS,
    WorkBubble,
    clamp_plain,
    escape_html,
    markdown_to_telegram_html,
    render_help,
    render_status,
    split_html,
)
from .sink import MessageSink, RecordingSink, TelegramSink, stop_keyboard
from .store import BotStore, InMemoryBotStore
from .telegram import TelegramBotApi, TelegramError, TelegramFile

__all__ = [
    "TELEGRAM_POLLING",
    "BotHost",
    "BotHostManager",
    "BotLogEntry",
    "BotLogWriter",
    "BotRecord",
    "BotRunner",
    "BotStatus",
    "BotStore",
    "BotValidationError",
    "InMemoryBotStore",
    "MAX_MESSAGE_CHARS",
    "MessageSink",
    "RecordingSink",
    "TelegramBotApi",
    "TelegramError",
    "TelegramFile",
    "TelegramSink",
    "TokenResolver",
    "WorkBubble",
    "clamp_plain",
    "escape_html",
    "markdown_to_telegram_html",
    "mask_token",
    "normalize_owner_ids",
    "normalize_username",
    "redact_for_log",
    "render_help",
    "render_status",
    "split_html",
    "stop_keyboard",
    "validate_agent_name",
    "validate_bot_id",
    "validate_instruction",
    "validate_name",
    "validate_reference",
    "validate_token",
    "validate_transport",
]
