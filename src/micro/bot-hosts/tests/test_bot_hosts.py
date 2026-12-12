"""Behaviour tests for the bot host package.

The host is exercised against a fake Bot API, so these run with no network and
no Telegram account, and they assert the behaviour rika has on Telegram: an
owner gate, one edited message per run, a stop button, and commands.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from bot_hosts import (
    BotHost,
    BotHostManager,
    BotLogEntry,
    BotRecord,
    InMemoryBotStore,
    RecordingSink,
    TelegramBotApi,
    TelegramError,
    WorkBubble,
    markdown_to_telegram_html,
    normalize_owner_ids,
    normalize_username,
    redact_for_log,
    render_help,
    split_html,
    validate_token,
)
from bot_hosts.commands import CONFIRM_PREFIX
from bot_hosts.models import BotValidationError, mask_token
from bot_hosts.render import escape_html
from bot_hosts.sink import TelegramSink, stop_keyboard


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeApi:
    """Stands in for TelegramBotApi and records every call."""

    def __init__(self, updates: list[dict[str, Any]] | None = None) -> None:
        self.updates = updates or []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._next_message_id = 100
        self.edits: list[str] = []
        self.messages: list[str] = []

    async def get_updates(self, *, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        self.calls.append(("getUpdates", {"offset": offset, "timeout": timeout}))
        if not self.updates:
            await asyncio.sleep(0)
            raise asyncio.CancelledError
        batch, self.updates = self.updates, []
        return batch

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("sendMessage", {"chat_id": chat_id, "text": text, **kwargs}))
        self.messages.append(text)
        self._next_message_id += 1
        return {"message_id": self._next_message_id}

    async def edit_message_text(self, chat_id: int, message_id: int, text: str, **kwargs: Any) -> bool:
        self.calls.append(("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text, **kwargs}))
        self.edits.append(text)
        return True

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        self.calls.append(("sendChatAction", {"chat_id": chat_id, "action": action}))

    async def answer_callback_query(self, callback_query_id: str, *, text: str | None = None) -> None:
        self.calls.append(("answerCallbackQuery", {"id": callback_query_id}))

    async def get_file(self, file_id: str) -> Any:
        raise TelegramError("getFile", "not used in this test")

    async def adownload(self, remote_path: str, *, limit_bytes: int) -> bytes:
        return b""

    async def send_document(self, chat_id: int, path: Path, *, caption: str | None = None) -> None:
        self.calls.append(("sendDocument", {"chat_id": chat_id, "caption": caption}))

    # -- group administration ------------------------------------------------
    administrators: list[dict[str, Any]] = []
    member_count: int = 0
    member_status: dict[str, Any] = {}

    async def get_chat_member_count(self, chat_id: int) -> int:
        self.calls.append(("getChatMemberCount", {"chat_id": chat_id}))
        return self.member_count

    async def get_chat_administrators(self, chat_id: int) -> list[dict[str, Any]]:
        self.calls.append(("getChatAdministrators", {"chat_id": chat_id}))
        return self.administrators

    async def get_chat_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        self.calls.append(("getChatMember", {"chat_id": chat_id, "user_id": user_id}))
        return self.member_status

    async def leave_chat(self, chat_id: int) -> bool:
        self.calls.append(("leaveChat", {"chat_id": chat_id}))
        return True


class FakeRunner:
    def __init__(self) -> None:
        self.turns: list[tuple[str, str]] = []
        self.cancelled: list[str] = []
        self.answers: list[tuple[str, str, Any]] = []
        self.attachments: list[tuple[str, str]] = []
        self.reply = "Here is the answer."
        self.frames: list[dict[str, Any]] = []
        self.remembered: list[str] = []
        self.forgotten: list[str] = []
        self.cleared: list[str] = []
        self.deleted: list[str] = []
        self.produced: list[Path] = []
        self.staged: list[Path] = []

    def commands(self) -> list[tuple[str, str, str]]:
        return [("model", "[model-id]", "Show or switch this chat's provider model.")]

    async def run_turn(self, *, bot: BotRecord, chat_id: str, text: str, sink: Any) -> list[Path]:
        self.turns.append((chat_id, text))
        for frame in self.frames:
            await sink.send_json(frame)
        await sink.send_json({"type": "message", "content": self.reply, "final": True, "chat_id": chat_id})
        return list(self.produced)

    async def cancel(self, chat_id: str) -> None:
        self.cancelled.append(chat_id)

    async def answer_block(self, chat_id: str, block_id: str, answer: Any) -> None:
        self.answers.append((chat_id, block_id, answer))

    async def status(self, *, bot: BotRecord, chat_id: str) -> dict[str, Any]:
        return {"model": "groq/llama-3.3-70b", "workspace": "/tmp/ws"}

    async def providers(self, *, chat_id: str) -> list[str]:
        return ["groq/llama-3.3-70b", "openai/gpt-4.1-mini"]

    async def memory(self, *, chat_id: str) -> dict[str, Any]:
        return {
            "entries": [
                {"node_id": "node-1", "path": "/profile/notes/one", "excerpt": ""},
                {"node_id": "node-2", "path": "/profile/notes/two", "excerpt": ""},
            ],
            "total": 2,
        }

    async def remember(self, *, chat_id: str, text: str) -> str:
        self.remembered.append(text)
        return "/profile/bot-notes/saved"

    async def forget(self, *, chat_id: str, node_id: str) -> bool:
        self.forgotten.append(node_id)
        return True

    async def files(self, *, chat_id: str) -> list[str]:
        return ["notes.md", "report.csv"]

    async def clear_workspace(self, *, chat_id: str) -> int:
        self.cleared.append(chat_id)
        return 3

    async def delete_conversation(self, chat_id: str) -> bool:
        self.deleted.append(chat_id)
        return True

    async def attach_file(self, *, chat_id: str, path: Path, media_type: str, label: str) -> bool:
        self.attachments.append((chat_id, label))
        self.staged.append(Path(path))
        return True

    async def history(self, *, chat_id: str, limit: int = 20) -> list[dict[str, str]]:
        return [
            {"role": "user", "text": "what is in my workspace", "at": "21:00"},
            {"role": "assistant", "text": "two files: notes.md and report.csv", "at": "21:01"},
        ][-limit:]


def make_record(**overrides: Any) -> BotRecord:
    values: dict[str, Any] = {
        "bot_id": "bot-test",
        "name": "Aira Test",
        "username": "aira_test_bot",
        "token_reference": "keyring://aira-desktop/bot-token-bot-test",
        "agent_name": "Aira",
        "owner_ids": (42,),
    }
    values.update(overrides)
    return BotRecord(**values)


def message_update(text: str, *, sender: int = 42, chat: int = 9001) -> dict[str, Any]:
    return {
        "update_id": 1,
        "message": {
            "message_id": 5,
            "date": 0,
            "text": text,
            "chat": {"id": chat, "type": "private"},
            "from": {"id": sender, "is_bot": False, "first_name": "Owner"},
        },
    }


# ---------------------------------------------------------------------------
# Records and validation
# ---------------------------------------------------------------------------


def test_record_validation_rules() -> None:
    assert normalize_username("@aira_test_bot") == "aira_test_bot"
    assert validate_token("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw") .startswith("123456789:")
    assert normalize_owner_ids("42, 43") == (42, 43)
    assert normalize_owner_ids("") == ()
    with pytest.raises(BotValidationError):
        normalize_username("no-suffix")
    with pytest.raises(BotValidationError):
        validate_token("not-a-token")
    with pytest.raises(BotValidationError):
        normalize_owner_ids("abc")


def test_token_masking_and_log_redaction() -> None:
    token = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
    masked = mask_token(token)
    assert "AAHdqTcv" not in masked
    assert masked.endswith(token[-4:])
    assert "<bot-token>" in redact_for_log(f"my token is {token}")
    assert redact_for_log("plain text") == "plain text"


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def test_markdown_is_escaped_and_formatted() -> None:
    rendered = markdown_to_telegram_html("**bold** and `code <x>` and [link](https://example.com)")
    assert "<b>bold</b>" in rendered
    assert "<code>code &lt;x&gt;</code>" in rendered
    assert '<a href="https://example.com">link</a>' in rendered
    assert escape_html("<script>") == "&lt;script&gt;"


def test_fenced_code_is_preserved_verbatim() -> None:
    rendered = markdown_to_telegram_html("look:\n```python\nprint('<hi>')\n```")
    assert "<pre><code class=\"language-python\">print('&lt;hi&gt;')</code></pre>" in rendered


def test_split_html_balances_tags() -> None:
    text = "<b>" + ("word " * 900) + "</b>"
    chunks = split_html(text, 500)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.count("<b>") == chunk.count("</b>")


def test_work_bubble_settles_into_a_work_log() -> None:
    bubble = WorkBubble(agent_name="Aira")
    bubble.tool_call("run_shell_command", "ls")
    bubble.tool_result("run_shell_command", ok=True)
    live = bubble.render_live()
    assert "Aira" in live
    bubble.set_final("Two files.")
    final = bubble.render_final()
    assert "[+]" in final
    assert "Two files." in final


def test_help_lists_bot_and_chat_commands() -> None:
    text = render_help("Aira Test", "Aira", [("model", "[model-id]", "Show the model.")])
    assert "/start" in text
    assert "/model [model-id]" in text


# ---------------------------------------------------------------------------
# The HTTP client, against a real local server
# ---------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, Any] = {}
    requests: list[tuple[str, dict[str, Any]]] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server contract
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"raw": raw[:80]}
        method = self.path.rsplit("/", 1)[-1]
        _Handler.requests.append((method, body))
        route = _Handler.routes.get(method, {"ok": True, "result": True})
        if route == 429:
            payload = {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 0}}
            status = 429
        else:
            payload, status = route, 200
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:  # noqa: N802 - http.server contract
        data = b"x" * 64
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture()
def fake_server() -> Any:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Handler.requests = []
    yield server
    server.shutdown()
    server.server_close()


def test_client_calls_the_bot_api(fake_server: Any) -> None:
    _Handler.routes = {"getUpdates": {"ok": True, "result": [{"update_id": 7}]}}
    api = TelegramBotApi("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
                         base_url=f"http://127.0.0.1:{fake_server.server_port}")
    updates = asyncio.run(api.get_updates(offset=3, timeout=1))
    assert updates == [{"update_id": 7}]
    method, body = _Handler.requests[-1]
    assert method == "getUpdates"
    assert body["offset"] == 3


def test_client_surfaces_telegram_errors_without_the_token(fake_server: Any) -> None:
    _Handler.routes = {"sendMessage": {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}}
    api = TelegramBotApi("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
                         base_url=f"http://127.0.0.1:{fake_server.server_port}")
    with pytest.raises(TelegramError) as caught:
        asyncio.run(api.send_message(1, "hello"))
    assert "blocked" in str(caught.value)
    assert "AAHdqTcv" not in str(caught.value)


def test_client_retries_once_after_a_rate_limit(fake_server: Any) -> None:
    _Handler.routes = {"getMe": 429}
    api = TelegramBotApi("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
                         base_url=f"http://127.0.0.1:{fake_server.server_port}",
                         sleeper=lambda _seconds: None)
    _Handler.routes = {"getMe": 429}
    with pytest.raises(TelegramError) as caught:
        asyncio.run(api.get_me())
    assert caught.value.code == 429
    assert len([call for call in _Handler.requests if call[0] == "getMe"]) == 2


# ---------------------------------------------------------------------------
# The host
# ---------------------------------------------------------------------------


def build_host(record: BotRecord, runner: FakeRunner, api: FakeApi) -> tuple[BotHost, InMemoryBotStore]:
    store = InMemoryBotStore()
    store.upsert_bot(record)
    host = BotHost(record=record, api=api, runner=runner, store=store, throttle=0.0)  # type: ignore[arg-type]
    return host, store


def test_stranger_gets_no_reply() -> None:
    runner, api = FakeRunner(), FakeApi()
    host, _store = build_host(make_record(), runner, api)
    asyncio.run(host._dispatch(message_update("hello", sender=999)))
    assert runner.turns == []
    assert api.messages == []


def test_pairing_mode_reports_the_sender_id() -> None:
    runner, api = FakeRunner(), FakeApi()
    host, _store = build_host(make_record(owner_ids=()), runner, api)
    asyncio.run(host._dispatch(message_update("hi", sender=555)))
    assert runner.turns == []
    assert any("555" in text for text in api.messages)


def test_start_and_status_are_answered_by_the_host() -> None:
    runner, api = FakeRunner(), FakeApi()
    host, _store = build_host(make_record(), runner, api)
    asyncio.run(host._dispatch(message_update("/start")))
    assert runner.turns == []
    assert any("/help" in text for text in api.messages)
    asyncio.run(host._dispatch(message_update("/status")))
    assert any("groq/llama-3.3-70b" in text for text in api.messages)


def test_a_message_runs_a_turn_in_one_edited_bubble() -> None:
    runner, api = FakeRunner(), FakeApi()
    runner.frames = [
        {"type": "tool_call", "name": "read_file", "arguments": {"path": "notes.md"}},
        {"type": "tool_result", "name": "read_file"},
    ]
    host, store = build_host(make_record(), runner, api)
    asyncio.run(host._dispatch(message_update("summarise notes.md")))
    assert runner.turns == [("bot-bot-test-9001", "summarise notes.md")]
    assert any("is thinking" in text for text in api.messages)
    assert api.edits, "the bubble should be edited in place"
    assert any("Here is the answer." in text for text in api.edits)
    assert api.calls[1][1].get("reply_markup") == stop_keyboard()
    logs = store.list_bot_logs("bot-test")
    assert {entry.direction for entry in logs} == {"in", "out"}


def test_stop_button_cancels_the_run() -> None:
    runner, api = FakeRunner(), FakeApi()
    host, _store = build_host(make_record(), runner, api)
    sink = TelegramSink(api=api, chat_id=9001, message_id=1, bubble=WorkBubble(), on_block_answer=_noop)
    host._sinks["bot-bot-test-9001"] = sink
    callback = {
        "id": "cb1",
        "data": "stop",
        "from": {"id": 42},
        "message": {"message_id": 1, "chat": {"id": 9001}},
    }
    asyncio.run(host._dispatch({"update_id": 2, "callback_query": callback}))
    assert runner.cancelled == ["bot-bot-test-9001"]


def test_a_confirm_block_becomes_buttons_and_reports_the_answer() -> None:
    runner, api = FakeRunner(), FakeApi()
    host, _store = build_host(make_record(), runner, api)
    sink = TelegramSink(
        api=api, chat_id=9001, message_id=1, bubble=WorkBubble(), on_block_answer=host._answer_block("bot-bot-test-9001")
    )
    host._sinks["bot-bot-test-9001"] = sink
    asyncio.run(
        sink.send_json(
            {
                "type": "block",
                "block": {
                    "id": "plan-confirm-1",
                    "type": "confirm",
                    "payload": {"prompt": "Approve this plan?", "confirm_label": "Approve plan", "cancel_label": "Revise"},
                },
            }
        )
    )
    keyboard = api.calls[-1][1]["reply_markup"]
    assert keyboard["inline_keyboard"][0][0]["text"] == "Approve plan"
    data = keyboard["inline_keyboard"][0][0]["callback_data"]
    callback = {"id": "cb2", "data": data, "from": {"id": 42}, "message": {"message_id": 1, "chat": {"id": 9001}}}
    asyncio.run(host._dispatch({"update_id": 3, "callback_query": callback}))
    assert runner.answers == [("bot-bot-test-9001", "plan-confirm-1", "approved")]


def test_second_message_while_running_gets_rikas_line() -> None:
    """The bridge owns the per-chat run gate; its busy error becomes rika's line."""
    runner, api = FakeRunner(), FakeApi()
    runner.frames = [{"type": "error", "error": {"code": "busy", "message": "This chat is already running."}}]
    host, _store = build_host(make_record(), runner, api)

    asyncio.run(host._dispatch(message_update("second")))
    assert any("Another task is already running. Please wait." in text for text in api.messages + api.edits)


