"""Rendering for Telegram: markdown, the live work bubble, and help text.

The live bubble reproduces what rika does on Telegram: one message is edited in
place while the agent works, with a spinner on the active line, then that same
message settles into a work log plus the final answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
#: Telegram rejects anything longer; keep a margin for entity expansion.
MAX_MESSAGE_CHARS = 4000
DEFAULT_MAX_LINES = 14

_FENCE = re.compile(r"```([\w+-]*)\n?(.*?)```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_ITALIC = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")
_UNDERSCORE_ITALIC = re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.MULTILINE)
_BULLET = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_TAG = re.compile(r"<(/?)(b|i|u|s|code|pre|a|blockquote)([^>]*)>")
_PLACEHOLDER = "\x00{}\x00"


def escape_html(text: str) -> str:
    """Escape text for Telegram's HTML parse mode."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def markdown_to_telegram_html(markdown: str) -> str:
    """Convert the agent's Markdown into the HTML subset Telegram accepts.

    Code spans and fenced blocks are lifted out first so their contents are
    escaped but never reformatted, then the remaining text is escaped before
    the inline markers are applied. Nothing survives as raw angle brackets.
    """
    if not markdown:
        return ""
    blocks: list[str] = []
    inline: list[str] = []

    def _stash_block(match: re.Match[str]) -> str:
        language, body = match.group(1), match.group(2)
        rendered = f'<pre><code class="language-{escape_html(language)}">{escape_html(body.rstrip())}</code></pre>'
        blocks.append(rendered if language else f"<pre>{escape_html(body.rstrip())}</pre>")
        return _PLACEHOLDER.format(f"B{len(blocks) - 1}")

    text = _FENCE.sub(_stash_block, markdown)

    def _stash_inline(match: re.Match[str]) -> str:
        inline.append(f"<code>{escape_html(match.group(1))}</code>")
        return _PLACEHOLDER.format(f"I{len(inline) - 1}")

    text = _INLINE_CODE.sub(_stash_inline, text)
    text = escape_html(text)
    text = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    text = _UNDERSCORE_ITALIC.sub(r"<i>\1</i>", text)
    text = _HEADING.sub(lambda m: f"<b>{m.group(1).strip()}</b>", text)
    text = _BULLET.sub("• ", text)

    def _restore(match: re.Match[str]) -> str:
        token = match.group(1)
        index = int(token[1:])
        return blocks[index] if token.startswith("B") else inline[index]

    text = re.sub("\x00([BI]\\d+)\x00", _restore, text)
    return text.strip()


