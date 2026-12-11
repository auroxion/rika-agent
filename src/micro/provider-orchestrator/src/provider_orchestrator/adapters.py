"""Concrete SDK-free streaming adapters for Aira's secure provider boundary."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from resilience_kit import AiraError, ErrorCode, classify_http_error, parse_retry_after

from .catalog import base_url_for, protocol_for
from .models import ProviderChunk, ProviderProfile, ProviderProtocol, ProviderRequest, ToolCall


def _tool_definitions(request: ProviderRequest) -> tuple[dict[str, Any], ...]:
    """OpenAI-style tool definitions shared by OpenAI-family adapters."""
    return [
        {
            "type": "function",
            "function": {"name": tool.name, "description": tool.description, "parameters": dict(tool.parameters)},
        }
        for tool in request.tools
    ]


def _needs_prompt(messages: list[dict[str, Any]], prompt: str) -> bool:
    """Whether the current user prompt still has to be appended to the wire messages.

    The previous rule appended the prompt only when the request carried no history
    at all, so from the second message of every conversation onward the model was
    sent the earlier turns and never the new question. The rule now is: append the
    prompt unless the conversation already ends with it, or unless the run is in
    the middle of a tool loop, where the last wire message is the tool result the
    model still has to answer.
    """
    if not messages:
        return True
    last = messages[-1]
    role = last.get("role")
    if role == "tool":
        return False
    content = last.get("content")
    if role == "assistant" and isinstance(content, str) and content == prompt:
        return False
    if role == "assistant" and last.get("tool_calls"):
        return False
    if role == "assistant" and isinstance(content, list) and any(
        isinstance(block, Mapping) and block.get("type") == "tool_use" for block in content
    ):
        return False
    if role == "user" and isinstance(content, list) and content and all(
        isinstance(block, Mapping) and block.get("type") == "tool_result" for block in content
    ):
        return False
    if role == "user":
        if isinstance(content, str) and content == prompt:
            return False
        if isinstance(content, list) and any(
            isinstance(block, Mapping) and block.get("type") == "text" and block.get("text") == prompt
            for block in content
        ):
            return False
    return True


def _openai_messages(request: ProviderRequest) -> list[dict[str, Any]]:
    """Translate normalized history into OpenAI chat wire messages."""
    messages: list[dict[str, Any]] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    for message in request.history:
        role = message["role"]
        content = message.get("content") or ""
        if role == "tool":
            messages.append({"role": "tool", "tool_call_id": message.get("tool_call_id", ""), "content": content})
            continue
        if role == "assistant" and message.get("tool_calls"):
            messages.append(
                {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": [
                        {
                            "id": call["call_id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": call["arguments"]},
                        }
                        for call in message["tool_calls"]
                    ],
                }
            )
            continue
        messages.append({"role": role, "content": content})
    if _needs_prompt(messages, request.prompt):
        messages.append({"role": "user", "content": request.prompt})
    return messages


def _anthropic_tools_and_messages(request: ProviderRequest) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Translate tools and normalized history into Anthropic wire format."""
    tools = [
        {"name": tool.name, "description": tool.description, "input_schema": dict(tool.parameters)}
        for tool in request.tools
    ]
    messages: list[dict[str, Any]] = []
    for message in request.history:
        role = message["role"]
        content = message.get("content") or ""
        if role == "tool":
            messages.append(
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": message.get("tool_call_id", ""), "content": content}],
                }
            )
            continue
        if role == "assistant" and message.get("tool_calls"):
            blocks: list[dict[str, Any]] = []
            if content:
                blocks.append({"type": "text", "text": content})
            for call in message["tool_calls"]:
                try:
                    tool_input = json.loads(call["arguments"] or "{}")
                except json.JSONDecodeError:
                    tool_input = {}
                blocks.append({"type": "tool_use", "id": call["call_id"], "name": call["name"], "input": tool_input})
            messages.append({"role": "assistant", "content": blocks})
            continue
        messages.append({"role": role, "content": content})
    if _needs_prompt(messages, request.prompt):
        messages.append({"role": "user", "content": request.prompt})
    return tools, messages


def _text_history(request: ProviderRequest) -> list[dict[str, str]]:
    """Render normalized history as plain text chat messages, skipping tool wires."""
    rendered: list[dict[str, str]] = []
    for message in request.history:
        role = message.get("role")
        content = message.get("content") or ""
        if role not in {"user", "assistant"} or not isinstance(content, str) or not content:
            continue
        rendered.append({"role": role, "content": content})
    return rendered


def _openai_history(request: ProviderRequest, *, include_system: bool = True) -> list[dict[str, Any]]:
    """Text wire messages: optional system instructions, normalized history, current prompt."""
    messages: list[dict[str, Any]] = []
    if include_system and request.system:
        messages.append({"role": "system", "content": request.system})
    messages.extend(_text_history(request))
    if not messages or messages[-1].get("role") == "system" or messages[-1].get("content") != request.prompt:
        messages.append({"role": "user", "content": request.prompt})
    return messages