def test_poll_loop_starts_and_reports_status() -> None:
    runner, api = FakeRunner(), FakeApi(updates=[message_update("hello")])
    host, _store = build_host(make_record(), runner, api)

    async def scenario() -> None:
        await host.start()
        await asyncio.sleep(0.05)
        await host.stop()

    asyncio.run(scenario())
    assert runner.turns == [("bot-bot-test-9001", "hello")]
    assert host.status().state == "stopped"


# ---------------------------------------------------------------------------
# The manager
# ---------------------------------------------------------------------------


def test_manager_starts_enabled_bots_and_reports_missing_tokens() -> None:
    store = InMemoryBotStore()
    store.upsert_bot(make_record())
    store.upsert_bot(make_record(bot_id="bot-off", enabled=False))
    runner = FakeRunner()

    def resolve(reference: str) -> str:
        if reference.endswith("bot-off"):
            raise KeyError(reference)
        return "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"

    manager = BotHostManager(store=store, runner=runner, resolve_token=resolve, api_factory=lambda token: FakeApi())

    async def scenario() -> None:
        await manager.sync()
        assert set(manager.hosts) == {"bot-test"}
        await manager.shutdown()

    asyncio.run(scenario())
    assert manager.status_for("bot-off").state == "stopped"
    assert manager.status_for("bot-test").state == "stopped"


