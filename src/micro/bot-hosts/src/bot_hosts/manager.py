"""Bot host lifecycle: start what is enabled, stop what is not, test without sending.

The manager owns one :class:`BotHost` per enabled bot record. It never holds a
raw token: the token is resolved from a credential reference for the lifetime of
a host, and a bot whose token cannot be resolved is reported as failed instead
of silently disappearing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, Protocol

from .host import BotHost, BotRunner
from .models import BotLogEntry, BotRecord, BotStatus
from .render import WorkBubble
from .sink import RecordingSink
from .store import BotStore
from .telegram import TelegramBotApi


class TokenResolver(Protocol):
    def __call__(self, reference: str) -> str: ...


@dataclass
class BotHostManager:
    """Reconcile stored bot records with running hosts."""

    store: BotStore
    runner: BotRunner
    resolve_token: TokenResolver
    api_factory: Callable[[str], TelegramBotApi] = TelegramBotApi
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("aira.bots"))
    poll_timeout: int = 25
    throttle: float = 0.8
    hosts: dict[str, BotHost] = field(default_factory=dict, init=False)
    failures: dict[str, str] = field(default_factory=dict, init=False)

    # -- lifecycle ----------------------------------------------------------
    async def sync(self) -> None:
        """Start every enabled bot, stop disabled or deleted ones."""
        records = {record.bot_id: record for record in self.store.list_bots()}
        for bot_id in list(self.hosts):
            record = records.get(bot_id)
            if record is None or not record.enabled:
                await self.stop_bot(bot_id)
        for record in records.values():
            if not record.enabled:
                continue
            existing = self.hosts.get(record.bot_id)
            if existing is not None and existing.record == record:
                continue
            if existing is not None:
                await self.stop_bot(record.bot_id)
            await self.start_bot(record)

    async def start_bot(self, record: BotRecord) -> BotHost | None:
        existing = self.hosts.get(record.bot_id)
        if existing is not None:
            # Starting a bot that is already running is not an error, and it must
            # not leave a second poller behind: the old host would keep
            # long-polling the same token (Telegram answers 409 to both), and the
            # manager would hold no reference to stop it. An edited record still
            # needs a new host, which is what a restart is.
            if existing.record == record:
                return existing
            await self.stop_bot(record.bot_id)
        self.failures.pop(record.bot_id, None)
        try:
            token = self.resolve_token(record.token_reference)
        except Exception as error:  # noqa: BLE001 - an unresolvable token is a status, not a crash
            message = f"the bot token is unavailable ({type(error).__name__})"
            self.failures[record.bot_id] = message
            self.logger.warning("bot_token_unavailable", extra={"bot_id": record.bot_id})
            return None
        host = BotHost(
            record=record,
            api=self.api_factory(token),
            runner=self.runner,
            store=self.store,
            poll_timeout=self.poll_timeout,
            throttle=self.throttle,
            logger=self.logger,
        )
        await host.start()
        self.hosts[record.bot_id] = host
        return host

    async def stop_bot(self, bot_id: str) -> bool:
        host = self.hosts.pop(bot_id, None)
        if host is None:
            return False
        await host.stop()
        return True

    async def restart_bot(self, record: BotRecord) -> BotHost | None:
        await self.stop_bot(record.bot_id)
        if not record.enabled:
            return None
        return await self.start_bot(record)

    def refresh_bot(self, record: BotRecord) -> bool:
        """Apply an edited record to a running host without restarting it.

        A restart stops the host, and stopping cancels every turn it is writing,
        so renaming a bot would end an answer mid-sentence. Everything the host
        reads while handling a message (owners, group mode, instruction, skills)
        comes from its record, so replacing that record is enough. Returns whether
        a host was there to refresh.
        """
        host = self.hosts.get(record.bot_id)
        if host is None:
            return False
        host.record = record
        return True

    async def shutdown(self) -> None:
        for bot_id in list(self.hosts):
            await self.stop_bot(bot_id)

    # -- reporting ----------------------------------------------------------
    def status_for(self, bot_id: str) -> BotStatus:
        host = self.hosts.get(bot_id)
        if host is not None:
            return host.status()
        if bot_id in self.failures:
            return BotStatus(bot_id=bot_id, state="error", last_error=self.failures[bot_id])
        return BotStatus(bot_id=bot_id, state="stopped")

    def statuses(self) -> dict[str, BotStatus]:
        return {record.bot_id: self.status_for(record.bot_id) for record in self.store.list_bots()}

    # -- test console -------------------------------------------------------
    async def test_turn(
        self, record: BotRecord, text: str, *, chat_id: str | None = None, as_group: bool = False
    ) -> tuple[BotLogEntry, ...]:
        """Run one real turn and capture what Telegram would have received.

        Nothing is sent to Telegram and nothing is counted against the bot's
        message stats: the console exists to show the real pipeline's output
        before an owner id is saved.
        """
        chat = chat_id or f"bot-{record.bot_id}-test"
        sink = RecordingSink(
            api=None,  # type: ignore[arg-type] - recording sinks never call the API
            chat_id=0,
            message_id=0,
            bubble=WorkBubble(agent_name=record.agent_name),
            on_block_answer=_noop_answer,
            throttle=0.0,
        )
        now = datetime.now(UTC)
        entries: list[BotLogEntry] = [
            BotLogEntry(log_id=f"test-in-{now.timestamp():.6f}", bot_id=record.bot_id, direction="in",
                        method="test console", payload={"text": text[:500], "group": as_group}, at=now)
        ]
        if as_group:
            # The console has to answer the same question a group does, or it
            # teaches the user something the bot will not do.
            from .host import _addressed_in_group_text, _strip_mention

            addressed = record.group_reply_mode == "every-message" or _addressed_in_group_text(
                text, record.username
            )
            if not addressed:
                entries.append(
                    BotLogEntry(
                        log_id=f"test-out-{now.timestamp():.6f}-ignored",
                        bot_id=record.bot_id,
                        direction="out",
                        method="test ignored",
                        payload={
                            "text": (
                                f"In a group this message is ignored: the bot answers only when it is named "
                                f"(@{record.username}), replied to, or commanded. Set the bot to answer every "
                                "group message to change that."
                            )
                        },
                        at=datetime.now(UTC),
                    )
                )
                return tuple(entries)
            text = _strip_mention(text, record.username)
        try:
            await self.runner.run_turn(bot=record, chat_id=chat, text=text, sink=sink)
        except Exception as error:  # noqa: BLE001 - the console reports failures as text
            sink.failure = f"{type(error).__name__}: {error}"
        await sink.finish()
        for index, message in enumerate(sink.messages):
            entries.append(
                BotLogEntry(
                    log_id=f"test-out-{now.timestamp():.6f}-{index}",
                    bot_id=record.bot_id,
                    direction="out",
                    method="test reply",
                    payload={"text": message[:2000]},
                    at=datetime.now(UTC),
                )
            )
        return tuple(entries)


async def _noop_answer(_block_id: str, _answer: Any) -> None:
    return None


__all__ = ["BotHostManager", "TokenResolver"]