def split_html(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split rendered HTML into Telegram-sized chunks with balanced tags."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind("\n")
        if cut < limit // 2:
            cut = limit
        head, remaining = remaining[:cut], remaining[cut:].lstrip("\n")
        head, reopen = _balance(head)
        chunks.append(head)
        remaining = reopen + remaining
    if remaining.strip():
        chunks.append(remaining)
    return [chunk for chunk in chunks if chunk.strip()]


def _balance(chunk: str) -> tuple[str, str]:
    """Close tags left open at the end of a chunk and report how to reopen them."""
    stack: list[str] = []
    for match in _TAG.finditer(chunk):
        closing, name = match.group(1), match.group(2)
        if closing:
            if name in stack:
                while stack and stack.pop() != name:
                    pass
        elif not match.group(3).rstrip().endswith("/"):
            stack.append(name)
    closers = "".join(f"</{name}>" for name in reversed(stack))
    reopeners = "".join(f"<{name}>" for name in stack)
    return chunk + closers, reopeners


def clamp_plain(text: str, limit: int = 4096) -> str:
    """Trim a plain-text message to Telegram's hard limit."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


@dataclass
class BubbleLine:
    """One rendered line in the live bubble.

    ``step`` and its variants are work-log headers (rika's ``[+]`` blocks);
    ``result`` is a detail line under the step it belongs to.
    """

    text: str
    status: str = "note"


@dataclass
class WorkBubble:
    """The single message that shows a run in progress and then its result."""

    agent_name: str = "Aira"
    max_lines: int = DEFAULT_MAX_LINES
    lines: list[BubbleLine] = field(default_factory=list)
    final_text: str = ""
    _pulse: int = 0
    _thinking: str = "thinking"

    # -- state --------------------------------------------------------------
    def think(self, text: str = "thinking") -> None:
        self._thinking = text

    def tool_call(self, name: str, detail: str = "") -> None:
        suffix = f" — {detail}" if detail else ""
        self.lines.append(BubbleLine(f"<code>{escape_html(name)}</code>{escape_html(suffix)}", "step_running"))

    def tool_result(self, name: str, *, ok: bool = True, detail: str = "") -> None:
        for line in reversed(self.lines):
            if line.status == "step_running" and name in line.text:
                line.status = "step" if ok else "step_failed"
                break
        if detail:
            self.lines.append(BubbleLine(escape_html(detail), "result" if ok else "step_failed"))

    def note(self, text: str, status: str = "note") -> None:
        """Append a line. ``status`` is a work-log status, not a live-only one."""
        self.lines.append(BubbleLine(escape_html(text), status))

    def step_done(self) -> None:
        for line in reversed(self.lines):
            if line.status == "step_running":
                line.status = "step"
                return

    def set_final(self, text: str) -> None:
        self.final_text = text

    @property
    def has_work(self) -> bool:
        return bool(self.lines)

    # -- rendering ----------------------------------------------------------
    def _live_icon(self, line: BubbleLine) -> str:
        pulse = f"{SPINNER[self._pulse % len(SPINNER)]} "
        if line.status == "step_running":
            return f"{pulse}⚙️ "
        if line.status == "step_failed":
            return "❌ "
        if line.status == "step":
            return "✅ "
        if line.status == "result":
            return "  · "
        return "• "

    def render_live(self) -> str:
        """The in-progress view: a header plus the most recent work lines."""
        self._pulse += 1
        header = f"{SPINNER[self._pulse % len(SPINNER)]} <b>{escape_html(self.agent_name)}</b> — {escape_html(self._thinking)}…"
        visible = self.lines[-self.max_lines :]
        body = "\n".join(f"{self._live_icon(line)}{line.text}" for line in visible)
        text = f"{header}\n\n{body}" if body else header
        if self.final_text:
            preview = markdown_to_telegram_html(self.final_text)
            text = f"{text}\n\n{preview}"
        return split_html(text)[0]

    def render_final(self) -> str:
        """The settled view: rika's work log in a foldable quote, then the answer."""
        answer = markdown_to_telegram_html(self.final_text) or "<i>(no answer)</i>"
        if not self.lines:
            return answer
        log_lines: list[str] = []
        for line in self.lines[-self.max_lines :]:
            if line.status == "step_failed":
                log_lines.append(f"[!] {line.text}")
            elif line.status == "step_running":
                log_lines.append(f"[...] {line.text}")
            elif line.status == "step":
                log_lines.append(f"[+] {line.text}")
            elif line.status == "result":
                log_lines.append(f"  * {line.text}")
            else:
                log_lines.append(f"[...] {line.text}")
        log = "\n".join(log_lines)
        return f"<blockquote expandable>{log}</blockquote>\n\n{answer}"


def render_help(
    bot_name: str,
    agent_name: str,
    commands: list[tuple[str, str, str]],
    bot_commands: list[tuple[str, str, str]] | None = None,
) -> str:
    """A rika-shaped help message built from the released command catalog."""
    if bot_commands is None:
        # Imported here: the command table lives in commands.py, which renders
        # its own text through this module.
        from .commands import command_specs

        bot_commands = command_specs()
    lines = [f"<b>{escape_html(bot_name)}</b> — {escape_html(agent_name)} on Telegram", ""]
    lines.append("<b>Bot</b>")
    for name, arguments, description in bot_commands:
        spelled = f"/{name} {arguments}".rstrip()
        lines.append(f"{escape_html(spelled)} — {escape_html(description)}")
    lines.append("")
    lines.append("<b>Chat commands</b>")
    for name, arguments, description in commands:
        spelled = f"/{name} {arguments}".rstrip()
        lines.append(f"{escape_html(spelled)} — {escape_html(description)}")
    lines.append("")
    lines.append("Send text to talk to the agent, a photo to have it look, or a text file to have it read.")
    return "\n".join(lines)


def render_status(payload: dict[str, object]) -> str:
    """A compact status block, in the same shape rika's /status used."""
    order = (
        ("bot", "Bot"),
        ("state", "Connection"),
        ("agent", "Agent"),
        ("model", "Model"),
        ("model_source", "Model choice"),
        ("last_answer", "Last answer"),
        ("workspace", "Workspace"),
        ("owners", "Owners"),
        ("runs", "Active runs"),
        ("messages_in", "Messages in"),
        ("messages_out", "Messages out"),
        ("last_update", "Last update"),
        ("last_error", "Last error"),
    )
    lines = ["<b>Status</b>"]
    for key, label in order:
        if key not in payload:
            continue
        value = payload.get(key)
        if value in (None, ""):
            continue
        lines.append(f"{label}: <code>{escape_html(str(value))}</code>")
    return "\n".join(lines)


def render_administrators(members: list[dict[str, Any]], count: int, *, title: str = "This group") -> str:
    """Who runs this group, and how big it is.

    The Bot API gives admins and a member count, never the member list, so the
    answer says that plainly instead of implying a list the bot cannot see.
    """
    lines = [f"<b>{escape_html(title)}</b>"]
    lines.append(f"Members: <code>{count}</code>")
    if not members:
        lines.append("No administrators are visible to the bot.")
        return "\n".join(lines)
    lines.append("<b>Administrators</b>")
    for member in members:
        user = member.get("user") if isinstance(member.get("user"), dict) else {}
        name = str(user.get("first_name") or "").strip()
        handle = str(user.get("username") or "").strip()
        label = escape_html(name or handle or str(user.get("id") or "unknown"))
        if handle:
            label += f" (@{escape_html(handle)})"
        role = "creator" if str(member.get("status") or "") == "creator" else "admin"
        lines.append(f"• {label} — <code>{role}</code>")
    lines.append("<i>Telegram lists administrators only; the bot cannot enumerate everyone else.</i>")
    return "\n".join(lines)


def render_member_status(member: dict[str, Any]) -> str:
    """One person's role in the group, for /whois or a permission question."""
    user = member.get("user") if isinstance(member.get("user"), dict) else {}
    handle = str(user.get("username") or "").strip()
    label = escape_html(str(user.get("first_name") or handle or user.get("id") or "unknown"))
    if handle:
        label += f" (@{escape_html(handle)})"
    status = str(member.get("status") or "unknown")
    return f"{label} — <code>{escape_html(status)}</code>"