def test_starting_a_running_bot_twice_leaves_one_host() -> None:
    """A second start must not leave the first host polling the same token.

    The Start button can be pressed twice, and the boot path starts every
    enabled bot on its own. A second host would answer the same updates, get a
    409 from Telegram, and be unreachable from the manager: the dictionary only
    holds the newest one.
    """
    store = InMemoryBotStore()
    record = make_record()
    store.upsert_bot(record)
    manager = BotHostManager(
        store=store,
        runner=FakeRunner(),
        resolve_token=lambda _ref: "123456789:token",
        api_factory=lambda token: FakeApi(),
    )

    async def scenario() -> tuple[Any, Any]:
        first = await manager.start_bot(record)
        second = await manager.start_bot(record)
        assert manager.hosts[record.bot_id] is first
        assert len(manager.hosts) == 1
        await manager.shutdown()
        return first, second

    first, second = asyncio.run(scenario())
    assert first is not None
    assert second is first


def test_refreshing_a_running_bot_keeps_its_turn() -> None:
    """An edited record reaches the live host without stopping it."""
    store = InMemoryBotStore()
    record = make_record()
    store.upsert_bot(record)
    runner = FakeRunner()
    manager = BotHostManager(
        store=store,
        runner=runner,
        resolve_token=lambda _ref: "123456789:token",
        api_factory=lambda token: FakeApi(),
    )

    async def scenario() -> None:
        host = await manager.start_bot(record)
        assert host is not None
        renamed = make_record(name="Renamed")
        assert manager.refresh_bot(renamed) is True
        assert manager.hosts[record.bot_id] is host
        assert host.record.name == "Renamed"
        assert runner.cancelled == []
        await manager.shutdown()

    asyncio.run(scenario())


