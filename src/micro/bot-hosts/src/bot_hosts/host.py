"""One bot host: long polling, the owner gate, and conversation dispatch.

This is the transport rika runs today (Telegram long polling, owner-only access,
one edited message per run). What it drives is Aira: every accepted message
becomes a turn in a real Aira conversation, so the agent, tools, workspace,
approvals and history are the same ones the desktop window uses.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
from uuid import uuid4
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from .models import BotLogEntry, BotRecord, BotStatus, redact_for_log
from .commands import (
    CONFIRM_PREFIX,
    RETIRED_COMMANDS,
    command_specs,
    confirm_keyboard,
    render_history,
    render_list,
    render_memory,
    render_retired,
)
from .render import (
    WorkBubble,
    clamp_plain,
    escape_html,
    render_administrators,
    render_help,
    render_member_status,
    render_status,
)
from .sink import (
    RETRY_CALLBACK,
    MessageSink,
    RecordingSink,
    TelegramSink,
    retry_keyboard,
    stop_keyboard,
)
from .telegram import TelegramBotApi, TelegramError

MAX_TELEGRAM_DOCUMENT_BYTES = 2 * 1024 * 1024
#: A turn that writes ten files should not flood the chat.
MAX_DELIVERED_FILES = 5

#: Uploads kept per conversation. A bot chat that receives files forever would
#: otherwise keep every one of them; rika kept none past the turn, this keeps a
#: recent window so a follow-up question about the last few files still works.
MAX_KEPT_UPLOADS = 20
#: rika waited 30 seconds before retrying a rate-limited turn.
RETRY_SECONDS = 30
#: Never make the owner wait longer than this, whatever the provider suggests.
MAX_RETRY_SECONDS = 300

CommandCatalog = list[tuple[str, str, str]]


class BotRunner(Protocol):
    """What a host needs from the Aira side of a bot."""

    def commands(self) -> CommandCatalog: ...

    async def run_turn(self, *, bot: BotRecord, chat_id: str, text: str, sink: MessageSink) -> list[Path]:
        """Run one turn. Returns the files the turn produced, for delivery back to the chat."""

    async def cancel(self, chat_id: str) -> None: ...

    async def answer_block(self, chat_id: str, block_id: str, answer: Any) -> None: ...

    async def status(self, *, bot: BotRecord, chat_id: str) -> dict[str, Any]: ...

    async def attach_file(self, *, chat_id: str, path: Path, media_type: str, label: str) -> bool: ...

    # The command layer below reads the runtime through these. A runner that
    # cannot answer one of them raises, and the bot says so in one line instead
    # of dropping the command.

    async def providers(self, *, chat_id: str) -> list[str]: ...

    async def memory(self, *, chat_id: str) -> dict[str, Any]: ...

    async def remember(self, *, chat_id: str, text: str) -> str: ...

    async def forget(self, *, chat_id: str, node_id: str) -> bool: ...

    async def files(self, *, chat_id: str) -> list[str]: ...

    async def history(self, *, chat_id: str, limit: int = 20) -> list[dict[str, str]]:
        """The conversation's own messages, the same ones the desktop window shows."""

    async def clear_workspace(self, *, chat_id: str) -> int: ...

    async def delete_conversation(self, chat_id: str) -> bool: ...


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
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("aira.bots"))
    status_state: BotStatus = field(init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False)
    _offset: int = field(default=0, init=False)
    _sinks: dict[str, TelegramSink] = field(default_factory=dict, init=False)
    _stopping: bool = field(default=False, init=False)
    _pending: dict[str, tuple[int, str]] = field(default_factory=dict, init=False)
    _counter: int = field(default=0, init=False)
    _retry_events: dict[str, asyncio.Event] = field(default_factory=dict, init=False)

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
        is_group = str(chat.get("type") or "private") in {"group", "supergroup"}
        chat_id = self._chat_id(telegram_chat_id, sender_id, group=is_group)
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

        if is_group and self.record.group_reply_mode != "every-message":
            if not self._addressed_in_group(message, text):
                # Two people talking to each other in a group is not a request.
                # The bot answers when it is named, when someone replies to one
                # of its messages, or when the message is a command.
                self.logger.info("bot_group_not_addressed", extra={"bot_id": self.record.bot_id, "chat": telegram_chat_id})
                return
            text = _strip_mention(text, self.record.username)

        command = _command_name(text)
        if command and await self._dispatch_command(
            command, text, telegram_chat_id, sender_id, chat_id, is_group=is_group
        ):
            return

        attachment = await self._attachment_for(message, telegram_chat_id, chat_id)
        if attachment is not None and not text:
            text = "Analyse the file I just sent."
        if not text and attachment is None:
            if message.get("voice") or message.get("audio"):
                # The download failed (Telegram refused the file, or the socket
                # dropped); say so rather than answering nothing.
                await self._reply(
                    telegram_chat_id,
                    "That voice note could not be downloaded from Telegram. Send it again, or type what it says.",
                )
            return

        await self._run(telegram_chat_id, chat_id, text)

    # -- commands -----------------------------------------------------------
    async def _dispatch_command(
        self, command: str, text: str, telegram_chat_id: int, sender_id: int, chat_id: str, *, is_group: bool = False
    ) -> bool:
        """Answer the commands that belong to the chat-app side.

        Returns False for anything else, so Aira's own command router handles it
        exactly as it does in the desktop window.
        """
        argument = text.strip().partition(" ")[2].strip()
        if command in {"admins", "whois", "leave"}:
            await self._group_command(command, argument, telegram_chat_id, sender_id, is_group=is_group)
            return True
        if command in {"start", "help"}:
            await self._reply(
                telegram_chat_id,
                render_help(
                    self.record.name,
                    self.record.agent_name,
                    self.runner.commands(),
                    command_specs(),
                ),
            )
            return True
        if command == "status":
            await self._reply(telegram_chat_id, render_status(await self._status_payload(telegram_chat_id, chat_id)))
            return True
        if command == "whoami":
            await self._reply(telegram_chat_id, f"Your Telegram user id is <code>{sender_id}</code>.")
            return True
        if command == "stop":
            if chat_id in self._sinks:
                await self.runner.cancel(chat_id)
                await self._reply(telegram_chat_id, "Stopping.")
            else:
                await self._reply(telegram_chat_id, "Nothing is running.")
            return True
        if command == "providers":
            try:
                models = await self.runner.providers(chat_id=chat_id)
            except Exception as error:  # noqa: BLE001 - report, never drop the command
                await self._reply(telegram_chat_id, _command_failed("providers", error))
                return True
            await self._reply(
                telegram_chat_id,
                render_list("Models", models, "No provider is configured yet. Add one in Aira under Providers."),
            )
            return True
        if command == "memory":
            summary = await self._memory_summary(telegram_chat_id, chat_id)
            if summary is None:
                return True
            await self._reply(telegram_chat_id, render_memory(summary["entries"], summary["total"]))
            return True
        if command == "remember":
            if not argument:
                await self._reply(telegram_chat_id, "Send /remember followed by what to keep.")
                return True
            try:
                path = await self.runner.remember(chat_id=chat_id, text=argument)
            except Exception as error:  # noqa: BLE001
                await self._reply(telegram_chat_id, _command_failed("remember", error))
                return True
            await self._reply(telegram_chat_id, f"Saved to memory as <code>{escape_html(path)}</code>.")
            return True
        if command == "forget":
            summary = await self._memory_summary(telegram_chat_id, chat_id)
            if summary is None:
                return True
            if not argument:
                await self._reply(
                    telegram_chat_id,
                    render_memory(summary["entries"], summary["total"]),
                )
                return True
            entries = summary["entries"]
            try:
                index = int(argument.split()[0])
            except ValueError:
                await self._reply(telegram_chat_id, "Send /forget followed by the number of the entry.")
                return True
            if index < 1 or index > len(entries):
                await self._reply(telegram_chat_id, f"Use a number between 1 and {len(entries)}.")
                return True
            node_id = entries[index - 1].get("node_id", "")
            try:
                archived = await self.runner.forget(chat_id=chat_id, node_id=node_id)
            except Exception as error:  # noqa: BLE001
                await self._reply(telegram_chat_id, _command_failed("forget", error))
                return True
            path = escape_html(entries[index - 1].get("path", ""))
            await self._reply(
                telegram_chat_id,
                f"Archived <code>{path}</code>." if archived else "That entry was already archived.",
            )
            return True
        if command == "files":
            try:
                files = await self.runner.files(chat_id=chat_id)
            except Exception as error:  # noqa: BLE001
                await self._reply(telegram_chat_id, _command_failed("files", error))
                return True
            await self._reply(
                telegram_chat_id,
                render_list("Workspace files", files, "This chat's workspace is empty."),
            )
            return True
        if command == "cleanworkspace":
            await self._ask_confirm(
                telegram_chat_id,
                "cleanworkspace",
                "Delete every file in this chat's workspace?",
                yes="Delete files",
            )
            return True
        if command == "history":
            await self._reply(telegram_chat_id, render_history(await self._history(chat_id, argument)))
            return True
        if command == "delete":
            await self._ask_confirm(
                telegram_chat_id,
                "delete",
                "Delete this conversation and its whole history?",
                yes="Delete chat",
            )
            return True
        if command in RETIRED_COMMANDS:
            await self._reply(telegram_chat_id, render_retired(command))
            return True
        return False

    async def _group_command(
        self, command: str, argument: str, telegram_chat_id: int, sender_id: int, *, is_group: bool
    ) -> None:
        """Who runs this group, who someone is, and how the bot leaves it.

        A bot that cannot answer these is a bot the user has to go and fix by hand
        in Telegram. Everything here is Telegram's own group state, read live, not
        a copy the host keeps.
        """
        if not is_group:
            await self._reply(
                telegram_chat_id,
                f"/{command} is a group command. Add this bot to a group and ask again.",
            )
            return
        if command == "leave":
            await self._ask_confirm(
                telegram_chat_id,
                "leave",
                "Leave this group? The bot stops receiving its messages.",
                yes="Leave",
            )
            return
        try:
            if command == "whois":
                if not argument.isdigit():
                    await self._reply(
                        telegram_chat_id,
                        "Give the person's numeric Telegram id: /whois 123456789. "
                        f"Yours is <code>{sender_id}</code>.",
                    )
                    return
                member = await self.api.get_chat_member(telegram_chat_id, int(argument))
                await self._reply(telegram_chat_id, render_member_status(member))
                return
            members = await self.api.get_chat_administrators(telegram_chat_id)
            try:
                count = await self.api.get_chat_member_count(telegram_chat_id)
            except TelegramError:
                # The admins are still worth reporting without a count.
                count = len(members)
            await self._reply(telegram_chat_id, render_administrators(members, count))
        except TelegramError as error:
            if "not enough rights" in error.description.lower() or error.code == 403:
                await self._reply(
                    telegram_chat_id,
                    "Telegram will not tell me about this group: the bot needs to be an administrator to read its members.",
                )
                return
            await self._reply(telegram_chat_id, _command_failed(command, error))

    async def _memory_summary(self, telegram_chat_id: int, chat_id: str) -> dict[str, Any] | None:
        try:
            summary = await self.runner.memory(chat_id=chat_id)
        except Exception as error:  # noqa: BLE001
            await self._reply(telegram_chat_id, _command_failed("memory", error))
            return None
        entries = list(summary.get("entries") or [])
        return {"entries": entries, "total": int(summary.get("total") or len(entries))}

    async def _history(self, chat_id: str, argument: str) -> list[str]:
        """The conversation's own stored messages, not a second log of them.

        Reading the chat's history through the runner keeps /history identical to
        what the desktop window shows, and it stays inside one sender's
        conversation when the bot is in a group.
        """
        try:
            count = max(1, min(int(argument.split()[0]), 20)) if argument else 6
        except ValueError:
            count = 6
        try:
            messages = await self.runner.history(chat_id=chat_id, limit=count * 2)
        except Exception:  # noqa: BLE001 - history is a convenience, not the turn
            return []
        lines: list[str] = []
        for message in messages[-count:]:
            text = " ".join(str(message.get("text") or "").split())[:160]
            if not text:
                continue
            role = str(message.get("role") or "")
            stamp = str(message.get("at") or "")
            direction = "→" if role == "user" else "←"
            lines.append(f"{stamp} {direction} {text}".strip())
        return lines

    async def _ask_confirm(self, telegram_chat_id: int, action: str, question: str, *, yes: str) -> None:
        self._counter += 1
        token = f"{self._counter:x}"
        self._pending[token] = (telegram_chat_id, action)
        try:
            await self.api.send_message(
                telegram_chat_id,
                f"<b>Confirm</b>\n{escape_html(question)}",
                reply_markup=confirm_keyboard(token, yes=yes),
            )
        except TelegramError as error:
            self._log("out", "sendMessage", {"error": redact_for_log(str(error), limit=300)})

    async def _resolve_confirm(self, data: str, telegram_chat_id: int, chat_id: str) -> bool:
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != CONFIRM_PREFIX:
            return False
        pending = self._pending.pop(parts[1], None)
        if pending is None or pending[0] != telegram_chat_id:
            return True
        action = pending[1]
        if parts[2] != "yes":
            await self._reply(telegram_chat_id, "Cancelled.")
            return True
        if action == "leave":
            try:
                left = await self.api.leave_chat(telegram_chat_id)
            except TelegramError as error:
                await self._reply(telegram_chat_id, _command_failed("leave", error))
                return True
            if left:
                # Nothing more can be said in the chat it just left.
                self._log("out", "leaveChat", {"chat_id": telegram_chat_id})
            else:
                await self._reply(telegram_chat_id, "Telegram did not let the bot leave this group.")
            return True
        if action == "cleanworkspace":
            try:
                removed = await self.runner.clear_workspace(chat_id=chat_id)
            except Exception as error:  # noqa: BLE001
                await self._reply(telegram_chat_id, _command_failed("cleanworkspace", error))
                return True
            noun = "file" if removed == 1 else "files"
            await self._reply(telegram_chat_id, f"Deleted {removed} {noun} from this chat's workspace.")
            return True
        if action == "delete":
            try:
                removed = await self.runner.delete_conversation(chat_id)
            except Exception as error:  # noqa: BLE001
                await self._reply(telegram_chat_id, _command_failed("delete", error))
                return True
            self._sinks.pop(chat_id, None)
            self._locks.pop(chat_id, None)
            await self._reply(
                telegram_chat_id,
                "Deleted. Send a message to start a new conversation." if removed else "There was no conversation to delete.",
            )
            return True
        return True

    async def _on_callback(self, query: dict[str, Any]) -> None:
        data = str(query.get("data") or "")
        message = query.get("message") if isinstance(query.get("message"), dict) else {}
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        telegram_chat_id = int(chat.get("id") or 0)
        sender = query.get("from") if isinstance(query.get("from"), dict) else {}
        sender_id = int(sender.get("id") or 0)
        await self.api.answer_callback_query(str(query.get("id") or ""))
        # The same gate a message gets: a bot with no owner id saved answers
        # nobody, and a button press is a way to answer.
        if not self.record.owner_ids or sender_id not in self.record.owner_ids:
            return
        is_group = str(chat.get("type") or "private") in {"group", "supergroup"}
        chat_id = self._chat_id(telegram_chat_id, sender_id, group=is_group)
        if data.startswith(f"{CONFIRM_PREFIX}:"):
            await self._resolve_confirm(data, telegram_chat_id, chat_id)
            return
        if data == RETRY_CALLBACK:
            # A rate-limit countdown outlives the sink that started it.
            event = self._retry_events.get(chat_id)
            if event is not None:
                event.set()
            return
        sink = self._sinks.get(chat_id)
        resolved = sink.resolve_callback(data) if sink is not None else None
        if resolved is None:
            return
        action, payload = resolved
        if action == "stop":
            await self.runner.cancel(chat_id)
            event = self._retry_events.get(chat_id)
            if event is not None:
                event.set()
            return
        if action == "retry":
            event = self._retry_events.get(chat_id)
            if event is not None:
                event.set()
            return
        block_id, answer = payload
        await sink.on_block_answer(block_id, answer)  # type: ignore[union-attr]
    # -- one turn -----------------------------------------------------------
    async def _run(self, telegram_chat_id: int, chat_id: str, text: str, attempt: int = 0) -> None:
        # One run per conversation is the bridge's own gate (chat_runs): a second
        # message while one is in flight comes back as the bridge's "busy" error,
        # which the sink shows as rika's "Another task is already running" line.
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
        produced: list[Path] = []
        try:
            produced = await self.runner.run_turn(bot=self.record, chat_id=chat_id, text=text, sink=sink) or []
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
            await self._deliver_files(telegram_chat_id, produced)
            self.status_state = _with(self.status_state, messages_out=self.status_state.messages_out + 1)
            self._log(
                "out",
                "message",
                {"chat_id": telegram_chat_id, "text": redact_for_log(sink.final_text, limit=500)},
            )
        if attempt == 0 and sink.rate_limited:
            wait = min(sink.retry_after_seconds or RETRY_SECONDS, MAX_RETRY_SECONDS)
            if await self._countdown_retry(telegram_chat_id, chat_id, message_id, wait):
                await self._run(telegram_chat_id, chat_id, text, attempt=attempt + 1)

    async def _countdown_retry(self, telegram_chat_id: int, chat_id: str, message_id: int, seconds: int = RETRY_SECONDS) -> bool:
        """rika's rate-limit countdown: say what happened, count down, then retry.

        Returns True when the turn should be retried, False when the owner stopped
        it. "Retry now" ends the wait early; the same button rika offered.
        """
        event = asyncio.Event()
        self._retry_events[chat_id] = event
        self.logger.info("bot_rate_limited", extra={"bot_id": self.record.bot_id})
        remaining = max(1, seconds)
        try:
            while remaining > 0:
                try:
                    await self.api.edit_message_text(
                        telegram_chat_id,
                        message_id,
                        f"<b>{escape_html(self.record.agent_name)}</b> is rate limited.\n"
                        f"Retrying in {remaining}s.",
                        reply_markup=retry_keyboard(),
                    )
                except TelegramError as error:
                    if error.code == 429 or error.retry_after:
                        # Telegram itself is rate limiting the countdown edits.
                        # Counting down at one per second would only deepen it, so
                        # the wait skips ahead by exactly what it asked for.
                        remaining = max(0, remaining - int(error.retry_after or 1))
                try:
                    await asyncio.wait_for(event.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    remaining -= 1
                    continue
                # "Retry now": say so before the next turn replaces the bubble, so
                # the button never looks like it did nothing.
                try:
                    await self.api.edit_message_text(
                        telegram_chat_id,
                        message_id,
                        f"<b>{escape_html(self.record.agent_name)}</b> is retrying now…",
                        reply_markup=stop_keyboard(),
                    )
                except TelegramError:
                    pass
                return True
            return True
        finally:
            self._retry_events.pop(chat_id, None)

    async def _deliver_files(self, telegram_chat_id: int, produced: list[Path]) -> None:
        """Send the files a turn produced back to the chat, as rika's __SEND_FILE__ did."""
        for path in produced[:MAX_DELIVERED_FILES]:
            try:
                await self.api.send_document(telegram_chat_id, Path(path), caption=Path(path).name)
                self._log("out", "sendDocument", {"chat_id": telegram_chat_id, "name": Path(path).name})
            except TelegramError as error:
                self._log("out", "sendDocument", {"error": redact_for_log(str(error), limit=300)})
            except OSError as error:
                self._log("out", "sendDocument", {"error": type(error).__name__})

    def _answer_block(self, chat_id: str) -> Callable[[str, Any], Awaitable[None]]:
        async def _answer(block_id: str, answer: Any) -> None:
            await self.runner.answer_block(chat_id, block_id, answer)

        return _answer

    # -- attachments --------------------------------------------------------
    async def _attachment_for(self, message: dict[str, Any], telegram_chat_id: int, chat_id: str) -> Path | None:
        document = message.get("document") if isinstance(message.get("document"), dict) else None
        photos = message.get("photo") if isinstance(message.get("photo"), list) else None
        if document is not None:
            name = str(document.get("file_name") or "upload.bin")
            size = int(document.get("file_size") or 0)
            if size > MAX_TELEGRAM_DOCUMENT_BYTES:
                await self._reply(telegram_chat_id, "That file is larger than the 2 MB Aira accepts from Telegram.")
                return None
            # Whether a file is inlined, converted from PDF or described as a
            # picture is the bridge's decision, exactly as for a desktop pick.
            return await self._download_attachment(
                chat_id, telegram_chat_id, str(document.get("file_id") or ""), name, str(document.get("mime_type") or "")
            )
        voice = message.get("voice") if isinstance(message.get("voice"), dict) else None
        if voice is not None:
            size = int(voice.get("file_size") or 0)
            if size > MAX_TELEGRAM_DOCUMENT_BYTES:
                await self._reply(telegram_chat_id, "That voice note is larger than the 2 MB Aira accepts from Telegram.")
                return None
            # Telegram records voice notes as Ogg/Opus; the bridge writes them down.
            return await self._download_attachment(
                chat_id,
                telegram_chat_id,
                str(voice.get("file_id") or ""),
                "voice-note.ogg",
                str(voice.get("mime_type") or "audio/ogg"),
            )
        audio = message.get("audio") if isinstance(message.get("audio"), dict) else None
        if audio is not None:
            size = int(audio.get("file_size") or 0)
            if size > MAX_TELEGRAM_DOCUMENT_BYTES:
                await self._reply(telegram_chat_id, "That recording is larger than the 2 MB Aira accepts from Telegram.")
                return None
            return await self._download_attachment(
                chat_id,
                telegram_chat_id,
                str(audio.get("file_id") or ""),
                str(audio.get("file_name") or "recording.mp3"),
                str(audio.get("mime_type") or "audio/mpeg"),
            )
        if photos:
            largest = max(photos, key=lambda item: int(item.get("file_size") or 0)) if photos else None
            if isinstance(largest, dict):
                return await self._download_attachment(
                    chat_id, telegram_chat_id, str(largest.get("file_id") or ""), "photo.jpg", "image/jpeg"
                )
        return None

    async def _download_attachment(
        self, chat_id: str, telegram_chat_id: int, file_id: str, name: str, media_type: str
    ) -> Path | None:
        if not file_id:
            return None
        try:
            remote = await self.api.get_file(file_id)
            data = await self.api.adownload(remote.file_path, limit_bytes=MAX_TELEGRAM_DOCUMENT_BYTES)
        except TelegramError as error:
            await self._reply(telegram_chat_id, f"Could not download that file: {redact_for_log(str(error), limit=200)}")
            return None
        # One directory per conversation, one uniquely named file per message: a
        # second upload called notes.md must not overwrite the file an earlier
        # turn is still reading, and a bot chat's uploads belong in one place the
        # host owns rather than loose in the system temp directory.
        target_dir = Path(tempfile.gettempdir()) / f"aira-bot-{chat_id}"
        try:
            target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            target = target_dir / f"{uuid4().hex[:12]}-{Path(name).name}"
            target.write_bytes(data)
        except OSError:
            return None
        self._prune_uploads(target_dir)
        attached = await self.runner.attach_file(chat_id=chat_id, path=target, media_type=media_type, label=Path(name).name)
        if not attached:
            await self._reply(telegram_chat_id, "That file could not be attached to the conversation.")
            return None
        return target

    @staticmethod
    def _prune_uploads(directory: Path) -> None:
        """Keep only the newest uploads in a conversation's directory."""
        try:
            uploads = sorted(
                (item for item in directory.iterdir() if item.is_file()),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for stale in uploads[MAX_KEPT_UPLOADS:]:
            try:
                stale.unlink()
            except OSError:
                continue

    # -- helpers ------------------------------------------------------------
    def would_answer_in_group(self, text: str) -> bool:
        """Whether this bot would answer ``text`` in a group, as the console shows it."""
        if self.record.group_reply_mode == "every-message":
            return True
        return self._addressed_in_group({}, text)

    def _addressed_in_group(self, message: dict[str, Any], text: str) -> bool:
        """Whether a group message is meant for the bot.

        A bot added to a group hears everything once its privacy mode is off or
        it is an admin, so answering every message would have it reply to two
        colleagues talking to each other. Being named, being replied to, or being
        commanded are the three ways a person actually addresses it.
        """
        username = (self.record.username or "").lower()
        if username and f"@{username}" in text.lower():
            return True
        reply = message.get("reply_to_message")
        if isinstance(reply, dict):
            author = reply.get("from") if isinstance(reply.get("from"), dict) else {}
            if bool(author.get("is_bot")) and str(author.get("username") or "").lower() == username:
                return True
        return text.startswith("/")

    def _chat_id(self, telegram_chat_id: int, sender_id: int = 0, *, group: bool = False) -> str:
        """The Aira conversation a Telegram message belongs to.

        In a private chat the conversation is the chat. In a group it is the
        sender's conversation *inside* that chat, so two people in one group
        never share history and the agent never mixes them up. Replies still go
        to the group; only the history is per person.
        """
        base = f"bot-{self.record.bot_id}-{telegram_chat_id}"
        return f"{base}-{sender_id}" if group and sender_id else base

    async def _status_payload(self, telegram_chat_id: int, chat_id: str) -> dict[str, Any]:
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


def _command_failed(name: str, error: Exception) -> str:
    """One line for a command the runtime could not answer, never a traceback."""
    return f"/{escape_html(name)} is not available right now ({escape_html(type(error).__name__)})."


def _addressed_in_group_text(text: str, username: str) -> bool:
    """Whether ``text`` addresses the bot, when all that is known is the text."""
    username = (username or "").lower()
    if username and f"@{username}" in text.lower():
        return True
    return text.startswith("/")


def _strip_mention(text: str, username: str) -> str:
    """Drop the bot's own @name, so the agent reads the sentence and not the ping."""
    if not username:
        return text
    stripped = re.sub(rf"@{re.escape(username)}\b", " ", text, flags=re.IGNORECASE)
    return " ".join(stripped.split())


def _command_name(text: str) -> str:
    candidate = text.strip()
    if not candidate.startswith("/"):
        return ""
    name = candidate[1:].split()[0] if len(candidate) > 1 else ""
    return name.split("@", 1)[0].lower()


__all__ = ["BotHost", "BotRunner", "BotLogWriter", "RecordingSink"]
