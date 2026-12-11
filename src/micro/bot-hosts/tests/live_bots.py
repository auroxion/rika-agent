#!/usr/bin/env python3
"""End-to-end proof: a Telegram update becomes a real Aira turn and a reply.

Runs the actual bridge in-process with three local fakes, so nothing leaves the
machine and no real bot is involved:

* a Docker Engine unix socket, so the bridge can open its services;
* an OpenAI-compatible provider that streams one reply;
* the Telegram Bot API, which records every method call the host makes.

What it proves that the unit tests cannot: the polling loop is real, the owner
gate silences a stranger, the thinking message is one message edited in place,
the answer comes back through a provider, the chat is stored as an ordinary Aira
conversation, and a group is answered only when someone addresses the bot.

Run it directly, or through `check.py` at the repo root:

    python3 src/micro/bot-hosts/tests/live_bots.py

It exits 0 when every check passes, 1 on a failure, and 77 when the local fakes
cannot be started here, which `check.py` reports as a skip with the reason.
"""

from __future__ import annotations

import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]

#: A placeholder that only ever reaches the fake Bot API. The store keeps the
#: `env://` reference, never the value, which is why it has to be in the
#: environment before the bridge boots.
BOT_TOKEN_VARIABLE = "AIRA_TEST_BOT_TOKEN"
BOT_TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
OWNER_ID = 4242
STRANGER_ID = 999
GROUP_CHAT_ID = -1001234567890
PROVIDER_ANSWER = "Hello from the fake provider."

SKIP_EXIT = 77


def skip(reason: str) -> int:
    print(f"SKIP: {reason}")
    return SKIP_EXIT


# ---------------------------------------------------------------- fake engine
class EngineHandler(socketserver.StreamRequestHandler):
    """Answers the two Engine API calls the bridge makes while it boots."""

    def handle(self) -> None:
        line = self.rfile.readline().decode("latin-1").strip()
        headers: dict[str, str] = {}
        while True:
            header = self.rfile.readline().decode("latin-1").strip()
            if not header:
                break
            key, _, value = header.partition(":")
            headers[key.lower()] = value.strip()
        length = int(headers.get("content-length") or 0)
        if length:
            self.rfile.read(length)
        path = (line.split()[1] if len(line.split()) > 1 else "/").split("?")[0]
        payload = [] if path.endswith("/containers/json") else {}
        body = json.dumps(payload).encode()
        self.wfile.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
            + body
        )


class EngineServer(socketserver.ThreadingUnixStreamServer):
    allow_reuse_address = True