def test_refreshing_a_stopped_bot_reports_nothing_to_refresh() -> None:
    store = InMemoryBotStore()
    record = make_record()
    store.upsert_bot(record)
    manager = BotHostManager(store=store, runner=FakeRunner(), resolve_token=lambda _ref: "123456789:token")
    assert manager.refresh_bot(record) is False


def test_manager_reports_an_unresolvable_token_as_an_error() -> None:
    store = InMemoryBotStore()
    store.upsert_bot(make_record())

    def resolve(_reference: str) -> str:
        raise RuntimeError("keyring unavailable")

    manager = BotHostManager(store=store, runner=FakeRunner(), resolve_token=resolve)

    async def scenario() -> None:
        await manager.sync()

    asyncio.run(scenario())
    status = manager.status_for("bot-test")
    assert status.state == "error"
    assert "unavailable" in status.last_error


def test_test_console_runs_the_real_pipeline_without_sending() -> None:
    store = InMemoryBotStore()
    record = make_record()
    store.upsert_bot(record)
    runner = FakeRunner()
    manager = BotHostManager(store=store, runner=runner, resolve_token=lambda _ref: "123456789:token")
    entries = asyncio.run(manager.test_turn(record, "hello there"))
    assert runner.turns == [("bot-bot-test-test", "hello there")]
    assert [entry.direction for entry in entries] == ["in", "out"]
    assert "Here is the answer." in entries[-1].payload["text"]


def test_recording_sink_keeps_the_final_text() -> None:
    sink = RecordingSink(api=None, chat_id=0, message_id=0, bubble=WorkBubble(), on_block_answer=_noop, throttle=0.0)  # type: ignore[arg-type]
    asyncio.run(sink.send_json({"type": "message_delta", "content": "partial "}))
    asyncio.run(sink.send_json({"type": "message", "content": "done", "final": True}))
    asyncio.run(sink.finish())
    assert "done" in sink.messages[-1]


async def _noop(_block_id: str, _answer: Any) -> None:
    return None


# ---------------------------------------------------------------------------
# The bot's own command layer
# ---------------------------------------------------------------------------


def _host_with(api: FakeApi, runner: FakeRunner, store: InMemoryBotStore | None = None) -> BotHost:
    return BotHost(
        record=make_record(),
        api=api,  # type: ignore[arg-type]
        runner=runner,  # type: ignore[arg-type]
        store=store or InMemoryBotStore(),
        clock=lambda: datetime(2026, 12, 10, 23, 0, tzinfo=UTC),
    )


