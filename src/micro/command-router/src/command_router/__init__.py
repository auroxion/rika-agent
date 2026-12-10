"""One slash-command registry for Aira Desktop (finding W7/S3, C15).

The bridge, the GTK composer completions, and the help output all read this
single source; adding a command here is the only place a new slash command is
declared. Commands without a released runtime contract are rejected loudly.
"""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class CommandDefinition:
    """One released slash command and how its arguments are spelled."""

    name: str
    description: str
    arguments: str


_REGISTRY: tuple[CommandDefinition, ...] = (
    CommandDefinition("agent", "Run a bounded agentic task inside the chat VM.", "<goal>"),
    CommandDefinition("plan", "Use a real plan-first provider context for this chat.", "<task>"),
    CommandDefinition("shell", "Open the configured chat machine's interactive terminal.", ""),
    CommandDefinition("skills", "Browse and explicitly activate validated local Markdown skills.", "[skill-id]"),
    CommandDefinition("model", "Show or switch this chat's provider model.", "[model-id]"),
    CommandDefinition("compact", "Compact this chat's history into a bounded summary now.", ""),
    CommandDefinition("clear", "Delete this chat's local transcript, keeping the conversation.", ""),
    CommandDefinition("new", "Start a fresh conversation in this window.", ""),
    CommandDefinition("stop", "Cancel the running provider or agent run.", ""),
    CommandDefinition("export", "Export this conversation as Markdown, HTML, or JSON.", "[markdown|html|json]"),
    CommandDefinition("search", "Keyword-search your conversations.", "<query>"),
    CommandDefinition("help", "Show the available slash commands.", ""),
)
_ALLOWED = frozenset(definition.name for definition in _REGISTRY)


def definitions() -> tuple[CommandDefinition, ...]:
    """Every released command, in display order."""
    return _REGISTRY


class CommandError(ValueError):
    pass


@dataclass(frozen=True)
class Command:
    name: str
    arguments: str


def parse(text: str) -> Command | None:
    candidate = text.strip()
    if not candidate.startswith("/"):
        return None
    body = candidate[1:]
    if not body or body.startswith("/"):
        raise CommandError("A slash command name is required")
    name, _, arguments = body.partition(" ")
    if name not in _ALLOWED:
        raise CommandError(f"Unsupported slash command: /{name}")
    return Command(name=name, arguments=arguments.strip())
