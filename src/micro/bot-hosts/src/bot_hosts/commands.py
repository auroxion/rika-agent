"""The bot's own command layer.

Aira's slash commands (``/model``, ``/plan``, ``/skills``, ``/compact`` and the
rest) are handled by the bridge's command router and reach the bot for free.
This module covers the commands that belong to the chat-app side: the ones rika
answered itself on Telegram, mapped onto Aira's own model of the world rather
than copied verbatim. Anything rika offered that Aira does not need is listed in
``RETIRED_COMMANDS`` with the reason, so the bot answers with the Aira
equivalent instead of pretending the command never existed.
"""

from __future__ import annotations

from dataclasses import dataclass

from .render import escape_html

CONFIRM_PREFIX = "cmd"
MAX_LIST_ITEMS = 20


@dataclass(frozen=True)
class BotCommand:
    """One command the bot answers itself."""

    name: str
    arguments: str
    description: str
    destructive: bool = False


BOT_COMMANDS: tuple[BotCommand, ...] = (
    BotCommand("start", "", "Say hello and show every command"),
    BotCommand("help", "", "Show every command"),
    BotCommand("status", "", "Bot, model, run and message status"),
    BotCommand("whoami", "", "Show your Telegram user id"),
    BotCommand("stop", "", "Stop the running task"),
    BotCommand("providers", "", "List the models this bot can use"),
    BotCommand("memory", "", "Show what the bot remembers"),
    BotCommand("remember", "<text>", "Keep a note in Aira's memory"),
    BotCommand("forget", "<number>", "Archive one memory entry", destructive=True),
    BotCommand("files", "", "List the files in this chat's workspace"),
    BotCommand("cleanworkspace", "", "Delete this chat's workspace files", destructive=True),
    BotCommand("history", "[count]", "Show recent traffic for this chat"),
    BotCommand("delete", "", "Delete this conversation and its history", destructive=True),
    BotCommand("admins", "", "Who runs this group, and how many members it has"),
    BotCommand("whois", "<user id>", "Show one person's role in this group"),
    BotCommand("leave", "", "Leave this group", destructive=True),
)

#: Commands rika answered that Aira deliberately does not, and why.
RETIRED_COMMANDS: dict[str, str] = {
    "reload": "Aira reads its settings on every run, so there is nothing to reload.",
    "addkey": (
        "Provider keys are stored in your operating-system keyring from the Aira app. "
        "Pasting one here would put it in Telegram's servers and in this bot's log."
    ),
    "pinmemory": "Use /remember: it writes an approved memory entry instead of a pinned note.",
    "unpinmemory": "Use /forget: memory entries are archived rather than pinned.",
    "deletememory": "Use /forget: memory entries are archived rather than pinned.",
    "broadcast": (
        "A bot only answers its owners, so a broadcast would just message you. "
        "Aira has no approved way to message other people from a bot."
    ),
    "watch": "Aira's scheduler owns recurring work; /status shows what is running.",
    "autowatch": "Aira's scheduler owns recurring work; /status shows what is running.",
    "watchers": "Aira's scheduler owns recurring work; /status shows what is running.",
    "stopwatch": "Aira's scheduler owns recurring work; /status shows what is running.",
    "wakelog": "Aira's scheduler owns recurring work; /status shows what is running.",
}


def command_specs() -> list[tuple[str, str, str]]:
    """Bot commands in the (name, arguments, description) shape the help uses."""
    return [(item.name, item.arguments, item.description) for item in BOT_COMMANDS]


def is_destructive(name: str) -> bool:
    return any(item.name == name and item.destructive for item in BOT_COMMANDS)


def confirm_keyboard(token: str, *, yes: str = "Delete", no: str = "Cancel") -> dict[str, object]:
    return {
        "inline_keyboard": [
            [
                {"text": yes[:32], "callback_data": f"{CONFIRM_PREFIX}:{token}:yes"},
                {"text": no[:32], "callback_data": f"{CONFIRM_PREFIX}:{token}:no"},
            ]
        ]
    }


def render_list(title: str, items: list[str], empty: str) -> str:
    """A titled list, trimmed to something a phone screen can read."""
    if not items:
        return f"<b>{escape_html(title)}</b>\n{escape_html(empty)}"
    shown = items[:MAX_LIST_ITEMS]
    lines = [f"<b>{escape_html(title)}</b>", ""]
    lines.extend(escape_html(item) for item in shown)
    if len(items) > len(shown):
        lines.append(f"… and {len(items) - len(shown)} more")
    return "\n".join(lines)


def render_memory(entries: list[dict[str, str]], total: int) -> str:
    """Numbered memory entries, so /forget <number> can name one."""
    if not entries:
        return (
            "<b>Memory</b>\nNothing saved yet. Send /remember followed by a note, "
            "or let Aira save things as you talk."
        )
    lines = [f"<b>Memory</b> ({total} entries)", ""]
    for index, entry in enumerate(entries[:MAX_LIST_ITEMS], start=1):
        path = entry.get("path", "")
        excerpt = " ".join(entry.get("excerpt", "").split())[:120]
        lines.append(f"{index}. <code>{escape_html(path)}</code>")
        if excerpt:
            lines.append(f"   {escape_html(excerpt)}")
    if total > len(entries[:MAX_LIST_ITEMS]):
        lines.append(f"… and {total - len(entries[:MAX_LIST_ITEMS])} more")
    lines.append("")
    lines.append("Send /forget with a number to archive one.")
    return "\n".join(lines)


def render_history(lines: list[str]) -> str:
    if not lines:
        return "<b>History</b>\nNo traffic for this chat yet."
    return "<b>History</b>\n" + "\n".join(escape_html(line) for line in lines)


def render_retired(name: str) -> str:
    return f"/{escape_html(name)} is not a bot command here. {escape_html(RETIRED_COMMANDS[name])}"


__all__ = [
    "BOT_COMMANDS",
    "BotCommand",
    "CONFIRM_PREFIX",
    "MAX_LIST_ITEMS",
    "RETIRED_COMMANDS",
    "command_specs",
    "confirm_keyboard",
    "is_destructive",
    "render_history",
    "render_list",
    "render_memory",
    "render_retired",
]