def _send(host: BotHost, text: str, *, sender: int = 42) -> list[str]:
    async def scenario() -> None:
        await host._on_message(message_update(text, sender=sender)["message"])  # noqa: SLF001 - the handler under test

    asyncio.run(scenario())
    return host.api.messages  # type: ignore[attr-defined]


def test_help_lists_the_bot_commands_and_airas() -> None:
    host = _host_with(FakeApi(), FakeRunner())
    messages = _send(host, "/help")
    assert "/remember &lt;text&gt;" in messages[-1]
    assert "/model" in messages[-1]


def test_status_and_whoami_answer_locally() -> None:
    host = _host_with(FakeApi(), FakeRunner())
    assert "Connection" in _send(host, "/status")[-1]
    assert "42" in _send(host, "/whoami")[-1]


def test_remember_writes_through_to_memory() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    reply = _send(host, "/remember the deploy key rotates on fridays")[-1]
    assert runner.remembered == ["the deploy key rotates on fridays"]
    assert "/profile/bot-notes/saved" in reply


def test_forget_archives_the_numbered_entry() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    reply = _send(host, "/forget 2")[-1]
    assert runner.forgotten == ["node-2"]
    assert "Archived" in reply


def test_clean_workspace_needs_a_confirmation_callback() -> None:
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    _send(host, "/cleanworkspace")
    keyboard = api.calls[-1][1]["reply_markup"]["inline_keyboard"][0]
    assert runner.cleared == []
    token = keyboard[0]["callback_data"].split(":")[1]
    asyncio.run(host._on_callback({  # noqa: SLF001 - the handler under test
        "id": "cb1",
        "data": f"cmd:{token}:yes",
        "from": {"id": 42},
        "message": {"message_id": 9, "chat": {"id": 9001}},
    }))
    assert runner.cleared == ["bot-bot-test-9001"]
    assert "Deleted 3 files" in api.messages[-1]


def test_deleting_a_conversation_also_happens_on_confirmation() -> None:
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    _send(host, "/delete")
    token = api.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[1]
    asyncio.run(host._on_callback({  # noqa: SLF001
        "id": "cb2",
        "data": f"cmd:{token}:no",
        "from": {"id": 42},
        "message": {"message_id": 9, "chat": {"id": 9001}},
    }))
    assert runner.deleted == []
    assert api.messages[-1] == "Cancelled."


def test_retired_commands_explain_the_aira_equivalent() -> None:
    host = _host_with(FakeApi(), FakeRunner())
    reply = _send(host, "/addkey sk-123")[-1]
    assert "keyring" in reply
    assert "sk-123" not in reply


def test_unknown_commands_fall_through_to_airas_router() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    _send(host, "/model")
    assert runner.turns == [("bot-bot-test-9001", "/model")]


def test_files_a_turn_wrote_are_sent_back_to_the_chat(tmp_path: Path) -> None:
    produced = tmp_path / "report.csv"
    produced.write_text("a,b\n", encoding="utf-8")
    runner = FakeRunner()
    runner.produced = [produced]
    api = FakeApi()
    host = _host_with(api, runner)
    _send(host, "write me a csv")
    documents = [call for call in api.calls if call[0] == "sendDocument"]
    assert len(documents) == 1
    assert documents[0][1]["caption"] == "report.csv"


def test_a_rate_limited_turn_counts_down_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bot_hosts.host.RETRY_SECONDS", 1)
    runner = FakeRunner()
    runner.frames = [
        {"type": "message_failed", "error": {"code": "rate_limited", "message": "Provider is rate limited."}},
    ]
    api = FakeApi()
    host = _host_with(api, runner)
    _send(host, "hello")
    assert len(runner.turns) == 2
    assert any("rate limited" in text for text in api.edits)


def test_the_bridge_error_code_decides_a_rate_limit() -> None:
    """No prose sniffing: the bridge's own code and retry hint drive the countdown."""
    sink = TelegramSink(
        api=FakeApi(),
        chat_id=9001,
        message_id=100,
        bubble=WorkBubble(agent_name="Aira"),
        on_block_answer=_no_answer,
    )

    async def scenario() -> None:
        await sink.send_json({
            "type": "message_failed",
            "error": {"code": "rate_limited", "message": "Slow down.", "retry_after_seconds": 12},
        })
        await sink.send_json({"type": "error", "error": {"code": "authentication", "message": "Key rejected."}})

    asyncio.run(scenario())
    assert sink.retry_after_seconds == 12
    assert sink.failure_code == "authentication"
    assert sink.rate_limited is False


def test_history_comes_from_the_conversation_not_a_second_log() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    lines = asyncio.run(host._history("bot-bot-test-9001", ""))  # noqa: SLF001
    assert any("notes.md" in line for line in lines)
    assert lines[0].startswith("21:00 →")
    assert lines[-1].startswith("21:01 ←")


def test_a_text_document_is_handed_to_the_bridge_by_name() -> None:
    """Inlining is the bridge's call, so the host stops decoding files itself."""
    runner = FakeRunner()
    api = FakeApi()
    api.adownload = _downloadable  # type: ignore[method-assign]
    api.get_file = _remote_file  # type: ignore[method-assign]
    host = _host_with(api, runner)
    update = message_update("")
    update["message"]["document"] = {
        "file_id": "file-1",
        "file_name": "notes.md",
        "mime_type": "text/markdown",
        "file_size": 12,
    }
    asyncio.run(host._dispatch(update))
    assert runner.attachments == [("bot-bot-test-9001", "notes.md")]
    assert runner.turns == [("bot-bot-test-9001", "Analyse the file I just sent.")]


