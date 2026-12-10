"""One bot host: long polling, the owner gate, and conversation dispatch.

This is the transport rika runs today (Telegram long polling, owner-only access,
one edited message per run). What it drives is Aira: every accepted message
becomes a turn in a real Aira conversation, so the agent, tools, workspace,
approvals and history are the same ones the desktop window uses.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from .models import BotLogEntry, BotRecord, BotStatus, redact_for_log
from .render import WorkBubble, clamp_plain, render_help, render_status
from .sink import MessageSink, RecordingSink, TelegramSink, stop_keyboard
from .telegram import TelegramBotApi, TelegramError

MAX_TELEGRAM_DOCUMENT_BYTES = 2 * 1024 * 1024
MAX_INLINE_FILE_CHARS = 8000
TEXT_SUFFIXES = (".txt", ".py", ".md", ".json", ".js", ".html", ".css", ".sql", ".sh", ".svg", ".yaml", ".yml", ".toml", ".csv")

CommandCatalog = list[tuple[str, str, str]]


class BotRunner(Protocol):
    """What a host needs from the Aira side of a bot."""

    def commands(self) -> CommandCatalog: ...

    async def run_turn(self, *, bot: BotRecord, chat_id: str, text: str, sink: MessageSink) -> None: ...

    async def cancel(self, chat_id: str) -> None: ...

    async def answer_block(self, chat_id: str, block_id: str, answer: Any) -> None: ...

    async def status(self, *, bot: BotRecord, chat_id: str) -> dict[str, Any]: ...

    async def attach_file(self, *, chat_id: str, path: Path, media_type: str, label: str) -> bool: ...


class BotLogWriter(Protocol):
    def append_bot_log(self, entry: BotLogEntry) -> BotLogEntry: ...


@dataclass
class BotHost:
    """The running half of one bot record."""

    record: BotRecord
    api: TelegramBotApi
    runner: BotRunner
    store: BotLogWriter
    poll_timeout: int = 25
    throttle: float = 0.8
    max_concurrent: int = 2
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("aira.bots"))
    status_state: BotStatus = field(init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False)
    _offset: int = field(default=0, init=False)
    _sinks: dict[str, TelegramSink] = field(default_factory=dict, init=False)
    _locks: dict[str, asyncio.Semaphore] = field(default_factory=dict, init=False)
    _stopping: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self.status_state = BotStatus(bot_id=self.record.bot_id, state="stopped")

    # -- lifecycle ----------------------------------------------------------
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stopping = False
        self._task = asyncio.create_task(self._poll_forever(), name=f"aira-bot-{self.record.bot_id}")
        self.status_state = BotStatus(
            bot_id=self.record.bot_id,
            state="polling" if self.record.owner_ids else "pairing",
            detail="" if self.record.owner_ids else "No owner id saved yet; the bot only reports sender ids.",
            started_at=self.clock(),
        )
        self.logger.info("bot_started", extra={"bot_id": self.record.bot_id})

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown must not raise
                pass
            self._task = None
        for chat_id in list(self._sinks):
            await self.runner.cancel(chat_id)
        self._sinks.clear()
        self.status_state = BotStatus(bot_id=self.record.bot_id, state="stopped", detail="Stopped.")

    def status(self) -> BotStatus:
        return self.status_state

    # -- polling ------------------------------------------------------------
    async def _poll_forever(self) -> None:
        backoff = 1.0
        while not self._stopping:
            try:
                updates = await self.api.get_updates(offset=self._offset or None, timeout=self.poll_timeout)
                backoff = 1.0
            except TelegramError as error:
                self.status_state = _with(self.status_state, state="error", last_error=redact_for_log(str(error), limit=300))
                self.logger.warning("bot_poll_failed", extra={"bot_id": self.record.bot_id, "error": str(error)})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - a poll loop must keep going
                self.status_state = _with(self.status_state, state="error", last_error=type(error).__name__)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
                continue
            for update in updates:
                update_id = int(update.get("update_id") or 0)
                if update_id:
                    self._offset = max(self._offset, update_id + 1)
                try:
                    await self._dispatch(update)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # noqa: BLE001 - one bad update must not stop the bot
                    self.logger.warning(
                        "bot_update_failed",
                        extra={"bot_id": self.record.bot_id, "error": type(error).__name__},
                    )

    # -- dispatch -----------------------------------------------------------
    async def _dispatch(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            await self._on_callback(dict(update["callback_query"] or {}))
            return
        message = update.get("message")
        if isinstance(message, dict):
            await self._on_message(message)

    async def _on_message(self, message: dict[str, Any]) -> None:
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        sender = message.get("from") if isinstance(message.get("from"), dict) else {}
        telegram_chat_id = int(chat.get("id") or 0)
        sender_id = int(sender.get("id") or 0)
        if not telegram_chat_id:
            return
        text = str(message.get("text") or message.get("caption") or "").strip()
        self.status_state = _with(self.status_state, last_update_at=self.clock(), messages_in=self.status_state.messages_in + 1)
        self._log("in", "update", {"chat_id": telegram_chat_id, "from": sender_id, "text": redact_for_log(text, limit=500)})

        if not self.record.owner_ids:
            await self._reply(
                telegram_chat_id,
                f"Your Telegram user id is <code>{sender_id}</code>.\n"
                "Add it to this bot in Aira under Chatbots to enable it.",
            )
            return
        if sender_id not in self.record.owner_ids:
            # Same contract as rika's auth gate: strangers learn nothing.
            self.logger.info("bot_owner_gate_rejected", extra={"bot_id": self.record.bot_id, "sender": sender_id})
            return

        command = _command_name(text)
        if command in {"start", "help"}:
            await self._reply(telegram_chat_id, render_help(self.record.name, self.record.agent_name, self.runner.commands()))
            return
        if command == "status":
            await self._reply(telegram_chat_id, render_status(await self._status_payload(telegram_chat_id)))
            return
        if command == "whoami":
            await self._reply(telegram_chat_id, f"Your Telegram user id is <code>{sender_id}</code>.")
            return

        attachment = await self._attachment_for(message, telegram_chat_id)
        if attachment is not None and not text:
            text = "Analyse the file I just sent."
        if not text and attachment is None:
            if message.get("voice") or message.get("audio"):
                await self._reply(telegram_chat_id, "Voice notes are not supported yet. Send text, a photo, or a text file.")
            return

        await self._run(telegram_chat_id, text)

    async def _on_callback(self, query: dict[str, Any]) -> None:
        data = str(query.get("data") or "")
        message = query.get("message") if isinstance(query.get("message"), dict) else {}
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        telegram_chat_id = int(chat.get("id") or 0)
        sender = query.get("from") if isinstance(query.get("from"), dict) else {}
        sender_id = int(sender.get("id") or 0)
        await self.api.answer_callback_query(str(query.get("id") or ""))
        if self.record.owner_ids and sender_id not in self.record.owner_ids:
            return
        chat_id = self._chat_id(telegram_chat_id)
        sink = self._sinks.get(chat_id)
        resolved = sink.resolve_callback(data) if sink is not None else None
        if resolved is None:
            return
        action, payload = resolved
        if action == "stop":
            await self.runner.cancel(chat_id)
            return
        block_id, answer = payload
        await sink.on_block_answer(block_id, answer)  # type: ignore[union-attr]
    # -- one turn -----------------------------------------------------------
    async def _run(self, telegram_chat_id: int, text: str) -> None:
        chat_id = self._chat_id(telegram_chat_id)
        lock = self._locks.setdefault(chat_id, asyncio.Semaphore(self.max_concurrent))
        if lock.locked() and lock._value == 0:  # type: ignore[attr-defined]
            await self._reply(telegram_chat_id, "Another task is already running. Please wait.")
            return
        async with lock:
            await self.api.send_chat_action(telegram_chat_id, "typing")
            try:
                sent = await self.api.send_message(
                    telegram_chat_id,
                    f"<b>{self.record.agent_name}</b> is thinking…",
                    reply_markup=stop_keyboard(),
                )
            except TelegramError as error:
                self._log("out", "sendMessage", {"error": redact_for_log(str(error), limit=300)})
                return
            message_id = int(sent.get("message_id") or 0)
            bubble = WorkBubble(agent_name=self.record.agent_name)
            sink = TelegramSink(
                api=self.api,
                chat_id=telegram_chat_id,
                message_id=message_id,
                bubble=bubble,
                on_block_answer=self._answer_block(chat_id),
                throttle=self.throttle,
            )
            self._sinks[chat_id] = sink
            try:
                await self.runner.run_turn(bot=self.record, chat_id=chat_id, text=text, sink=sink)
            except asyncio.CancelledError:
                await self.runner.cancel(chat_id)
                raise
            except Exception as error:  # noqa: BLE001 - surface, do not lose the chat
                sink.failure = f"{type(error).__name__}: {error}"
                self.logger.warning("bot_turn_failed", extra={"bot_id": self.record.bot_id, "error": type(error).__name__})
            finally:
                try:
                    await sink.finish()
                except Exception:  # noqa: BLE001 - finishing must not raise into the poll loop
                    pass
                self._sinks.pop(chat_id, None)
                self.status_state = _with(self.status_state, messages_out=self.status_state.messages_out + 1)
                self._log(
                    "out",
                    "message",
                    {"chat_id": telegram_chat_id, "text": redact_for_log(sink.final_text, limit=500)},
                )

    def _answer_block(self, chat_id: str) -> Callable[[str, Any], Awaitable[None]]:
        async def _answer(block_id: str, answer: Any) -> None:
            await self.runner.answer_block(chat_id, block_id, answer)

        return _answer

    # -- attachments --------------------------------------------------------
    async def _attachment_for(self, message: dict[str, Any], telegram_chat_id: int) -> Path | None:
        chat_id = self._chat_id(telegram_chat_id)
        document = message.get("document") if isinstance(message.get("document"), dict) else None
        photos = message.get("photo") if isinstance(message.get("photo"), list) else None
        if document is not None:
            name = str(document.get("file_name") or "upload.bin")
            size = int(document.get("file_size") or 0)
            if size > MAX_TELEGRAM_DOCUMENT_BYTES:
                await self._reply(telegram_chat_id, "That file is larger than the 2 MB Aira accepts from Telegram.")
                return None
            if _is_text_document(name, str(document.get("mime_type") or "")):
                try:
                    remote = await self.api.get_file(str(document.get("file_id") or ""))
                    data = await self.api.adownload(remote.file_path, limit_bytes=MAX_TELEGRAM_DOCUMENT_BYTES)
                except TelegramError as error:
                    await self._reply(telegram_chat_id, f"Could not download that file: {redact_for_log(str(error), limit=200)}")
                    return None
                body = data.decode("utf-8", errors="replace")[:MAX_INLINE_FILE_CHARS]
                return await self._inline_document(chat_id, name, body)
            return await self._download_attachment(chat_id, telegram_chat_id, str(document.get("file_id") or ""), name)
        if photos:
            largest = max(photos, key=lambda item: int(item.get("file_size") or 0)) if photos else None
            if isinstance(largest, dict):
                return await self._download_attachment(
                    chat_id, telegram_chat_id, str(largest.get("file_id") or ""), "photo.jpg"
                )
        return None

    async def _download_attachment(self, chat_id: str, telegram_chat_id: int, file_id: str, name: str) -> Path | None:
        if not file_id:
            return None
        try:
            remote = await self.api.get_file(file_id)
            data = await self.api.adownload(remote.file_path, limit_bytes=MAX_TELEGRAM_DOCUMENT_BYTES)
        except TelegramError as error:
            await self._reply(telegram_chat_id, f"Could not download that file: {redact_for_log(str(error), limit=200)}")
            return None
        target = Path("/tmp") / f"aira-bot-{chat_id}-{Path(name).name}"
        try:
            target.write_bytes(data)
        except OSError:
            return None
        media_type = "image/jpeg" if target.suffix.lower() in {".jpg", ".jpeg"} else "application/octet-stream"
        attached = await self.runner.attach_file(chat_id=chat_id, path=target, media_type=media_type, label=Path(name).name)
        if not attached:
            await self._reply(telegram_chat_id, "That file could not be attached to the conversation.")
            return None
        return target

    async def _inline_document(self, chat_id: str, name: str, body: str) -> Path:
        """Rika's behaviour for text files: inline the first 8000 characters."""
        target = Path("/tmp") / f"aira-bot-{chat_id}-{Path(name).name}"
        try:
            target.write_text(body, encoding="utf-8")
        except OSError:
            return target
        await self.runner.attach_file(chat_id=chat_id, path=target, media_type="text/plain", label=Path(name).name)
        return target

    # -- helpers ------------------------------------------------------------
    def _chat_id(self, telegram_chat_id: int) -> str:
        return f"bot-{self.record.bot_id}-{telegram_chat_id}"

    async def _status_payload(self, telegram_chat_id: int) -> dict[str, Any]:
        chat_id = self._chat_id(telegram_chat_id)
        runtime_status = await self.runner.status(bot=self.record, chat_id=chat_id)
        payload: dict[str, Any] = {
            "bot": f"@{self.record.username}",
            "state": self.status_state.state,
            "agent": self.record.agent_name,
            "owners": ", ".join(str(item) for item in self.record.owner_ids) or "not set",
            "runs": self.status_state.active_runs,
            "messages_in": self.status_state.messages_in,
            "messages_out": self.status_state.messages_out,
        }
        if self.status_state.last_update_at:
            payload["last_update"] = self.status_state.last_update_at.strftime("%Y-%m-%d %H:%M UTC")
        if self.status_state.last_error:
            payload["last_error"] = self.status_state.last_error
        payload.update({key: value for key, value in runtime_status.items() if value not in (None, "")})
        return payload

    async def _reply(self, telegram_chat_id: int, html: str) -> None:
        try:
            await self.api.send_message(telegram_chat_id, clamp_plain(html))
        except TelegramError as error:
            self._log("out", "sendMessage", {"error": redact_for_log(str(error), limit=300)})

    def _log(self, direction: str, method: str, payload: dict[str, Any]) -> None:
        try:
            self.store.append_bot_log(
                BotLogEntry(
                    log_id="",
                    bot_id=self.record.bot_id,
                    direction=direction,
                    method=method,
                    payload=payload,
                    at=self.clock(),
                )
            )
        except Exception:  # noqa: BLE001 - logging must never break a turn
            pass


def _with(status: BotStatus, **changes: Any) -> BotStatus:
    return BotStatus(
        bot_id=status.bot_id,
        state=changes.get("state", status.state),
        detail=changes.get("detail", status.detail),
        started_at=changes.get("started_at", status.started_at),
        last_update_at=changes.get("last_update_at", status.last_update_at),
        last_error=changes.get("last_error", status.last_error),
        active_runs=changes.get("active_runs", status.active_runs),
        messages_in=changes.get("messages_in", status.messages_in),
        messages_out=changes.get("messages_out", status.messages_out),
    )


def _command_name(text: str) -> str:
    candidate = text.strip()
    if not candidate.startswith("/"):
        return ""
    name = candidate[1:].split()[0] if len(candidate) > 1 else ""
    return name.split("@", 1)[0].lower()


def _is_text_document(name: str, mime_type: str) -> bool:
    lowered = name.lower()
    return mime_type.startswith("text/") or any(lowered.endswith(suffix) for suffix in TEXT_SUFFIXES)


__all__ = ["BotHost", "BotRunner", "BotLogWriter", "RecordingSink"]