def _anthropic_history(request: ProviderRequest) -> list[dict[str, Any]]:
    """Anthropic text wire messages: history plus the current user prompt."""
    return _openai_history(request)


def _gemini_history(request: ProviderRequest) -> list[dict[str, Any]]:
    """Gemini contents entries: history plus the current user prompt."""
    contents: list[dict[str, Any]] = [
        {"role": message["role"], "parts": [{"text": message["content"]}]}
        for message in _text_history(request)
    ]
    if not contents or not any(
        part.get("text") == request.prompt
        for part in contents[-1]["parts"]
        if isinstance(part, Mapping) and isinstance(part.get("text"), str)
    ):
        contents.append({"role": "user", "parts": [{"text": request.prompt}]})
    return contents


def _bedrock_history(request: ProviderRequest) -> list[dict[str, Any]]:
    """Bedrock Converse messages: history plus the current user prompt."""
    messages: list[dict[str, Any]] = [
        {"role": message["role"], "content": [{"text": message["content"]}]}
        for message in _text_history(request)
    ]
    if not messages or messages[-1].get("role") != "user":
        messages.append({"role": "user", "content": [{"text": request.prompt}]})
    return messages


class CredentialResolver(Protocol):
    """Resolve an approved reference without persisting or logging its secret."""

    def __call__(self, credential_reference: str) -> str: ...


UrlOpener = Callable[..., Any]


class _HTTPClient:
    def __init__(self, resolve_credential: CredentialResolver, *, opener: UrlOpener = urlopen, timeout_seconds: float = 60.0) -> None:
        self._resolve_credential = resolve_credential
        self._opener = opener
        self._timeout_seconds = timeout_seconds

    def _credential(self, profile: ProviderProfile) -> str:
        return self._resolve_credential(profile.credential_reference)

    def _open(self, request: Request, profile: ProviderProfile, model_id: str) -> Any:
        try:
            return self._opener(request, timeout=self._timeout_seconds)
        except HTTPError as exc:
            raise self._http_error(exc, profile, model_id) from exc
        except URLError as exc:
            raise AiraError(ErrorCode.NETWORK_UNAVAILABLE, "Provider network connection is unavailable.", "provider", True, provider_id=profile.provider_id, model_id=model_id) from exc

    @staticmethod
    def _http_error(exc: HTTPError, profile: ProviderProfile, model_id: str) -> AiraError:
        retry_after = None
        try:
            retry_after = parse_retry_after(exc.headers.get("Retry-After"))
        except ValueError:
            pass
        try:
            response_text = exc.read().decode("utf-8", errors="ignore").lower()
        except Exception:
            response_text = ""
        quota_confirmed = any(marker in response_text for marker in ("insufficient_quota", "quota_exceeded", "billing_hard_limit", "credit balance is too low", "monthly quota exhausted"))
        return classify_http_error(
            exc.code,
            subsystem="provider",
            provider_id=profile.provider_id,
            model_id=model_id,
            retry_after_seconds=int(retry_after) if retry_after is not None else None,
            message="Provider request was rejected.",
            details={"quota_exhausted_confirmed": quota_confirmed},
        )

    @staticmethod
    def _base_url(profile: ProviderProfile) -> str:
        return base_url_for(profile)

    @staticmethod
    def _headers(profile: ProviderProfile, defaults: Mapping[str, str]) -> dict[str, str]:
        headers = {"User-Agent": "aira-desktop/0.1"}
        headers.update(dict(defaults))
        additional = profile.configuration.get("headers", {})
        if not isinstance(additional, Mapping) or not all(isinstance(key, str) and isinstance(value, str) for key, value in additional.items()):
            raise AiraError(ErrorCode.VALIDATION, "Provider headers must be a public string map.", "provider", False)
        headers.update({str(key): str(value) for key, value in additional.items()})
        return headers

    @staticmethod
    def _body(profile: ProviderProfile, base: Mapping[str, Any]) -> dict[str, Any]:
        body = dict(base)
        additions = profile.configuration.get("body", {})
        if not isinstance(additions, Mapping):
            raise AiraError(ErrorCode.VALIDATION, "Provider request-body additions must be an object.", "provider", False)
        for key, value in additions.items():
            if key in {"model", "messages", "input", "stream", "contents"}:
                continue
            body[str(key)] = value
        return body

    @staticmethod
    def _usage(value: Any, *, input_keys: tuple[str, ...], output_keys: tuple[str, ...]) -> dict[str, int] | None:
        if not isinstance(value, Mapping):
            return None
        def take(keys: tuple[str, ...]) -> int:
            for key in keys:
                item = value.get(key)
                if isinstance(item, int):
                    return item
            return 0
        return {"input_tokens": take(input_keys), "output_tokens": take(output_keys)}

    @staticmethod
    def _sse_lines(response: Any) -> Iterator[dict[str, Any]]:
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                yield {"_done": True}
                return
            try:
                decoded = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, Mapping):
                yield dict(decoded)

    @staticmethod
    def _health_request(url: str, headers: Mapping[str, str], opener: UrlOpener, timeout_seconds: float) -> bool:
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with opener(request, timeout=min(timeout_seconds, 15.0)) as response:
                status = getattr(response, "status", None) or response.getcode()
                return 200 <= int(status) < 300
        except (HTTPError, URLError):
            return False