async def _no_answer(block_id: str, answer: Any) -> None:
    return None


class _RemoteFile:
    file_path = "documents/file_1.md"


async def _remote_file(file_id: str) -> _RemoteFile:
    return _RemoteFile()


async def _downloadable(remote_path: str, *, limit_bytes: int) -> bytes:
    return b"# notes\nhello\n"


def test_retry_now_ends_the_wait_immediately() -> None:
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)

    async def scenario() -> None:
        task = asyncio.create_task(host._countdown_retry(9001, "bot-bot-test-9001", 100, 30))  # noqa: SLF001
        await asyncio.sleep(0)
        await host._on_callback({  # noqa: SLF001
            "id": "cb3",
            "data": "retry",
            "from": {"id": 42},
            "message": {"message_id": 100, "chat": {"id": 9001}},
        })
        assert await asyncio.wait_for(task, timeout=5) is True

    asyncio.run(scenario())


def _group_message(text: str, *, sender: int) -> dict[str, Any]:
    message = message_update(text, sender=sender, chat=555)["message"]
    message["chat"] = {"id": 555, "type": "supergroup", "title": "Team"}
    return message


def test_two_people_in_a_group_get_their_own_conversation() -> None:
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    host.record = make_record(owner_ids=(42, 43))

    async def scenario() -> None:
        await host._on_message(_group_message("@aira_test_bot hi from 42", sender=42))  # noqa: SLF001
        await host._on_message(_group_message("@aira_test_bot hi from 43", sender=43))  # noqa: SLF001

    asyncio.run(scenario())
    chats = [chat_id for chat_id, _ in runner.turns]
    assert chats == ["bot-bot-test-555-42", "bot-bot-test-555-43"]
    # The mention is a ping, not part of what the agent is asked.
    assert [text for _, text in runner.turns] == ["hi from 42", "hi from 43"]
    # replies still land in the group, never in a private chat
    assert {call[1]["chat_id"] for call in api.calls if call[0] == "sendMessage"} == {555}


def test_a_group_message_between_people_is_not_a_request() -> None:
    """With privacy mode off the bot hears everything; it must not answer it all."""
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    host.record = make_record(owner_ids=(42, 43))

    async def scenario() -> None:
        await host._on_message(_group_message("are we still on for lunch", sender=42))  # noqa: SLF001

    asyncio.run(scenario())
    assert runner.turns == []
    assert api.calls == []


def test_a_group_reply_to_the_bot_is_a_request() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    host.record = make_record(owner_ids=(42, 43))
    message = _group_message("and what about tomorrow", sender=42)
    message["reply_to_message"] = {"message_id": 7, "from": {"id": 9001, "is_bot": True, "username": "aira_test_bot"}}

    asyncio.run(host._on_message(message))  # noqa: SLF001
    assert [text for _, text in runner.turns] == ["and what about tomorrow"]


def test_a_group_command_is_a_request_without_a_mention() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    host.record = make_record(owner_ids=(42, 43))

    asyncio.run(host._on_message(_group_message("/whoami", sender=42)))  # noqa: SLF001
    assert runner.turns == []


def test_a_private_chat_keeps_one_conversation_per_chat() -> None:
    runner = FakeRunner()
    host = _host_with(FakeApi(), runner)
    _send(host, "hello")
    _send(host, "again")
    assert {chat_id for chat_id, _ in runner.turns} == {"bot-bot-test-9001"}


def test_two_uploads_with_one_name_do_not_overwrite_each_other() -> None:
    """The file an earlier turn is still reading must survive the next upload."""
    runner = FakeRunner()
    api = FakeApi()
    api.adownload = _downloadable  # type: ignore[method-assign]
    api.get_file = _remote_file  # type: ignore[method-assign]
    host = _host_with(api, runner)
    staged: list[Path] = []

    async def scenario() -> None:
        for _ in range(2):
            update = message_update("")
            update["message"]["document"] = {
                "file_id": "file-1",
                "file_name": "notes.md",
                "mime_type": "text/markdown",
                "file_size": 12,
            }
            await host._dispatch(update)  # noqa: SLF001
            staged.append(runner.staged[-1])

    asyncio.run(scenario())
    assert len(set(staged)) == 2, "the second upload reused the first upload's path"
    for path in staged:
        assert path.parent.name == "aira-bot-bot-bot-test-9001"
        assert path.name.endswith("-notes.md")
        assert path.read_text(encoding="utf-8") == "# notes\nhello\n"


def test_a_conversations_uploads_stay_bounded() -> None:
    """A bot chat that receives files forever must not keep every one of them."""
    import tempfile

    runner = FakeRunner()
    api = FakeApi()
    api.adownload = _downloadable  # type: ignore[method-assign]
    api.get_file = _remote_file  # type: ignore[method-assign]
    host = _host_with(api, runner)
    directory = Path(tempfile.gettempdir()) / "aira-bot-bot-bot-test-9001"
    for leftover in directory.glob("*"):
        leftover.unlink()

    async def scenario() -> None:
        for _ in range(25):
            update = message_update("")
            update["message"]["document"] = {
                "file_id": "file-1",
                "file_name": "notes.md",
                "mime_type": "text/markdown",
                "file_size": 12,
            }
            await host._dispatch(update)  # noqa: SLF001

    asyncio.run(scenario())
    kept = sorted(directory.iterdir())
    assert len(kept) == 20
    # The newest upload is always one of the kept files.
    assert runner.staged[-1] in kept


