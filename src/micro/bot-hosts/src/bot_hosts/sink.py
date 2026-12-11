"""The bridge-to-Telegram frame sink.

``handle_message`` in the bridge only ever talks to its client through
``send_json``. A sink implements that one method, so a Telegram chat drives the
same router, provider stream, agent loop, tools and approvals as the desktop
window does, with no second implementation of the runtime.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from .render import MAX_MESSAGE_CHARS, WorkBubble, escape_html, markdown_to_telegram_html, split_html
from .telegram import TelegramBotApi, TelegramError

STOP_CALLBACK = "stop"
BLOCK_PREFIX = "blk"


class MessageSink(Protocol):
    """What the bridge needs from a client, in the shape a bot can provide."""

    async def send_json(self, frame: dict[str, Any]) -> None: ...

    async def finish(self) -> None: ...


RETRY_CALLBACK = "retry"


def stop_keyboard() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "⏹ Stop", "callback_data": STOP_CALLBACK}]]}


def retry_keyboard() -> dict[str, Any]:
    """rika's rate-limit keyboard: retry now, or stop."""
    return {
        "inline_keyboard": [
            [
                {"text": "↻ Retry now", "callback_data": RETRY_CALLBACK},
                {"text": "⏹ Stop", "callback_data": STOP_CALLBACK},
            ]
        ]
    }


#: What a rate-limited provider usually says. Telegram's own 429s say "retry after".
_RATE_LIMIT_HINTS = ("rate limit", "rate-limit", "too many requests", "429", "retry after", "quota")

#: rika's reply when a chat already has a run in flight.
BUSY_TEXT = "Another task is already running. Please wait."


def is_rate_limited(message: str) -> bool:
    """Whether a failure is worth rika's countdown-and-retry treatment."""
    lowered = (message or "").lower()
    return any(hint in lowered for hint in _RATE_LIMIT_HINTS)


def failure_is_rate_limited(code: str, message: str) -> bool:
    """The bridge classifies the failure; its code decides, text is the fallback."""
    if code:
        return code == "rate_limited"
    return is_rate_limited(message)


@dataclass
class _PendingBlock:
    block_id: str
    kind: str
    options: tuple[str, ...]