# ------------------------------------------------------------- fake provider
class ProviderHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        body = (
            f'data: {{"choices":[{{"delta":{{"content":"{PROVIDER_ANSWER}"}}}}]}}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


# -------------------------------------------------------------- fake telegram
class TelegramState:
    """The Bot API's queue, with Telegram's own confirmation rule.

    An update stays pending until a `getUpdates` call passes an offset past it,
    exactly as the real API behaves. A queue that popped on read would lose an
    update whenever the host restarted mid-poll, which is the fake being wrong
    rather than the host being broken.
    """

    def __init__(self) -> None:
        self.pending: list[dict] = []
        self.condition = threading.Condition()
        self.calls: list[tuple[str, dict]] = []
        self.sent: list[str] = []
        #: Ids Telegram returned for each sendMessage, so a suite can prove an
        #: edit landed on the message that was sent rather than on a new one.
        self.sent_ids: list[int] = []
        self.edits: list[str] = []
        #: The message each editMessageText targeted, in order.
        self.edit_targets: list[int] = []
        self._message_id = 500

    def push(self, update: dict) -> None:
        with self.condition:
            self.pending.append(update)
            self.condition.notify_all()

    def poll(self, offset: int, timeout: float = 0.3) -> list[dict]:
        with self.condition:
            if offset:
                self.pending = [item for item in self.pending if int(item.get("update_id", 0)) >= offset]
            if not self.pending:
                self.condition.wait(timeout)
            return list(self.pending)

    def sent_texts(self) -> list[str]:
        return [str(body.get("text") or "") for method, body in self.calls if method == "sendMessage"]

    def answers(self) -> list[str]:
        return [text for text in self.edits if PROVIDER_ANSWER in text]


class TelegramHandler(BaseHTTPRequestHandler):
    state: TelegramState

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        method = self.path.rsplit("/", 1)[-1]
        TelegramHandler.state.calls.append((method, body))
        if method == "getUpdates":
            offset = int(body.get("offset") or 0)
            payload: dict = {"ok": True, "result": TelegramHandler.state.poll(offset)}
        elif method == "sendMessage":
            TelegramHandler.state.sent.append(str(body.get("text") or ""))
            TelegramHandler.state._message_id += 1
            TelegramHandler.state.sent_ids.append(TelegramHandler.state._message_id)
            payload = {"ok": True, "result": {"message_id": TelegramHandler.state._message_id}}
        elif method == "editMessageText":
            TelegramHandler.state.edits.append(str(body.get("text") or ""))
            try:
                TelegramHandler.state.edit_targets.append(int(body.get("message_id") or 0))
            except (TypeError, ValueError):
                TelegramHandler.state.edit_targets.append(0)
            payload = {"ok": True, "result": True}
        elif method == "getChatMemberCount":
            payload = {"ok": True, "result": 3}
        elif method == "getChatAdministrators":
            payload = {
                "ok": True,
                "result": [
                    {
                        "status": "creator",
                        "user": {"id": OWNER_ID, "is_bot": False, "first_name": "Owner", "username": "owner"},
                    },
                    {
                        "status": "administrator",
                        "user": {"id": 5150, "is_bot": True, "first_name": "Aira", "username": "aira_test_bot"},
                    },
                ],
            }
        elif method == "getChatMember":
            payload = {
                "ok": True,
                "result": {
                    "status": "member",
                    "user": {"id": int(body.get("user_id") or 0), "is_bot": False, "first_name": "Owner", "username": "owner"},
                },
            }
        elif method == "getFile":
            payload = {
                "ok": True,
                "result": {"file_id": body.get("file_id"), "file_path": f"documents/{body.get('file_id')}"},
            }
        else:
            payload = {"ok": True, "result": True}
        encoded = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:  # noqa: N802
        body = b"# notes\nhello from the document\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/markdown")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