def test_a_bot_set_to_follow_a_group_answers_every_message() -> None:
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    host.record = make_record(owner_ids=(42, 43), group_reply_mode="every-message")

    asyncio.run(host._on_message(_group_message("are we still on for lunch", sender=42)))  # noqa: SLF001
    assert [text for _, text in runner.turns] == ["are we still on for lunch"]


def test_the_test_console_shows_what_a_group_would_do() -> None:
    """The console must not teach a behaviour the bot will not perform."""
    manager = BotHostManager(store=InMemoryBotStore(), runner=FakeRunner(), resolve_token=lambda _ref: "token")
    record = make_record(owner_ids=(42,))

    ignored = asyncio.run(manager.test_turn(record, "are we still on for lunch", as_group=True))
    assert [entry.method for entry in ignored] == ["test console", "test ignored"]
    assert "@aira_test_bot" in ignored[-1].payload["text"]

    answered = asyncio.run(manager.test_turn(record, "@aira_test_bot are we on for lunch", as_group=True))
    assert [entry.method for entry in answered] == ["test console", "test reply"]


def test_a_two_minute_run_costs_a_bounded_number_of_edits() -> None:
    """The rhythm, not luck, is what keeps a long run under Telegram's limit."""
    api = FakeApi()
    now = [0.0]
    sink = TelegramSink(
        api=api,
        chat_id=9001,
        message_id=1,
        bubble=WorkBubble(agent_name="Aira"),
        on_block_answer=_no_answer,
        throttle=0.8,
        clock=lambda: now[0],
    )

    async def scenario() -> None:
        for second in range(120):
            now[0] = float(second)
            sink._dirty = True  # noqa: SLF001
            await sink._maybe_flush()  # noqa: SLF001

    asyncio.run(scenario())
    edits = len([call for call in api.calls if call[0] == "editMessageText"])
    # A flat 0.8s throttle would be 150 edits; the ramp keeps it well under.
    assert 10 < edits < 90, f"{edits} edits in two minutes"


def test_a_long_run_slows_the_bubble_instead_of_flooding_it() -> None:
    now = [0.0]
    sink = TelegramSink(
        api=FakeApi(),
        chat_id=9001,
        message_id=1,
        bubble=WorkBubble(agent_name="Aira"),
        on_block_answer=_no_answer,
        throttle=0.8,
        clock=lambda: now[0],
    )
    assert sink._edit_interval() == 0.8  # noqa: SLF001
    now[0] = 30.0
    assert sink._edit_interval() == 1.5  # noqa: SLF001
    now[0] = 90.0
    assert sink._edit_interval() == 2.5  # noqa: SLF001


def test_a_telegram_429_quiets_the_bubble_then_draws_it_again() -> None:
    api = FakeApi()
    now = [0.0]
    sink = TelegramSink(
        api=api,
        chat_id=9001,
        message_id=1,
        bubble=WorkBubble(agent_name="Aira"),
        on_block_answer=_no_answer,
        throttle=0.0,
        clock=lambda: now[0],
    )
    attempts = {"n": 0}

    async def limited(chat_id: int, message_id: int, text: str, **kwargs: Any) -> None:
        attempts["n"] += 1
        raise TelegramError("editMessageText", "Too Many Requests: retry after 7", code=429, retry_after=7.0)

    api.edit_message_text = limited  # type: ignore[method-assign]

    async def scenario() -> None:
        sink.bubble.note("working")
        sink._dirty = True  # noqa: SLF001
        await sink.flush()
        assert attempts["n"] == 1
        # Within the quiet window nothing is attempted, and the bubble stays dirty.
        now[0] = 3.0
        sink._dirty = True  # noqa: SLF001
        await sink._maybe_flush()  # noqa: SLF001
        assert attempts["n"] == 1
        assert sink._dirty is True  # noqa: SLF001
        # After it, the bubble is drawn again.
        now[0] = 8.0
        sink._dirty = True  # noqa: SLF001
        await sink._maybe_flush()  # noqa: SLF001
        assert attempts["n"] == 2

    asyncio.run(scenario())


def test_retry_now_says_so_before_the_next_turn_takes_over() -> None:
    api = FakeApi()
    host = _host_with(api, FakeRunner())

    async def scenario() -> None:
        task = asyncio.create_task(host._countdown_retry(9001, "bot-bot-test-9001", 100, 30))  # noqa: SLF001
        await asyncio.sleep(0)
        await host._on_callback({  # noqa: SLF001
            "id": "cb4",
            "data": "retry",
            "from": {"id": 42},
            "message": {"message_id": 100, "chat": {"id": 9001}},
        })
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(scenario())
    texts = [call[1]["text"] for call in api.calls if call[0] == "editMessageText"]
    assert any("retrying now" in text.lower() for text in texts), texts