class OpenAICompatibleClient(_HTTPClient):
    """SSE adapter for a real OpenAI-compatible ``/chat/completions`` endpoint."""

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _sampling(self._body(profile, {"model": model_id, "messages": _openai_messages(request), "stream": True}), request)
        if request.tools:
            payload["tools"] = _tool_definitions(request)
        headers = self._headers(profile, {"Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": "text/event-stream", "Idempotency-Key": request.idempotency_key})
        url_request = Request(f"{self._base_url(profile)}/chat/completions", data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        pending: dict[int, dict[str, str]] = {}
        emitted = 0
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                emitted += 1
                if emitted == 1 and frame.get("_done"):
                    # Empty SSE body: some networks and gateways silently drop
                    # chunked streams. Fall back to one non-streaming request
                    # and synthesize the same chunk sequence.
                    yield from self._non_streaming_round(profile, model_id, request, credential)
                    return
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                usage = self._usage(frame.get("usage"), input_keys=("prompt_tokens",), output_keys=("completion_tokens",))
                choice = (frame.get("choices") or [{}])[0]
                if not isinstance(choice, Mapping):
                    continue
                delta = choice.get("delta") or {}
                content = delta.get("content", "") if isinstance(delta, Mapping) else ""
                fragments = delta.get("tool_calls") if isinstance(delta, Mapping) else None
                if isinstance(fragments, list):
                    for fragment in fragments:
                        if not isinstance(fragment, Mapping):
                            continue
                        index = int(fragment.get("index", 0))
                        slot = pending.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        if isinstance(fragment.get("id"), str):
                            slot["id"] += fragment["id"]
                        function = fragment.get("function")
                        if isinstance(function, Mapping):
                            if isinstance(function.get("name"), str):
                                slot["name"] += function["name"]
                            if isinstance(function.get("arguments"), str):
                                slot["arguments"] += function["arguments"]
                finished = choice.get("finish_reason") is not None
                if finished and pending:
                    calls = tuple(
                        ToolCall(call_id=slot["id"] or f"call_{index}", name=slot["name"], arguments=slot["arguments"] or "{}")
                        for index, slot in sorted(pending.items())
                    )
                    pending = {}
                    yield ProviderChunk(content if isinstance(content, str) else "", finished=finished, usage=usage, tool_calls=calls)
                    return
                if isinstance(content, str) and (content or finished or usage is not None):
                    yield ProviderChunk(content, finished=finished, usage=usage)

    def _non_streaming_round(self, profile: ProviderProfile, model_id: str, request: ProviderRequest, credential: str) -> Iterator[ProviderChunk]:
        payload = _sampling(self._body(profile, {"model": model_id, "messages": _openai_messages(request), "stream": False}), request)
        if request.tools:
            payload["tools"] = _tool_definitions(request)
        headers = self._headers(profile, {"Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": "application/json", "Idempotency-Key": request.idempotency_key})
        url_request = Request(f"{self._base_url(profile)}/chat/completions", data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            body = json.loads(response.read().decode("utf-8"))
        choice = (body.get("choices") or [{}])[0]
        if not isinstance(choice, Mapping):
            yield ProviderChunk("", finished=True)
            return
        message = choice.get("message") or {}
        usage = self._usage(body.get("usage"), input_keys=("prompt_tokens",), output_keys=("completion_tokens",))
        content = message.get("content") if isinstance(message, Mapping) else None
        if isinstance(content, str) and content:
            yield ProviderChunk(content)
        calls: list[ToolCall] = []
        if isinstance(message, Mapping) and isinstance(message.get("tool_calls"), list):
            for index, call in enumerate(message["tool_calls"]):
                if not isinstance(call, Mapping):
                    continue
                function = call.get("function") or {}
                if not isinstance(function, Mapping):
                    continue
                calls.append(ToolCall(
                    call_id=str(call.get("id") or f"call_{index}"),
                    name=str(function.get("name", "")),
                    arguments=str(function.get("arguments") or "{}"),
                ))
        yield ProviderChunk("", finished=True, usage=usage, tool_calls=tuple(calls))

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        return self._health_request(f"{self._base_url(profile)}/models", self._headers(profile, {"Authorization": f"Bearer {credential}", "Accept": "application/json"}), self._opener, self._timeout_seconds)


class OpenAIResponsesClient(_HTTPClient):
    """SSE adapter for the OpenAI Responses protocol and compatible gateways."""

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _responses_sampling(
            self._body(
                profile,
                {"model": model_id, "messages": _openai_history(request, include_system=False), "stream": True},
            ),
            request,
        )
        if request.system:
            payload["instructions"] = request.system
        headers = self._headers(profile, {"Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": "text/event-stream", "Idempotency-Key": request.idempotency_key})
        url_request = Request(f"{self._base_url(profile)}/responses", data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                event_type = frame.get("type")
                if event_type == "response.output_text.delta":
                    delta = frame.get("delta")
                    if isinstance(delta, str) and delta:
                        yield ProviderChunk(delta)
                elif event_type in {"response.completed", "response.failed", "response.incomplete"}:
                    response_data = frame.get("response") if isinstance(frame.get("response"), Mapping) else {}
                    usage = self._usage(response_data.get("usage"), input_keys=("input_tokens",), output_keys=("output_tokens",))
                    if event_type == "response.completed":
                        yield ProviderChunk("", finished=True, usage=usage)
                    elif event_type == "response.failed":
                        raise AiraError(ErrorCode.INTERNAL, "The provider response failed.", "provider", False, provider_id=profile.provider_id, model_id=model_id)

    def health_check(self, profile: ProviderProfile) -> bool:
        return OpenAICompatibleClient.health_check(self, profile)


class AnthropicClient(_HTTPClient):
    """Native Anthropic Messages API adapter with content-block SSE decoding."""

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        max_tokens = profile.configuration.get("max_tokens", 4096)
        if not isinstance(max_tokens, int) or max_tokens < 1:
            raise AiraError(ErrorCode.VALIDATION, "Anthropic max_tokens must be positive.", "provider", False)
        tools, messages = _anthropic_tools_and_messages(request)
        payload = _anthropic_sampling(self._body(profile, {"model": model_id, "max_tokens": max_tokens, "messages": messages, "stream": True}), request)
        if request.system:
            payload["system"] = request.system
        if tools:
            payload["tools"] = tools
        headers = self._headers(profile, {"x-api-key": credential, "anthropic-version": str(profile.configuration.get("anthropic_version", "2023-06-01")), "Content-Type": "application/json", "Accept": "text/event-stream"})
        url_request = Request(f"{self._base_url(profile)}/messages", data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        pending: dict[int, dict[str, str]] = {}
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                event_type = frame.get("type")
                if event_type == "content_block_start":
                    block = frame.get("content_block") or {}
                    if isinstance(block, Mapping) and block.get("type") == "tool_use":
                        index = int(frame.get("index", 0))
                        pending[index] = {"id": str(block.get("id", "")), "name": str(block.get("name", "")), "arguments": ""}
                elif event_type == "content_block_delta":
                    delta = frame.get("delta") or {}
                    if isinstance(delta, Mapping) and delta.get("type") == "input_json_delta":
                        index = int(frame.get("index", 0))
                        slot = pending.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        partial = delta.get("partial_json")
                        if isinstance(partial, str):
                            slot["arguments"] += partial
                        continue
                    text = delta.get("text", "") if isinstance(delta, Mapping) else ""
                    if isinstance(text, str) and text:
                        yield ProviderChunk(text)
                elif event_type == "content_block_stop":
                    index = int(frame.get("index", -1))
                    if index in pending:
                        slot = pending.pop(index)
                        yield ProviderChunk("", tool_calls=(ToolCall(call_id=slot["id"], name=slot["name"], arguments=slot["arguments"] or "{}"),))
                elif event_type in {"message_start", "message_delta"}:
                    message = frame.get("message") if isinstance(frame.get("message"), Mapping) else frame
                    usage = self._usage(message.get("usage"), input_keys=("input_tokens",), output_keys=("output_tokens",))
                    if usage is not None:
                        yield ProviderChunk("", usage=usage)
                elif event_type == "message_stop":
                    yield ProviderChunk("", finished=True)
                    return

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        return self._health_request(f"{self._base_url(profile)}/models", self._headers(profile, {"x-api-key": credential, "anthropic-version": str(profile.configuration.get("anthropic_version", "2023-06-01"))}), self._opener, self._timeout_seconds)


class GoogleGeminiClient(_HTTPClient):
    """Native Gemini ``streamGenerateContent`` SSE adapter."""

    def _endpoint(self, profile: ProviderProfile, model_id: str) -> str:
        return f"{self._base_url(profile)}/models/{quote(model_id, safe='')}:streamGenerateContent?alt=sse"

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _gemini_sampling(self._body(profile, {"contents": _gemini_history(request)}), request)
        if request.system:
            payload["systemInstruction"] = {"parts": [{"text": request.system}]}
        headers = self._headers(profile, {"x-goog-api-key": credential, "Content-Type": "application/json", "Accept": "text/event-stream"})
        url_request = Request(self._endpoint(profile, model_id), data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                usage = self._usage(frame.get("usageMetadata"), input_keys=("promptTokenCount",), output_keys=("candidatesTokenCount",))
                candidates = frame.get("candidates") or []
                candidate = candidates[0] if candidates and isinstance(candidates[0], Mapping) else {}
                content = candidate.get("content") if isinstance(candidate.get("content"), Mapping) else {}
                parts = content.get("parts") if isinstance(content, Mapping) else []
                text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, Mapping))
                finished = candidate.get("finishReason") is not None
                if text or finished or usage is not None:
                    yield ProviderChunk(text, finished=finished, usage=usage)
                    if finished:
                        return

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        return self._health_request(f"{self._base_url(profile)}/models", self._headers(profile, {"x-goog-api-key": credential}), self._opener, self._timeout_seconds)


class VertexAIClient(GoogleGeminiClient):
    """Vertex Gemini adapter using an externally refreshed OAuth access-token reference."""

    def _endpoint(self, profile: ProviderProfile, model_id: str) -> str:
        project = profile.configuration.get("project")
        location = profile.configuration.get("location", "global")
        if not isinstance(project, str) or not project or not isinstance(location, str) or not location:
            raise AiraError(ErrorCode.VALIDATION, "Vertex AI requires project and location configuration.", "provider", False)
        base = self._base_url(profile) if isinstance(profile.configuration.get("base_url"), str) else f"https://{location}-aiplatform.googleapis.com/v1"
        return f"{base}/projects/{quote(project, safe='')}/locations/{quote(location, safe='')}/publishers/google/models/{quote(model_id, safe='')}:streamGenerateContent?alt=sse"

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _gemini_sampling(self._body(profile, {"contents": _gemini_history(request)}), request)
        if request.system:
            payload["systemInstruction"] = {"parts": [{"text": request.system}]}
        headers = self._headers(profile, {"Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": "text/event-stream"})
        url_request = Request(self._endpoint(profile, model_id), data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            yield from self._gemini_response(response)

    def _gemini_response(self, response: Any) -> Iterator[ProviderChunk]:
        for frame in self._sse_lines(response):
            if frame.get("_done"):
                yield ProviderChunk("", finished=True)
                return
            usage = self._usage(frame.get("usageMetadata"), input_keys=("promptTokenCount",), output_keys=("candidatesTokenCount",))
            candidates = frame.get("candidates") or []
            candidate = candidates[0] if candidates and isinstance(candidates[0], Mapping) else {}
            content = candidate.get("content") if isinstance(candidate.get("content"), Mapping) else {}
            parts = content.get("parts") if isinstance(content, Mapping) else []
            text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, Mapping))
            finished = candidate.get("finishReason") is not None
            if text or finished or usage is not None:
                yield ProviderChunk(text, finished=finished, usage=usage)
                if finished:
                    return

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        project = profile.configuration.get("project")
        location = profile.configuration.get("location", "global")
        if not isinstance(project, str) or not isinstance(location, str):
            return False
        url = f"https://{location}-aiplatform.googleapis.com/v1/projects/{quote(project, safe='')}/locations/{quote(location, safe='')}/publishers/google/models"
        return self._health_request(url, self._headers(profile, {"Authorization": f"Bearer {credential}"}), self._opener, self._timeout_seconds)


class AzureOpenAIClient(_HTTPClient):
    """Native Azure deployment-path chat-completions adapter."""

    def _endpoint(self, profile: ProviderProfile, model_id: str) -> str:
        deployment = profile.configuration.get("deployment", model_id)
        api_version = profile.configuration.get("api_version", "2024-10-21")
        if not isinstance(deployment, str) or not deployment or not isinstance(api_version, str) or not api_version:
            raise AiraError(ErrorCode.VALIDATION, "Azure requires deployment and API version configuration.", "provider", False)
        return f"{self._base_url(profile)}/openai/deployments/{quote(deployment, safe='')}/chat/completions?{urlencode({'api-version': api_version})}"

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _sampling(self._body(profile, {"messages": _openai_history(request), "stream": True}), request)
        headers = self._headers(profile, {"api-key": credential, "Content-Type": "application/json", "Accept": "text/event-stream", "Idempotency-Key": request.idempotency_key})
        url_request = Request(self._endpoint(profile, model_id), data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                usage = self._usage(frame.get("usage"), input_keys=("prompt_tokens",), output_keys=("completion_tokens",))
                choice = (frame.get("choices") or [{}])[0]
                delta = choice.get("delta") if isinstance(choice, Mapping) else {}
                text = delta.get("content", "") if isinstance(delta, Mapping) else ""
                finished = isinstance(choice, Mapping) and choice.get("finish_reason") is not None
                if isinstance(text, str) and (text or finished or usage is not None):
                    yield ProviderChunk(text, finished=finished, usage=usage)

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        return self._health_request(self._base_url(profile), self._headers(profile, {"api-key": credential}), self._opener, self._timeout_seconds)


class OllamaClient(_HTTPClient):
    """Native Ollama newline-delimited JSON streaming adapter."""

    def _credential_or_empty(self, profile: ProviderProfile) -> str:
        if profile.configuration.get("no_auth") is True:
            return ""
        return self._credential(profile)

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential_or_empty(profile)
        headers = {"Content-Type": "application/json", "Accept": "application/x-ndjson"}
        if credential:
            headers["Authorization"] = f"Bearer {credential}"
        payload = _ollama_sampling(self._body(profile, {"model": model_id, "messages": _openai_history(request), "stream": True}), request)
        url_request = Request(f"{self._base_url(profile)}/api/chat", data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=self._headers(profile, headers), method="POST")
        with self._open(url_request, profile, model_id) as response:
            for raw_line in response:
                try:
                    frame = json.loads(raw_line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(frame, Mapping):
                    continue
                message = frame.get("message") if isinstance(frame.get("message"), Mapping) else {}
                text = message.get("content", "") if isinstance(message, Mapping) else ""
                finished = frame.get("done") is True
                usage = {"input_tokens": int(frame.get("prompt_eval_count", 0)), "output_tokens": int(frame.get("eval_count", 0))} if finished else None
                if isinstance(text, str) and (text or finished):
                    yield ProviderChunk(text, finished=finished, usage=usage)
                    if finished:
                        return

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential_or_empty(profile)
        headers = {"Authorization": f"Bearer {credential}"} if credential else {}
        return self._health_request(f"{self._base_url(profile)}/api/tags", self._headers(profile, headers), self._opener, self._timeout_seconds)


class CloudflareWorkersAIClient(_HTTPClient):
    """Cloudflare Workers AI streaming REST adapter."""

    def _endpoint(self, profile: ProviderProfile, model_id: str) -> str:
        account_id = profile.configuration.get("account_id")
        if not isinstance(account_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", account_id):
            raise AiraError(ErrorCode.VALIDATION, "Cloudflare Workers AI requires a valid account ID.", "provider", False)
        return f"{self._base_url(profile)}/accounts/{quote(account_id, safe='')}/ai/run/{quote(model_id, safe='/@.-_')}"

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        credential = self._credential(profile)
        payload = _sampling(self._body(profile, {"messages": _openai_history(request), "stream": True}), request)
        headers = self._headers(profile, {"Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": "text/event-stream"})
        url_request = Request(self._endpoint(profile, model_id), data=json.dumps(payload, separators=(",", ":")).encode("utf-8"), headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            for frame in self._sse_lines(response):
                if frame.get("_done"):
                    yield ProviderChunk("", finished=True)
                    return
                text = frame.get("response", frame.get("text", ""))
                finished = frame.get("done") is True
                if isinstance(text, str) and (text or finished):
                    yield ProviderChunk(text, finished=finished)
                    if finished:
                        return

    def health_check(self, profile: ProviderProfile) -> bool:
        credential = self._credential(profile)
        account_id = profile.configuration.get("account_id")
        if not isinstance(account_id, str):
            return False
        return self._health_request(f"{self._base_url(profile)}/accounts/{quote(account_id, safe='')}/ai/models/search", self._headers(profile, {"Authorization": f"Bearer {credential}"}), self._opener, self._timeout_seconds)


class AWSBedrockClient(_HTTPClient):
    """Bedrock Converse Stream adapter using bearer tokens or stdlib SigV4 signing."""

    def _base_url(self, profile: ProviderProfile) -> str:
        configured = profile.configuration.get("base_url")
        if isinstance(configured, str) and configured.startswith("https://"):
            return configured.rstrip("/")
        region = profile.configuration.get("region")
        if not isinstance(region, str) or not region:
            raise AiraError(ErrorCode.VALIDATION, "Bedrock requires a region or base URL.", "provider", False)
        return f"https://bedrock-runtime.{region}.amazonaws.com"

    def _auth_headers(self, profile: ProviderProfile, method: str, url: str, body: bytes) -> dict[str, str]:
        mode = profile.configuration.get("aws_auth", "bearer")
        if mode == "bearer":
            return {"Authorization": f"Bearer {self._credential(profile)}"}
        if mode != "sigv4":
            raise AiraError(ErrorCode.VALIDATION, "Bedrock authentication mode is unsupported.", "provider", False)
        secret_reference = profile.configuration.get("aws_secret_reference")
        if not isinstance(secret_reference, str) or not secret_reference.startswith(("keyring://", "secret://", "env://")):
            raise AiraError(ErrorCode.VALIDATION, "Bedrock SigV4 requires an external secret reference.", "provider", False)
        access_key, secret_key = self._credential(profile), self._resolve_credential(secret_reference)
        session_reference = profile.configuration.get("aws_session_reference")
        session_token = self._resolve_credential(session_reference) if isinstance(session_reference, str) else ""
        region = profile.configuration.get("region")
        if not isinstance(region, str) or not region:
            raise AiraError(ErrorCode.VALIDATION, "Bedrock SigV4 requires a region.", "provider", False)
        return _sigv4_headers(method, url, body, access_key, secret_key, region, session_token)

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]:
        payload = _bedrock_sampling(self._body(profile, {"messages": _bedrock_history(request)}), request)
        if request.system:
            payload["system"] = [{"text": request.system}]
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        url = f"{self._base_url(profile)}/model/{quote(model_id, safe='.:/_-')}/converse-stream"
        headers = self._headers(profile, {"Content-Type": "application/json", "Accept": "application/vnd.amazon.eventstream", **self._auth_headers(profile, "POST", url, body)})
        url_request = Request(url, data=body, headers=headers, method="POST")
        with self._open(url_request, profile, model_id) as response:
            yield from _bedrock_events(response)

    def health_check(self, profile: ProviderProfile) -> bool:
        try:
            url = self._base_url(profile)
            headers = self._auth_headers(profile, "GET", url, b"")
            request = Request(url, headers=headers, method="GET")
            with self._opener(request, timeout=min(self._timeout_seconds, 15.0)) as response:
                return bool(getattr(response, "status", None) or response.getcode())
        except HTTPError as error:
            return error.code in {400, 401, 403, 404, 405}
        except (URLError, AiraError):
            return False


def _sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """Attach the user's sampling choices in the OpenAI chat-completions shape."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    if settings.top_p is not None:
        payload["top_p"] = settings.top_p
    if settings.max_output_tokens is not None:
        payload["max_tokens"] = settings.max_output_tokens
    if settings.frequency_penalty is not None:
        payload["frequency_penalty"] = settings.frequency_penalty
    if settings.presence_penalty is not None:
        payload["presence_penalty"] = settings.presence_penalty
    if settings.seed is not None:
        payload["seed"] = settings.seed
    if settings.stop:
        payload["stop"] = list(settings.stop)
    if settings.service_tier is not None:
        payload["service_tier"] = settings.service_tier
    return payload


def _responses_sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """The Responses protocol names the reply cap ``max_output_tokens``."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    if settings.top_p is not None:
        payload["top_p"] = settings.top_p
    if settings.max_output_tokens is not None:
        payload["max_output_tokens"] = settings.max_output_tokens
    if settings.service_tier is not None:
        payload["service_tier"] = settings.service_tier
    return payload


def _anthropic_sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """Anthropic takes stop_sequences and an extended-thinking budget block."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    if settings.thinking_budget is not None:
        # Extended thinking pins temperature and forbids top_p, so the budget
        # wins over the sliders rather than the request being rejected.
        # Anthropic counts reasoning inside max_tokens and rejects a cap at or
        # below the budget, so the reply cap is raised to leave room to answer.
        budget = settings.thinking_budget
        cap = settings.max_output_tokens if settings.max_output_tokens is not None else payload.get("max_tokens")
        if not isinstance(cap, int) or isinstance(cap, bool) or cap <= budget:
            cap = budget + 4096
        payload["max_tokens"] = cap
        payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
        payload["temperature"] = 1
        if settings.stop:
            payload["stop_sequences"] = list(settings.stop)
        return payload
    if settings.temperature is not None:
        payload["temperature"] = settings.temperature
    if settings.top_p is not None:
        payload["top_p"] = settings.top_p
    if settings.stop:
        payload["stop_sequences"] = list(settings.stop)
    if settings.max_output_tokens is not None:
        payload["max_tokens"] = settings.max_output_tokens
    return payload


def _gemini_sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """Gemini nests sampling under ``generationConfig``."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    config = payload.get("generationConfig")
    config = dict(config) if isinstance(config, Mapping) else {}
    if settings.temperature is not None:
        config["temperature"] = settings.temperature
    if settings.top_p is not None:
        config["topP"] = settings.top_p
    if settings.top_k is not None:
        config["topK"] = settings.top_k
    if settings.max_output_tokens is not None:
        config["maxOutputTokens"] = settings.max_output_tokens
    if settings.stop:
        config["stopSequences"] = list(settings.stop)
    if config:
        payload["generationConfig"] = config
    if settings.thinking_budget is not None:
        payload["generationConfig"] = {**config, "thinkingConfig": {"thinkingBudget": settings.thinking_budget}}
    return payload


def _ollama_sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """Ollama keeps sampling under ``options`` and calls the cap ``num_predict``."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    options = payload.get("options")
    options = dict(options) if isinstance(options, Mapping) else {}
    if settings.temperature is not None:
        options["temperature"] = settings.temperature
    if settings.top_p is not None:
        options["top_p"] = settings.top_p
    if settings.top_k is not None:
        options["top_k"] = settings.top_k
    if settings.max_output_tokens is not None:
        options["num_predict"] = settings.max_output_tokens
    if settings.frequency_penalty is not None:
        options["frequency_penalty"] = settings.frequency_penalty
    if settings.presence_penalty is not None:
        options["presence_penalty"] = settings.presence_penalty
    if settings.seed is not None:
        options["seed"] = settings.seed
    if settings.stop:
        options["stop"] = list(settings.stop)
    if options:
        payload["options"] = options
    return payload


def _bedrock_sampling(payload: dict[str, Any], request: ProviderRequest) -> dict[str, Any]:
    """Bedrock Converse keeps sampling under ``inferenceConfig``."""
    settings = request.generation
    if settings is None or settings.is_empty():
        return payload
    config = payload.get("inferenceConfig")
    config = dict(config) if isinstance(config, Mapping) else {}
    if settings.temperature is not None:
        config["temperature"] = settings.temperature
    if settings.top_p is not None:
        config["topP"] = settings.top_p
    if settings.max_output_tokens is not None:
        config["maxTokens"] = settings.max_output_tokens
    if settings.stop:
        config["stopSequences"] = list(settings.stop)
    if config:
        payload["inferenceConfig"] = config
    return payload


def _sigv4_headers(method: str, url: str, body: bytes, access_key: str, secret_key: str, region: str, session_token: str = "") -> dict[str, str]:
    """Build AWS SigV4 headers without retaining credentials beyond this call."""

    timestamp = datetime.now(UTC)
    amz_date, date_stamp = timestamp.strftime("%Y%m%dT%H%M%SZ"), timestamp.strftime("%Y%m%d")
    parsed = urlparse(url)
    canonical_query = "&".join(f"{quote(key, safe='-_.~')}={quote(value, safe='-_.~')}" for key, value in sorted(([*item.split("=", 1), ""])[:2] for item in parsed.query.split("&") if item))
    headers = {"host": parsed.netloc, "x-amz-date": amz_date}
    if session_token:
        headers["x-amz-security-token"] = session_token
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{key}:{headers[key]}\n" for key in sorted(headers))
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_request = "\n".join([method, parsed.path or "/", canonical_query, canonical_headers, signed_headers, payload_hash])
    scope = f"{date_stamp}/{region}/bedrock/aws4_request"
    string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode()).hexdigest()])
    key = ("AWS4" + secret_key).encode()
    for part in (date_stamp, region, "bedrock", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    return {"Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}", "x-amz-date": amz_date, **({"x-amz-security-token": session_token} if session_token else {})}


def _bedrock_events(response: Any) -> Iterator[ProviderChunk]:
    """Decode AWS EventStream frames emitted by Bedrock Converse Stream."""

    buffer = b""
    while True:
        chunk = response.read(8192)
        if not chunk:
            return
        buffer += chunk
        while len(buffer) >= 12:
            total_length = int.from_bytes(buffer[0:4], "big")
            header_length = int.from_bytes(buffer[4:8], "big")
            if total_length < 16 or total_length > 16 * 1024 * 1024:
                raise AiraError(ErrorCode.INTERNAL, "Bedrock returned an invalid event stream.", "provider", False)
            if len(buffer) < total_length:
                break
            frame, buffer = buffer[:total_length], buffer[total_length:]
            headers = _eventstream_headers(frame[12:12 + header_length])
            payload = frame[12 + header_length:-4]
            try:
                event = json.loads(payload.decode("utf-8")) if payload else {}
            except json.JSONDecodeError:
                continue
            event_type = headers.get(":event-type")
            if event_type == "contentBlockDelta":
                text = (((event.get("delta") or {}).get("text")) if isinstance(event, Mapping) else "") or ""
                if isinstance(text, str) and text:
                    yield ProviderChunk(text)
            elif event_type == "metadata":
                usage_data = event.get("usage") if isinstance(event, Mapping) else {}
                usage = _HTTPClient._usage(usage_data, input_keys=("inputTokens",), output_keys=("outputTokens",))
                yield ProviderChunk("", usage=usage)
            elif event_type == "messageStop":
                yield ProviderChunk("", finished=True)
                return
            elif event_type in {"modelStreamErrorException", "internalServerException", "throttlingException", "validationException"}:
                raise AiraError(ErrorCode.RATE_LIMITED if event_type == "throttlingException" else ErrorCode.INTERNAL, "Bedrock streaming request failed.", "provider", event_type == "throttlingException")


def _eventstream_headers(data: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    position = 0
    while position < len(data):
        name_length = data[position]
        position += 1
        name = data[position:position + name_length].decode("utf-8", errors="replace")
        position += name_length
        value_type = data[position]
        position += 1
        if value_type == 7:
            length = int.from_bytes(data[position:position + 2], "big")
            position += 2
            headers[name] = data[position:position + length].decode("utf-8", errors="replace")
            position += length
        else:
            raise AiraError(ErrorCode.INTERNAL, "Bedrock returned an unsupported event header.", "provider", False)
    return headers


def client_for_profile(profile: ProviderProfile, resolve_credential: CredentialResolver, *, opener: UrlOpener = urlopen, timeout_seconds: float = 60.0) -> _HTTPClient:
    """Return the concrete adapter for a profile's configured or catalog protocol."""

    clients: Mapping[ProviderProtocol, type[_HTTPClient]] = {
        ProviderProtocol.OPENAI_CHAT: OpenAICompatibleClient,
        ProviderProtocol.OPENAI_RESPONSES: OpenAIResponsesClient,
        ProviderProtocol.ANTHROPIC_MESSAGES: AnthropicClient,
        ProviderProtocol.GOOGLE_GEMINI: GoogleGeminiClient,
        ProviderProtocol.GOOGLE_VERTEX: VertexAIClient,
        ProviderProtocol.AZURE_OPENAI: AzureOpenAIClient,
        ProviderProtocol.AWS_BEDROCK: AWSBedrockClient,
        ProviderProtocol.CLOUDFLARE_WORKERS: CloudflareWorkersAIClient,
        ProviderProtocol.OLLAMA: OllamaClient,
    }
    try:
        return clients[protocol_for(profile)](resolve_credential, opener=opener, timeout_seconds=timeout_seconds)
    except KeyError as exc:
        raise AiraError(ErrorCode.VALIDATION, "The selected provider protocol is not implemented.", "provider", False) from exc