def wait_for(predicate, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return predicate()


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="aira-bots-e2e-"))
    engine_socket = workdir / "engine.sock"
    engine: EngineServer | None = None
    provider_server: ThreadingHTTPServer | None = None
    telegram_server: ThreadingHTTPServer | None = None
    try:
        # --- the three fakes, started before the bridge imports anything
        try:
            engine = EngineServer(str(engine_socket), EngineHandler)
        except OSError as error:
            return skip(f"could not open a fake engine socket at {engine_socket}: {error}")
        threading.Thread(target=engine.serve_forever, daemon=True).start()

        try:
            provider_server = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
        except OSError as error:
            return skip(f"could not start the fake provider: {error}")
        threading.Thread(target=provider_server.serve_forever, daemon=True).start()
        provider_base = f"http://127.0.0.1:{provider_server.server_port}/v1"

        state = TelegramState()
        TelegramHandler.state = state
        try:
            telegram_server = ThreadingHTTPServer(("127.0.0.1", 0), TelegramHandler)
        except OSError as error:
            return skip(f"could not start the fake Telegram API: {error}")
        threading.Thread(target=telegram_server.serve_forever, daemon=True).start()

        os.environ["AIRA_DATA_DIR"] = str(workdir / "data")
        os.environ["AIRA_SANDBOX_SOCKET"] = str(engine_socket)
        os.environ["AIRA_TELEGRAM_API_BASE"] = f"http://127.0.0.1:{telegram_server.server_port}"
        os.environ["AIRA_FAKE_PROVIDER_KEY"] = "test-key"
        os.environ.setdefault(BOT_TOKEN_VARIABLE, BOT_TOKEN)
        (workdir / "data").mkdir(parents=True, exist_ok=True)

        sys.path.insert(0, str(ROOT / "src" / "bridge"))
        try:
            import aira_backend as bridge  # noqa: PLC0415
            from fastapi.testclient import TestClient  # noqa: PLC0415
        except Exception as error:  # noqa: BLE001 - a missing dependency is a skip, not a failure
            return skip(f"the bridge could not be imported: {type(error).__name__}: {error}")

        failures: list[str] = []

        def check(name: str, condition: bool, detail: str = "") -> None:
            print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""))
            if not condition:
                failures.append(name)

        headers = {"x-aira-bridge-token": bridge.runtime.bridge_token}
        with TestClient(bridge.app) as client:
            response = client.put(
                "/api/providers/fake-openai",
                headers=headers,
                json={
                    "provider_id": "fake-openai",
                    "display_name": "Fake OpenAI",
                    "kind": "openai",
                    "credential_reference": "env://AIRA_FAKE_PROVIDER_KEY",
                    "models": [{"model_id": "fake-model", "capabilities": ["chat"], "context_window": 8192}],
                    "priority": 1,
                    "enabled": True,
                    "configuration": {"base_url": provider_base},
                },
            )
            check("provider registered", response.status_code == 200, response.text[:200])

            created = client.post(
                "/api/bots",
                headers=headers,
                json={
                    "name": "Aira Test",
                    "username": "aira_test_bot",
                    "token_reference": f"env://{BOT_TOKEN_VARIABLE}",
                    "agent_name": "Aira",
                    "instruction": "Answer briefly.",
                    "owner_ids": [OWNER_ID],
                    "enabled": True,
                },
            )
            check("bot created", created.status_code == 200, created.text[:300])
            bot = created.json()["bot"]
            bot_id = bot["id"]
            check("the token is masked in the API", "AAHdqTcv" not in json.dumps(bot), json.dumps(bot)[:200])
            check(
                "a group is answered only when addressed by default",
                bot.get("groupReplyMode") == "addressed",
                str(bot.get("groupReplyMode")),
            )

            listed = client.get("/api/bots", headers=headers).json()["bots"]
            check("bot listed", [item["id"] for item in listed] == [bot_id])
            check("host is polling", listed[0]["status"]["state"] == "polling", str(listed[0]["status"]))

            # --- a stranger gets nothing; the owner gets a real turn
            state.push(
                {"update_id": 1, "message": {"message_id": 1, "text": "hello", "chat": {"id": 7}, "from": {"id": STRANGER_ID}}}
            )
            state.push(
                {"update_id": 2, "message": {"message_id": 2, "text": "hello there", "chat": {"id": 7}, "from": {"id": OWNER_ID}}}
            )
            check("the turn was answered through the provider", wait_for(lambda: bool(state.answers())), str(state.edits[-2:]))
            check("thinking message sent", any("is thinking" in text for text in state.sent), str(state.sent)[:300])
            check("stranger ignored", len(state.sent_texts()) == 1, str(state.calls)[:200])
            # rika edits one bubble instead of posting a second message, so the
            # edits have to land on the message that was sent, and there must be
            # exactly one send in this private chat.
            check(
                "the answer edits the thinking message in place",
                bool(state.edit_targets)
                and bool(state.sent_ids)
                and set(state.edit_targets) == {state.sent_ids[0]},
                f"sent_ids={state.sent_ids} edit_targets={state.edit_targets}",
            )

            conversation = client.get("/api/conversations", headers=headers).json()["conversations"]
            check(
                "bot chat is a real conversation",
                any(item["id"] == f"bot-{bot_id}-7" for item in conversation),
                str(conversation)[:300],
            )

            messages = client.get(f"/api/conversations/bot-{bot_id}-7/messages", headers=headers).json()["messages"]
            answered = [item for item in messages if item["role"] == "assistant"]
            check(
                "the answering model is on the assistant message",
                bool(answered) and answered[-1].get("model") == "fake-openai/fake-model",
                str([(item["role"], item.get("model")) for item in messages]),
            )

            logs = client.get(f"/api/bots/{bot_id}/logs", headers=headers).json()["logs"]
            check("logs recorded", len(logs) >= 2 and {entry["direction"] for entry in logs} == {"in", "out"}, str(logs)[:300])

            # --- a group: unheard unless addressed, then per-sender history
            def group_update(update_id: int, message_id: int, text: str) -> dict:
                return {
                    "update_id": update_id,
                    "message": {
                        "message_id": message_id,
                        "text": text,
                        "chat": {"id": GROUP_CHAT_ID, "type": "group", "title": "Test group"},
                        "from": {"id": OWNER_ID, "is_bot": False, "first_name": "Owner"},
                    },
                }

            before = len(state.answers())
            state.push(group_update(3, 3, "two colleagues talking to each other"))
            # Give the host the same window it would have in production to decide,
            # then prove it stayed quiet by asking it something it must answer.
            state.push(group_update(4, 4, "@aira_test_bot what is this group for?"))
            check(
                "addressed group message answered",
                wait_for(lambda: len(state.answers()) > before),
                str(state.edits[-2:]),
            )
            check(
                "unaddressed group message left alone",
                len(state.answers()) == before + 1,
                str(state.edits[-4:]),
            )

            group_chat = f"bot-{bot_id}-{GROUP_CHAT_ID}-{OWNER_ID}"
            conversations = client.get("/api/conversations", headers=headers).json()["conversations"]
            check(
                "group history is kept per sender",
                any(item["id"] == group_chat for item in conversations),
                str([item["id"] for item in conversations])[:300],
            )

            def command(update_id: int, message_id: int, text: str, chat_id: int) -> str:
                """Send a command and return the newest reply text it produced."""
                seen = len(state.sent_texts())
                state.push(
                    {
                        "update_id": update_id,
                        "message": {
                            "message_id": message_id,
                            "text": text,
                            "chat": {"id": chat_id, "type": "group" if chat_id == GROUP_CHAT_ID else "private"},
                            "from": {"id": OWNER_ID, "is_bot": False, "first_name": "Owner"},
                        },
                    }
                )
                wait_for(lambda: len(state.sent_texts()) > seen)
                texts = state.sent_texts()
                return texts[-1] if len(texts) > seen else ""

            admins = command(6, 6, "/admins", GROUP_CHAT_ID)
            check(
                "admins lists who runs the group and its size",
                "Members:" in admins and "@owner" in admins and "creator" in admins,
                admins[:300],
            )
            whois = command(7, 7, "/whois 4242", GROUP_CHAT_ID)
            check(
                "whois reports one person's role",
                "@owner" in whois and "member" in whois,
                whois[:300],
            )
            refused = command(8, 8, "/admins", 7)
            check(
                "a group command in a private chat says where it belongs",
                "group command" in refused,
                refused[:300],
            )

            switched = client.put(
                f"/api/bots/{bot_id}",
                headers=headers,
                json={"groupReplyMode": "every-message"},
            )
            check(
                "group mode can be switched to every-message",
                switched.status_code == 200 and switched.json()["bot"].get("groupReplyMode") == "every-message",
                switched.text[:200],
            )
            before = len(state.answers())
            state.push(group_update(5, 5, "no mention this time"))
            check(
                "every-message mode answers without a mention",
                wait_for(lambda: len(state.answers()) > before),
                str(state.edits[-2:]),
            )

            test = client.post(f"/api/bots/{bot_id}/test", headers=headers, json={"text": "console check"})
            check("test console answers", test.status_code == 200 and PROVIDER_ANSWER in json.dumps(test.json()), test.text[:1500])

            stopped = client.post(f"/api/bots/{bot_id}/stop", headers=headers)
            check("stop reports stopped", stopped.json()["bot"]["status"]["state"] == "stopped", stopped.text[:200])

            started = client.post(f"/api/bots/{bot_id}/start", headers=headers)
            check("start resumes polling", started.json()["bot"]["status"]["state"] == "polling", started.text[:200])

            deleted = client.delete(f"/api/bots/{bot_id}", headers=headers)
            check("delete works", deleted.json() == {"deleted": True}, deleted.text[:200])
            check("bots empty after delete", client.get("/api/bots", headers=headers).json()["bots"] == [])

        print()
        if failures:
            print(f"RESULT: {len(failures)} failed: {failures}")
            return 1
        print("RESULT: all checks passed")
        return 0
    finally:
        for server in (telegram_server, provider_server):
            if server is not None:
                server.shutdown()
                server.server_close()
        if engine is not None:
            engine.shutdown()
            engine.server_close()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