def test_a_telegram_429_shortens_the_countdown_instead_of_deepening_it() -> None:
    """Counting down through Telegram's own limit would only make it worse."""
    api = FakeApi()
    edits = {"n": 0}

    async def limited(chat_id: int, message_id: int, text: str, **kwargs: Any) -> None:
        edits["n"] += 1
        raise TelegramError("editMessageText", "Too Many Requests: retry after 10", code=429, retry_after=10.0)

    api.edit_message_text = limited  # type: ignore[method-assign]
    host = _host_with(api, FakeRunner())

    result = asyncio.run(host._countdown_retry(9001, "bot-bot-test-9001", 100, 30))  # noqa: SLF001
    assert result is True
    # 30 seconds at 1s per step would be 30 edits; skipping ahead by the asked 10
    # leaves three attempts.
    assert edits["n"] == 3, edits["n"]


def test_admins_lists_the_people_who_run_the_group() -> None:
    api = FakeApi()
    api.member_count = 12
    api.administrators = [
        {"status": "creator", "user": {"id": 42, "first_name": "Sam", "username": "sam"}},
        {"status": "administrator", "user": {"id": 43, "first_name": "Ada"}},
    ]
    host = _host_with(api, FakeRunner())
    host.record = make_record(owner_ids=(42, 43))

    asyncio.run(host._on_message(_group_message("/admins", sender=42)))  # noqa: SLF001
    reply = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
    assert "Members: <code>12</code>" in reply
    assert "Sam (@sam)" in reply and "creator" in reply
    assert "Ada" in reply and "admin" in reply
    # The bot says what it cannot see, instead of implying a full member list.
    assert "administrators only" in reply


def test_a_group_command_in_a_private_chat_says_where_it_belongs() -> None:
    api = FakeApi()
    host = _host_with(api, FakeRunner())

    asyncio.run(host._on_message(message_update("/admins")["message"]))  # noqa: SLF001
    reply = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
    assert "is a group command" in reply
    assert not [call for call in api.calls if call[0] == "getChatAdministrators"]


def test_whois_reports_one_persons_role() -> None:
    api = FakeApi()
    api.member_status = {"status": "administrator", "user": {"id": 43, "first_name": "Ada", "username": "ada"}}
    host = _host_with(api, FakeRunner())
    host.record = make_record(owner_ids=(42, 43))

    asyncio.run(host._on_message(_group_message("/whois 43", sender=42)))  # noqa: SLF001
    reply = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
    assert "Ada (@ada)" in reply and "administrator" in reply
    # A bare /whois teaches the shape instead of guessing who was meant.
    asyncio.run(host._on_message(_group_message("/whois", sender=42)))  # noqa: SLF001
    hint = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
    assert "numeric Telegram id" in hint and "<code>42</code>" in hint


def test_leave_asks_first_and_only_leaves_on_a_yes() -> None:
    api = FakeApi()
    host = _host_with(api, FakeRunner())
    host.record = make_record(owner_ids=(42, 43))

    async def scenario() -> None:
        await host._on_message(_group_message("/leave", sender=42))  # noqa: SLF001
        assert not [call for call in api.calls if call[0] == "leaveChat"]
        question = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
        assert "Leave this group" in question
        token = question_token(api)
        await host._on_callback({  # noqa: SLF001
            "id": "cb-leave",
            "data": f"{CONFIRM_PREFIX}:{token}:yes",
            "from": {"id": 42},
            "message": {"message_id": 100, "chat": {"id": 555, "type": "supergroup"}},
        })

    asyncio.run(scenario())
    assert [call for call in api.calls if call[0] == "leaveChat"] == [("leaveChat", {"chat_id": 555})]


def question_token(api: FakeApi) -> str:
    """The confirm token out of the last keyboard the host sent."""
    keyboard = [call[1]["reply_markup"] for call in api.calls if call[0] == "sendMessage"][-1]
    return str(keyboard["inline_keyboard"][0][0]["callback_data"]).split(":")[1]


def test_a_bot_without_admin_rights_says_why_it_cannot_list_them() -> None:
    api = FakeApi()

    async def forbidden(chat_id: int) -> list[dict[str, Any]]:
        raise TelegramError("getChatAdministrators", "Bad Request: not enough rights", code=403)

    api.get_chat_administrators = forbidden  # type: ignore[method-assign]
    host = _host_with(api, FakeRunner())
    host.record = make_record(owner_ids=(42, 43))

    asyncio.run(host._on_message(_group_message("/admins", sender=42)))  # noqa: SLF001
    reply = [call[1]["text"] for call in api.calls if call[0] == "sendMessage"][-1]
    assert "needs to be an administrator" in reply


def test_a_button_press_needs_an_owner_too() -> None:
    """A bot with no owner id saved refuses messages, so it must refuse buttons.

    A confirm button for a destructive command is a way to answer the bot. The
    message gate already refuses everything until an owner id is saved; the
    callback path let any sender through when no owner was configured.
    """
    runner = FakeRunner()
    api = FakeApi()
    host = _host_with(api, runner)
    host.record = make_record(owner_ids=())
    host._pending['1'] = (9001, 'cleanworkspace')  # noqa: SLF001 - the state a button answers

    asyncio.run(
        host._on_callback(  # noqa: SLF001 - the handler under test
            {
                'id': 'cb9',
                'data': 'cmd:1:yes',
                'from': {'id': 777},
                'message': {'message_id': 9, 'chat': {'id': 9001}},
            }
        )
    )

    assert runner.cleared == []
    assert host._pending.get('1') == (9001, 'cleanworkspace')  # noqa: SLF001 - the button is still unanswered
    assert [call[0] for call in api.calls] == ['answerCallbackQuery']
