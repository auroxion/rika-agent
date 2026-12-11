"""A small Telegram Bot API client built on the standard library.

The bridge already talks to provider HTTP with ``urllib`` and has no async HTTP
dependency, so the bot transport does the same: every call is blocking and the
host runs it in a worker thread. Only the methods a bot host needs are wrapped.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

DEFAULT_BASE_URL = "https://api.telegram.org"
#: Telegram rejects messages over 4096 characters; leave room for HTML entities.
MAX_MESSAGE_CHARS = 4096


class TelegramError(RuntimeError):
    """A Bot API call failed. The message never contains the bot token."""

    def __init__(self, method: str, description: str, *, code: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(f"{method}: {description}")
        self.method = method
        self.description = description
        self.code = code
        self.retry_after = retry_after

    @property
    def transient(self) -> bool:
        """Whether retrying the same call later can succeed."""
        return bool(self.code in {429, 500, 502, 503, 504} or self.retry_after)


@dataclass(frozen=True, slots=True)
class TelegramFile:
    file_id: str
    file_unique_id: str
    file_path: str
    file_size: int


class TelegramBotApi:
    """One bot's Bot API surface, addressed by its own token."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        opener: Callable[..., Any] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if not token or ":" not in token:
            raise ValueError("a Telegram bot token is required")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleeper

    # -- identity -----------------------------------------------------------
    @property
    def token(self) -> str:
        """The raw token. Callers must not log it."""
        return self._token

    @property
    def endpoint(self) -> str:
        return f"{self._base_url}/bot{self._token}"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid only
        return f"TelegramBotApi(bot_id={self._token.split(':', 1)[0]})"

    # -- transport ----------------------------------------------------------
    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        files: dict[str, Path] | None = None,
    ) -> Any:
        """Call one Bot API method and return its ``result``.

        A 429 is retried once after the ``retry_after`` Telegram reports; every
        other failure raises :class:`TelegramError` with the description only.
        """
        payload = {key: value for key, value in (params or {}).items() if value is not None}
        attempt = 0
        while True:
            attempt += 1
            try:
                body, content_type = self._encode(payload, files)
            except OSError as error:
                raise TelegramError(method, f"the file could not be read ({error.__class__.__name__})") from error
            request = urllib.request.Request(
                f"{self.endpoint}/{method}",
                data=body,
                headers={"Content-Type": content_type, "Accept": "application/json"},
                method="POST",
            )
            try:
                with self._opener(request, timeout=timeout or self._timeout) as response:
                    raw = response.read()
            except urllib.error.HTTPError as error:
                detail = self._read_error(error)
                if detail.retry_after is not None and attempt == 1:
                    self._sleep(min(detail.retry_after, 30.0))
                    continue
                raise detail from None
            except urllib.error.URLError as error:
                raise TelegramError(method, f"the Bot API could not be reached ({error.reason})") from error
            except TimeoutError as error:
                raise TelegramError(method, "the Bot API did not answer in time") from error
            try:
                envelope = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            except ValueError as error:
                raise TelegramError(method, "the Bot API returned an unreadable answer") from error
            if not isinstance(envelope, dict):
                raise TelegramError(method, "the Bot API returned an unexpected answer")
            if not envelope.get("ok"):
                raise TelegramError(
                    method,
                    str(envelope.get("description") or "the Bot API rejected the call"),
                    code=int(envelope.get("error_code") or 0) or None,
                    retry_after=_retry_after(envelope),
                )
            return envelope.get("result")

    @staticmethod
    def _read_error(error: urllib.error.HTTPError) -> TelegramError:
        description = "the Bot API rejected the call"
        code = int(error.code or 0) or None
        retry_after: float | None = None
        try:
            envelope = json.loads(error.read().decode("utf-8", errors="replace") or "{}")
        except (ValueError, OSError):
            envelope = {}
        if isinstance(envelope, dict):
            description = str(envelope.get("description") or description)
            retry_after = _retry_after(envelope)
        return TelegramError("call", description, code=code, retry_after=retry_after)

    @staticmethod
    def _encode(payload: dict[str, Any], files: dict[str, Path] | None) -> tuple[bytes, str]:
        if not files:
            return json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json"
        boundary = f"----aira{uuid.uuid4().hex}"
        chunks: list[bytes] = []
        for key, value in payload.items():
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            chunks.append(str(text).encode("utf-8"))
            chunks.append(b"\r\n")
        for key, path in files.items():
            media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(
                f'Content-Disposition: form-data; name="{key}"; filename="{path.name}"\r\n'.encode()
            )
            chunks.append(f"Content-Type: {media_type}\r\n\r\n".encode())
            chunks.append(Path(path).read_bytes())
            chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode())
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    # -- async wrappers -----------------------------------------------------
    async def acall(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        return await asyncio.to_thread(self.call, method, params, timeout=timeout)

    async def get_me(self) -> dict[str, Any]:
        return await self.acall("getMe", {})

    async def get_webhook_info(self) -> dict[str, Any]:
        return await self.acall("getWebhookInfo", {})

    async def delete_webhook(self, *, drop_pending: bool = False) -> Any:
        return await self.acall("deleteWebhook", {"drop_pending_updates": drop_pending})

    async def set_my_commands(self, commands: list[dict[str, str]]) -> Any:
        return await self.acall("setMyCommands", {"commands": commands})

    async def get_updates(self, *, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        """Long-poll one batch of updates; the read timeout outlives the poll."""
        result = await self.acall(
            "getUpdates",
            {
                "offset": offset,
                "timeout": timeout,
                "allowed_updates": ["message", "callback_query"],
                "limit": 50,
            },
            timeout=timeout + 15,
        )
        return [item for item in result or [] if isinstance(item, dict)]

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_preview: bool = True,
    ) -> dict[str, Any]:
        return await self.acall(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text[:MAX_MESSAGE_CHARS],
                "parse_mode": parse_mode,
                "link_preview_options": {"is_disabled": disable_preview} if disable_preview else None,
                "reply_markup": reply_markup,
            },
        )

    async def edit_message_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_preview: bool = True,
    ) -> dict[str, Any] | bool:
        return await self.acall(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text[:MAX_MESSAGE_CHARS],
                "parse_mode": parse_mode,
                "link_preview_options": {"is_disabled": disable_preview} if disable_preview else None,
                "reply_markup": reply_markup,
            },
        )

    async def send_chat_action(self, chat_id: int | str, action: str = "typing") -> Any:
        try:
            return await self.acall("sendChatAction", {"chat_id": chat_id, "action": action})
        except TelegramError:
            return None

    async def answer_callback_query(self, callback_query_id: str, *, text: str | None = None) -> Any:
        try:
            return await self.acall("answerCallbackQuery", {"callback_query_id": callback_query_id, "text": text})
        except TelegramError:
            return None

    async def get_file(self, file_id: str) -> TelegramFile:
        result = await self.acall("getFile", {"file_id": file_id})
        return TelegramFile(
            file_id=str(result.get("file_id") or file_id),
            file_unique_id=str(result.get("file_unique_id") or ""),
            file_path=str(result.get("file_path") or ""),
            file_size=int(result.get("file_size") or 0),
        )

    def download(self, remote_path: str, *, limit_bytes: int) -> bytes:
        """Download a Bot API file by its server path, refusing oversized payloads."""
        url = f"{self._base_url}/file/bot{self._token}/{remote_path}"
        request = urllib.request.Request(url, method="GET")
        with self._opener(request, timeout=self._timeout) as response:
            data = response.read(limit_bytes + 1)
        if len(data) > limit_bytes:
            raise TelegramError("getFile", "the file is larger than Aira accepts from Telegram")
        return data

    async def adownload(self, remote_path: str, *, limit_bytes: int) -> bytes:
        return await asyncio.to_thread(self.download, remote_path, limit_bytes=limit_bytes)

    async def get_chat_member_count(self, chat_id: int | str) -> int:
        """How many members a group has, including the bot."""
        result = await self.acall("getChatMemberCount", {"chat_id": chat_id})
        return int(result or 0)

    async def get_chat_administrators(self, chat_id: int | str) -> list[dict[str, Any]]:
        """The group's creator and administrators.

        The Bot API exposes admins and a member count, not the member list; that
        is a Telegram limit, not a choice made here.
        """
        result = await self.acall("getChatAdministrators", {"chat_id": chat_id})
        return [item for item in (result or []) if isinstance(item, dict)]

    async def get_chat_member(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        """One member's status, so the bot can tell whether someone is an admin."""
        result = await self.acall("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        return result if isinstance(result, dict) else {}

    async def leave_chat(self, chat_id: int | str) -> bool:
        """Leave a group. The bot stops receiving its messages."""
        return bool(await self.acall("leaveChat", {"chat_id": chat_id}))

    async def send_document(self, chat_id: int | str, path: Path, *, caption: str | None = None) -> Any:
        return await asyncio.to_thread(
            self.call,
            "sendDocument",
            {"chat_id": chat_id, "caption": caption},
            files={"document": Path(path)},
        )


def _retry_after(envelope: dict[str, Any]) -> float | None:
    parameters = envelope.get("parameters")
    if isinstance(parameters, dict):
        value = parameters.get("retry_after")
        if isinstance(value, (int, float)) and value >= 0:
            return float(value)
    return None