@dataclass
class TelegramSink:
    """Render one bridge run into one edited Telegram message."""

    api: TelegramBotApi
    chat_id: int
    message_id: int
    bubble: WorkBubble
    on_block_answer: Callable[[str, Any], Awaitable[None]]
    throttle: float = 0.8
    clock: Callable[[], float] = time.monotonic
    blocks: dict[str, _PendingBlock] = field(default_factory=dict)
    final_text: str = ""
    failure: str = ""
    #: The bridge's own error code and retry hint, so the host never has to
    #: re-detect a rate limit from prose.
    failure_code: str = ""
    retry_after_seconds: int = 0
    export: dict[str, str] | None = None
    attachments: list[Path] = field(default_factory=list)
    _last_flush: float = 0.0
    #: When the run started, so the edit rhythm can slow down as it gets long.
    _started_at: float | None = None
    #: Telegram asked us to wait: no edit before this clock reading.
    _quiet_until: float = 0.0
    _dirty: bool = False
    _closed: bool = False
    _counter: int = 0

    # -- callbacks ----------------------------------------------------------
    def register_block(self, block: dict[str, Any]) -> dict[str, Any] | None:
        """Build the inline keyboard for one bridge block and remember it."""
        kind = str(block.get("type") or "")
        payload = block.get("payload") if isinstance(block.get("payload"), dict) else {}
        block_id = str(block.get("id") or "")
        if not block_id:
            return None
        self._counter += 1
        key = f"{self._counter:x}"
        options: tuple[str, ...] = ()
        rows: list[list[dict[str, str]]] = []
        if kind == "confirm":
            confirm = str(payload.get("confirm_label") or "Approve")
            cancel = str(payload.get("cancel_label") or "Cancel")
            options = ("approved", "denied")
            rows.append(
                [
                    {"text": confirm[:32], "callback_data": f"{BLOCK_PREFIX}:{key}:0"},
                    {"text": cancel[:32], "callback_data": f"{BLOCK_PREFIX}:{key}:1"},
                ]
            )
        elif kind == "choice":
            raw = payload.get("options")
            values = [str(item) for item in raw] if isinstance(raw, list) else []
            options = tuple(values)
            for index, value in enumerate(values[:8]):
                rows.append([{"text": value[:48], "callback_data": f"{BLOCK_PREFIX}:{key}:{index}"}])
        elif kind == "question":
            options = ("answered",)
        self.blocks[key] = _PendingBlock(block_id, kind, options)
        return {"inline_keyboard": rows} if rows else None

    def resolve_callback(self, data: str) -> tuple[str, Any] | None:
        """Turn callback data back into ("stop", None) or ("answer", (id, value))."""
        if data == STOP_CALLBACK:
            return ("stop", None)
        if data == RETRY_CALLBACK:
            return ("retry", None)
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != BLOCK_PREFIX:
            return None
        key, index_text = parts[1], parts[2]
        pending = self.blocks.pop(key, None)
        if pending is None:
            return None
        if pending.kind == "question":
            return ("answer", (pending.block_id, index_text))
        try:
            option = pending.options[int(index_text)]
        except (ValueError, IndexError):
            return None
        answer: Any = option
        if pending.kind == "confirm":
            answer = "approved" if option == "approved" else "denied"
        return ("answer", (pending.block_id, answer))

    # -- frames -------------------------------------------------------------
    async def send_json(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        kind = str(frame.get("type") or "")
        if kind == "message_delta":
            self.bubble.think("writing")
            self.bubble.set_final(self.final_text + str(frame.get("content") or ""))
            self.final_text = self.bubble.final_text
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "message":
            content = str(frame.get("content") or "")
            if frame.get("final"):
                self.final_text = content
                self.bubble.set_final(content)
            elif content.strip():
                self.bubble.note(content.strip()[:200])
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "tool_call":
            name = str(frame.get("name") or "tool")
            self.bubble.tool_call(name, _argument_preview(frame.get("arguments")))
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "tool_result":
            name = str(frame.get("name") or "tool")
            ok = not frame.get("error_code")
            self.bubble.tool_result(name, ok=ok)
            self._dirty = True
            await self._maybe_flush()
            return
        if kind in {"task_progress", "step_done", "file_read", "file_written", "mcp_call", "subagent_spawned",
                    "subagent_progress", "gui_click", "gui_type", "gui_scroll", "gui_observation"}:
            summary = str(frame.get("summary") or "").strip()
            if summary:
                if kind == "step_done" or frame.get("status") == "succeeded":
                    self.bubble.step_done()
                    self.bubble.note(summary, "result")
                elif frame.get("status") == "failed":
                    self.bubble.note(summary, "step_failed")
                else:
                    self.bubble.note(summary, "note")
                self._dirty = True
                await self._maybe_flush()
            return
        if kind == "error":
            self._record_failure(frame.get("error"), frame)
            if self.failure:
                self.bubble.note(self.failure, "step_failed")
                self._dirty = True
                await self._maybe_flush()
            return
        if kind == "message_failed":
            self._record_failure(frame.get("error"), frame)
            if not self.failure:
                self.failure = "The run failed."
            self.bubble.note(self.failure, "step_failed")
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "block":
            block = frame.get("block") if isinstance(frame.get("block"), dict) else {}
            markup = self.register_block(block)
            prompt = _block_prompt(block)
            if prompt:
                self.bubble.note(prompt, "note")
            self._dirty = True
            await self.flush(force=True, reply_markup=markup)
            return
        if kind == "machine_start_requested":
            self.bubble.note(str(frame.get("message") or "Aira requested a sandbox for this chat."), "note")
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "machine_start_unavailable":
            self.bubble.note(str(frame.get("message") or "No sandbox base image is configured."), "step_failed")
            self._dirty = True
            await self._maybe_flush()
            return
        if kind == "export_ready":
            self.export = {
                "format": str(frame.get("format") or "markdown"),
                "document": str(frame.get("document") or ""),
            }
            return
        if kind == "message_cancelled":
            self.bubble.note("Stopped.", "step_failed")
            self._dirty = True
            await self._maybe_flush()
            return
        # Frames a Telegram chat has no surface for (terminal bytes, provider
        # status, catalogs) are acknowledged by doing nothing.
        return

    # -- flushing -----------------------------------------------------------
    def _edit_interval(self) -> float:
        """How often the bubble may be edited, given how long the run has been going.

        Telegram throttles edits to one message, and a long run would otherwise
        spend its whole budget on spinner frames: a 60-second turn at the base
        throttle is 75 edits. The rhythm starts responsive, because that is when
        the user is watching, and stretches out so the last minute of a long run
        costs a handful of edits instead of a wall of 429s.
        """
        if self._started_at is None:
            self._started_at = self.clock()
        age = self.clock() - self._started_at
        if age < 20:
            return self.throttle
        if age < 60:
            return max(self.throttle, 1.5)
        return max(self.throttle, 2.5)

    async def _maybe_flush(self) -> None:
        if self._closed:
            return
        now = self.clock()
        if now < self._quiet_until:
            # Telegram asked for quiet; the bubble stays dirty and is drawn later.
            return
        if now - self._last_flush < self._edit_interval():
            return
        await self.flush()

    async def flush(self, *, force: bool = False, reply_markup: dict[str, Any] | None = None) -> None:
        if self._closed or (not self._dirty and not force):
            return
        text = self.bubble.render_live()
        self._last_flush = self.clock()
        self._dirty = False
        await self._edit(text, reply_markup if reply_markup is not None else stop_keyboard())

    async def _edit(self, text: str, markup: dict[str, Any] | None) -> None:
        try:
            await self.api.edit_message_text(self.chat_id, self.message_id, text, reply_markup=markup)
        except TelegramError as error:
            if "not modified" in error.description.lower():
                return
            if error.code == 429 or error.retry_after:
                # Telegram's own limit, not the bridge's: wait exactly as long as
                # it asked, keep the bubble dirty, and draw the state afterwards.
                self._quiet_until = self.clock() + float(error.retry_after or 1.0)
                self._dirty = True
                return
            # A rejected entity usually means the model emitted HTML-looking
            # text; retry once as plain text so the answer is never lost.
            try:
                await self.api.edit_message_text(
                    self.chat_id, self.message_id, _plain(text), parse_mode=None, reply_markup=markup
                )
            except TelegramError:
                return

    def _record_failure(self, error: Any, frame: dict[str, Any]) -> None:
        """Keep the bridge's failure verbatim, with its code and retry hint."""
        source = error if error is not None else frame
        message = _error_text(source)
        code = _error_code(source)
        if code == "busy":
            # The bridge owns the per-chat run gate; rika's words for it.
            message = BUSY_TEXT
        if message:
            self.failure = message
        self.failure_code = code or self.failure_code
        retry_after = _retry_after_seconds(source)
        if retry_after:
            self.retry_after_seconds = retry_after

    @property
    def rate_limited(self) -> bool:
        return failure_is_rate_limited(self.failure_code, self.failure)

    async def finish(self) -> None:
        """Settle the bubble into its final form, delivering any long remainder."""
        if self._closed:
            return
        self._closed = True
        if not self.final_text and self.failure:
            self.final_text = f"⚠️ {self.failure}"
            self.bubble.set_final(self.final_text)
        elif not self.final_text:
            self.final_text = "Done."
            self.bubble.set_final(self.final_text)
        rendered = self.bubble.render_final()
        chunks = split_html(rendered, MAX_MESSAGE_CHARS)
        await self._edit(chunks[0], None)
        for chunk in chunks[1:]:
            await self._send(chunk)
        if self.export:
            await self._deliver_export()

    async def _send(self, text: str) -> None:
        try:
            await self.api.send_message(self.chat_id, text)
        except TelegramError:
            try:
                await self.api.send_message(self.chat_id, _plain(text), parse_mode=None)
            except TelegramError:
                return

    async def _deliver_export(self) -> None:
        export = self.export or {}
        document = export.get("document") or ""
        if not document:
            return
        suffix = {"markdown": ".md", "html": ".html", "json": ".json"}.get(export.get("format", "markdown"), ".md")
        target = Path(f"/tmp/aira-bot-export-{self.message_id}{suffix}")
        try:
            target.write_text(document, encoding="utf-8")
            await self.api.send_document(self.chat_id, target, caption="Conversation export")
        except (OSError, TelegramError):
            return
        finally:
            try:
                target.unlink()
            except OSError:
                pass


def _plain(text: str) -> str:
    """Strip the HTML the bubble added, for the fallback send."""
    import re

    return re.sub(r"<[^>]+>", "", text)


@dataclass
class RecordingSink(TelegramSink):
    """A sink that keeps what it would have sent, for the in-app test console."""

    sent: list[str] = field(default_factory=list)
    bubble_text: str = ""

    @property
    def messages(self) -> list[str]:
        return ([self.bubble_text] if self.bubble_text else []) + self.sent

    async def _edit(self, text: str, markup: dict[str, Any] | None) -> None:
        self.bubble_text = text

    async def _send(self, text: str) -> None:
        self.sent.append(text)

    async def _deliver_export(self) -> None:
        return


def _argument_preview(arguments: Any, limit: int = 80) -> str:
    if isinstance(arguments, dict):
        for key in ("path", "command", "query", "goal", "url", "name", "title"):
            if key in arguments:
                value = str(arguments[key])
                return value if len(value) <= limit else f"{value[: limit - 3]}..."
        if arguments:
            first = next(iter(arguments.items()))
            value = f"{first[0]}={first[1]}"
            return value if len(value) <= limit else f"{value[: limit - 3]}..."
        return ""
    if isinstance(arguments, str) and arguments:
        return arguments if len(arguments) <= limit else f"{arguments[: limit - 3]}..."
    return ""


def _error_code(frame: Any) -> str:
    if not isinstance(frame, dict):
        return ""
    error = frame.get("error")
    if isinstance(error, dict):
        return str(error.get("code") or "")
    return str(frame.get("code") or "")


def _retry_after_seconds(frame: Any) -> int:
    if not isinstance(frame, dict):
        return 0
    error = frame.get("error")
    value = error.get("retry_after_seconds") if isinstance(error, dict) else frame.get("retry_after_seconds")
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, 3600))


def _error_text(frame: Any) -> str:
    if not isinstance(frame, dict):
        return str(frame or "")
    error = frame.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "").strip()
    if isinstance(error, str):
        return error.strip()
    return str(frame.get("message") or "").strip()


def _block_prompt(block: dict[str, Any]) -> str:
    payload = block.get("payload") if isinstance(block.get("payload"), dict) else {}
    kind = str(block.get("type") or "")
    if kind == "progress":
        return str(payload.get("label") or "")
    text = str(payload.get("prompt") or payload.get("label") or "").strip()
    if not text:
        return ""
    if kind == "choice" and isinstance(payload.get("options"), list):
        options = ", ".join(str(item) for item in payload["options"][:8])
        text = f"{text} ({options})"
    return text
