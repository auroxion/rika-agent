#!/usr/bin/env python3
"""Live proof that each provider adapter speaks its protocol.

The unit tests drive the adapters with a fake response object, which cannot show
whether the request that leaves the process is one the real service would accept,
or whether a real HTTP body parses. Two of the worst defects in this tree were in
frame handling: a tool call the adapter skipped because the fixture's JSON was
invalid, and a payload that was built and then thrown away. This suite starts a
real HTTP server per protocol, drives a real streaming turn through the adapter,
and checks both sides: what the provider was sent, and what the caller parsed.

The protocols run in the order most people would meet them: the OpenAI-compatible
chat API that every compatible vendor speaks, then Anthropic, then the Responses
API, then Gemini, then Ollama, then Azure, then Cloudflare Workers AI, Vertex and
Bedrock. Eight of the nine are driven over a real HTTP connection; Bedrock's
endpoint is HTTPS-only and answers in AWS's binary event stream, so its socket is
faked while the request it builds and signs is still real, and the signature is
verified from the published SigV4 algorithm rather than by calling the adapter's
own helper.

    python3 src/micro/provider-orchestrator/tests/live_adapters.py
"""

from __future__ import annotations

import binascii
import hashlib
import hmac
import json
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
for _base in (ROOT / "src", ROOT / "src" / "micro", ROOT / "src" / "external"):
    for _candidate in [_base, *sorted(_base.glob("*/src"))]:
        if _candidate.is_dir() and str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))

from provider_orchestrator.adapters import client_for_profile  # noqa: E402
from provider_orchestrator.models import (  # noqa: E402
    Capability,
    ModelSpec,
    ProviderKind,
    ProviderProfile,
    ProviderRequest,
    ToolSpec,
)

MODEL = "live-model"
SAVE_TOOL = ToolSpec(
    name="memory_save",
    description="Save a memory note.",
    parameters={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
)


# ------------------------------------------------------------------ fake provider
class _Provider(BaseHTTPRequestHandler):
    """Records the request it was sent and answers with the queued body."""

    requests: list[dict[str, Any]] = []
    body: bytes = b""
    content_type: str = "text/event-stream"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {}
        # Header names are case-insensitive on the wire and urllib canonicalises them,
        # so record them lowercased rather than assert on one spelling.
        _Provider.requests.append({"path": self.path, "headers": {key.lower(): value for key, value in self.headers.items()}, "body": parsed})
        payload = _Provider.body
        self.send_response(200)
        self.send_header("Content-Type", _Provider.content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        return


def _sse(frames: list[dict[str, Any]]) -> bytes:
    """Server-sent events the way the vendors send them, ending with [DONE]."""
    return "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames).encode() + b"data: [DONE]\n\n"


def _ndjson(frames: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(frame) + "\n" for frame in frames).encode()


class Checks:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, name: str, condition: bool, detail: str = "") -> None:
        print(("PASS " if condition else "FAIL ") + name + (f" ({detail})" if detail and not condition else ""))
        if not condition:
            self.failures.append(name)

    def finish(self) -> int:
        print()
        if self.failures:
            print(f"RESULT: {len(self.failures)} failed: {self.failures}")
            return 1
        print("RESULT: all checks passed")
        return 0


def _profile(kind: ProviderKind, base_url: str, **configuration: Any) -> ProviderProfile:
    return ProviderProfile(
        provider_id=f"provider-{kind.value}",
        display_name=kind.value,
        kind=kind,
        credential_reference="env://AIRA_LIVE_PROVIDER_KEY",
        models=(ModelSpec(model_id=MODEL, capabilities=frozenset({Capability.CHAT, Capability.TOOLS}), context_window=8192),),
        priority=1,
        enabled=True,
        configuration={"base_url": base_url, **configuration},
    )


def _turn(profile: ProviderProfile, *, tools: bool, system: str | None = None) -> tuple[list[Any], dict[str, Any]]:
    """Stream one turn through the real adapter and return its chunks and the request sent."""
    _Provider.requests = []
    request = ProviderRequest(
        conversation_id="conversation-live",
        prompt="Remember how I brew tea.",
        idempotency_key=f"idem-{profile.provider_id}-{int(tools)}",
        tools=(SAVE_TOOL,) if tools else (),
        history=({"role": "user", "content": "Remember how I brew tea."},),
        system=system,
    )
    client = client_for_profile(profile, lambda reference: "live-key")
    chunks = list(client.stream(profile, MODEL, request))
    assert _Provider.requests, "the adapter sent no request"
    return chunks, _Provider.requests[-1]


def _text(chunks: list[Any]) -> str:
    return "".join(chunk.content for chunk in chunks)


def _calls(chunks: list[Any]) -> list[Any]:
    return [call for chunk in chunks for call in chunk.tool_calls]


# ------------------------------------------------------------------ bedrock helpers
class _FakeResponse:
    """A response whose body is the bytes the adapter will decode."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self._read = False

    def read(self, size: int = -1) -> bytes:
        if self._read:
            return b""
        self._read = True
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _eventstream_frame(payload: dict[str, Any], header_name: str, header_value: str) -> bytes:
    """One AWS event-stream message: prelude, headers, payload, CRCs."""
    name = header_name.encode()
    value = header_value.encode()
    headers = bytes([len(name)]) + name + b"\x07" + struct.pack(">H", len(value)) + value
    body = json.dumps(payload).encode()
    total = 12 + len(headers) + len(body) + 4
    prelude = struct.pack(">II", total, len(headers))
    prelude_crc = struct.pack(">I", binascii.crc32(prelude) & 0xFFFFFFFF)
    message = prelude + prelude_crc + headers + body
    return message + struct.pack(">I", binascii.crc32(message) & 0xFFFFFFFF)


def _signature_verifies(captured: dict[str, Any], secret_key: str, region: str) -> bool:
    """Recompute AWS SigV4 from the request as it was sent and compare signatures.

    Written from the published algorithm rather than by calling the adapter's own
    helper: a check that reuses the code under test proves nothing.
    """
    headers = captured.get("headers") or {}
    authorization = str(headers.get("authorization") or "")
    if not authorization.startswith("AWS4-HMAC-SHA256 "):
        return False
    parts = dict(
        item.split("=", 1) for item in authorization[len("AWS4-HMAC-SHA256 "):].split(", ") if "=" in item
    )
    access_key, scope = str(parts.get("Credential") or "").split("/", 1)
    signed_headers = str(parts.get("SignedHeaders") or "")
    signature = str(parts.get("Signature") or "")
    amz_date = str(headers.get("x-amz-date") or "")
    date_stamp = scope.split("/")[0]
    if not (access_key and signed_headers and signature and amz_date.startswith(date_stamp)):
        return False
    from urllib.parse import urlparse

    parsed = urlparse(str(captured.get("url")))
    # urllib adds Host when it sends, so it is not in the request's own headers
    # even though it is signed; take it from the URL it is sending to.
    signed_values = dict(headers)
    signed_values.setdefault("host", parsed.netloc)
    canonical_headers = "".join(f"{name}:{signed_values[name].strip()}\n" for name in signed_headers.split(";"))
    payload_hash = hashlib.sha256(captured.get("body") or b"").hexdigest()
    canonical_request = "\n".join(["POST", parsed.path or "/", parsed.query, canonical_headers, signed_headers, payload_hash])
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ])
    key = ("AWS4" + secret_key).encode()
    for part in (date_stamp, region, "bedrock", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest() == signature


def main() -> int:
    check = Checks()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/v1"
    try:
        # --- 1. the OpenAI-compatible chat API: OpenAI, and every vendor that
        # copies it, which is most of the catalog.
        profile = _profile(ProviderKind.OPENAI, base)
        _Provider.content_type = "text/event-stream"
        _Provider.body = _sse([
            {"choices": [{"delta": {"content": "Loose "}}]},
            {"choices": [{"delta": {"content": "leaf."}, "finish_reason": "stop"}]},
        ])
        chunks, sent = _turn(profile, tools=False)
        check(
            "openai chat: the request is a streamed chat completion for the chosen model",
            sent["path"] == "/v1/chat/completions" and sent["body"].get("model") == MODEL and sent["body"].get("stream") is True,
            f"{sent['path']} {sent['body'].get('model')} {sent['body'].get('stream')}",
        )
        check(
            "openai chat: the credential is sent as a bearer token",
            sent["headers"].get("authorization") == "Bearer live-key",
            str(sent["headers"].get("authorization")),
        )
        check("openai chat: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("openai chat: the end of the stream is reported", any(chunk.finished for chunk in chunks), str(chunks)[:200])

        _Provider.body = _sse([
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "memory_save", "arguments": '{"path": "/profile/tea.md"}'}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ])
        chunks, sent = _turn(profile, tools=True)
        check(
            "openai chat: the tool definitions reach the provider",
            [item.get("function", {}).get("name") for item in (sent["body"].get("tools") or [])] == ["memory_save"],
            str(sent["body"].get("tools"))[:200],
        )
        calls = _calls(chunks)
        check(
            "openai chat: the tool call is parsed with its name and arguments",
            len(calls) == 1 and calls[0].name == "memory_save" and json.loads(calls[0].arguments) == {"path": "/profile/tea.md"},
            str(calls)[:300],
        )

        # --- 2. Anthropic's Messages API
        profile = _profile(ProviderKind.ANTHROPIC, base)
        _Provider.body = _sse([
            {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Loose leaf."}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_stop"},
        ])
        chunks, sent = _turn(profile, tools=False, system="You are Aira.")
        check(
            "anthropic: the request is a streamed message with the system prompt",
            sent["path"] == "/v1/messages" and sent["body"].get("stream") is True and sent["body"].get("system") == "You are Aira.",
            f"{sent['path']} {sent['body'].get('system')}",
        )
        check(
            "anthropic: the credential is sent as x-api-key with a version",
            sent["headers"].get("x-api-key") == "live-key" and bool(sent["headers"].get("anthropic-version")),
            str(sent["headers"].get("x-api-key")),
        )
        check("anthropic: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("anthropic: usage is reported", any(chunk.usage for chunk in chunks), str(chunks)[:200])

        _Provider.body = _sse([
            {"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "memory_save", "input": {}}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"path": '}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '"/profile/tea.md"}'}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_stop"},
        ])
        chunks, sent = _turn(profile, tools=True)
        calls = _calls(chunks)
        check(
            "anthropic: tool definitions are sent in its own shape",
            [item.get("name") for item in (sent["body"].get("tools") or [])] == ["memory_save"],
            str(sent["body"].get("tools"))[:200],
        )
        check(
            "anthropic: the streamed tool call is reassembled from its JSON deltas",
            len(calls) == 1 and calls[0].name == "memory_save" and json.loads(calls[0].arguments) == {"path": "/profile/tea.md"},
            str(calls)[:300],
        )

        # --- 3. the OpenAI Responses API
        profile = _profile(ProviderKind.OPENAI, base, protocol="openai_responses")
        _Provider.body = _sse([
            {"type": "response.output_text.delta", "delta": "Loose leaf."},
            {"type": "response.completed", "response": {"usage": {"input_tokens": 9, "output_tokens": 2}}},
        ])
        chunks, sent = _turn(profile, tools=False, system="You are Aira.")
        check(
            "responses: the request goes to /responses with the system as instructions",
            sent["path"] == "/v1/responses" and sent["body"].get("instructions") == "You are Aira.",
            f"{sent['path']} {sent['body'].get('instructions')}",
        )
        check("responses: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("responses: completion and usage are reported", any(chunk.finished for chunk in chunks) and any(chunk.usage for chunk in chunks), str(chunks)[:200])

        # --- 4. Gemini's streamGenerateContent
        profile = _profile(ProviderKind.GOOGLE_GEMINI, base)
        _Provider.body = _sse([
            {"candidates": [{"content": {"parts": [{"text": "Loose leaf."}]}}]},
            {"candidates": [{"content": {"parts": [{"text": ""}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2}},
        ])
        chunks, sent = _turn(profile, tools=False, system="You are Aira.")
        check(
            "gemini: the request is a streamed generateContent call for the model",
            ":streamGenerateContent" in sent["path"] and MODEL in sent["path"] and "alt=sse" in sent["path"],
            sent["path"],
        )
        check(
            "gemini: the credential is sent as x-goog-api-key",
            sent["headers"].get("x-goog-api-key") == "live-key",
            str(sent["headers"].get("x-goog-api-key")),
        )
        check("gemini: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("gemini: the finish reason ends the stream", any(chunk.finished for chunk in chunks), str(chunks)[:200])

        # --- 5. Ollama, which streams newline-delimited JSON rather than SSE
        profile = _profile(ProviderKind.OLLAMA, base)
        _Provider.content_type = "application/x-ndjson"
        _Provider.body = _ndjson([
            {"message": {"content": "Loose "}, "done": False},
            {"message": {"content": "leaf."}, "done": True, "prompt_eval_count": 5, "eval_count": 2},
        ])
        chunks, sent = _turn(profile, tools=False)
        check("ollama: the request goes to /api/chat for the model", sent["path"] == "/v1/api/chat" and sent["body"].get("model") == MODEL, f"{sent['path']} {sent['body'].get('model')}")
        check("ollama: the newline-delimited text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("ollama: the done frame reports usage", any(chunk.finished and chunk.usage for chunk in chunks), str(chunks)[:200])

        # --- 6. Azure's deployment path
        _Provider.content_type = "text/event-stream"
        profile = _profile(ProviderKind.AZURE_OPENAI, base, deployment="live-deployment", api_version="2024-10-21")
        _Provider.body = _sse([
            {"choices": [{"delta": {"content": "Loose leaf."}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 4, "completion_tokens": 2}},
        ])
        chunks, sent = _turn(profile, tools=False)
        check(
            "azure: the request goes to the deployment path with its API version",
            "/openai/deployments/live-deployment/chat/completions" in sent["path"] and "api-version=2024-10-21" in sent["path"],
            sent["path"],
        )
        check(
            "azure: the credential is sent as api-key",
            sent["headers"].get("api-key") == "live-key",
            str(sent["headers"].get("api-key")),
        )
        check("azure: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))

        # --- 7. Cloudflare Workers AI, whose stream carries the text in `response`
        _Provider.content_type = "text/event-stream"
        profile = _profile(ProviderKind.CLOUDFLARE_WORKERS_AI, base, account_id="0123456789abcdef")
        _Provider.body = _sse([{"response": "Loose leaf."}, {"response": "", "done": True}])
        chunks, sent = _turn(profile, tools=False)
        check(
            "cloudflare: the request goes to the account's model path",
            sent["path"] == f"/v1/accounts/0123456789abcdef/ai/run/{MODEL}" and sent["body"].get("stream") is True,
            sent["path"],
        )
        check("cloudflare: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check("cloudflare: the done frame ends the stream", any(chunk.finished for chunk in chunks), str(chunks)[:200])

        # --- 8. Vertex: Gemini's protocol behind a project and location path
        profile = _profile(ProviderKind.GOOGLE_VERTEX_AI, base, project="aira-project", location="europe-west4")
        _Provider.body = _sse([{"candidates": [{"content": {"parts": [{"text": "Loose leaf."}]}, "finishReason": "STOP"}]}])
        chunks, sent = _turn(profile, tools=False)
        check(
            "vertex: the request is scoped to the project, location and publisher",
            "/projects/aira-project/locations/europe-west4/publishers/google/models/" in sent["path"] and ":streamGenerateContent" in sent["path"],
            sent["path"],
        )
        check(
            "vertex: the credential is sent as a bearer token, not a Gemini key",
            sent["headers"].get("authorization") == "Bearer live-key" and "x-goog-api-key" not in sent["headers"],
            str(sent["headers"].get("authorization")),
        )
        check("vertex: the streamed text is parsed", _text(chunks) == "Loose leaf.", repr(_text(chunks)))

        # --- 9. Bedrock Converse Stream. It is signed with SigV4 and answers in
        # AWS's binary event stream, so the socket is faked here and everything
        # above it is real: the adapter builds the request, signs it, and decodes
        # the frames. The signature is then verified from the algorithm, so a
        # wrong signing path fails here instead of in a user's first AWS call.
        profile = _profile(
            ProviderKind.AMAZON_BEDROCK,
            "https://bedrock-runtime.eu-west-1.amazonaws.com",
            region="eu-west-1",
            aws_auth="sigv4",
            aws_secret_reference="env://AIRA_LIVE_AWS_SECRET",
        )
        bedrock_frames = b"".join([
            _eventstream_frame({"delta": {"text": "Loose "}}, ":event-type", "contentBlockDelta"),
            _eventstream_frame({"delta": {"text": "leaf."}}, ":event-type", "contentBlockDelta"),
            _eventstream_frame({"usage": {"inputTokens": 6, "outputTokens": 2}}, ":event-type", "metadata"),
            _eventstream_frame({}, ":event-type", "messageStop"),
        ])
        captured: dict[str, Any] = {}

        def _bedrock_opener(request: Any, timeout: float = 0) -> Any:
            captured["url"] = request.full_url
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            captured["body"] = request.data or b""
            return _FakeResponse(bedrock_frames)

        credentials = {"env://AIRA_LIVE_PROVIDER_KEY": "AKIDLIVETESTKEY", "env://AIRA_LIVE_AWS_SECRET": "live-secret-key"}
        bedrock = client_for_profile(profile, lambda reference: credentials[reference], opener=_bedrock_opener)
        request = ProviderRequest(
            conversation_id="conversation-live",
            prompt="Remember how I brew tea.",
            idempotency_key="idem-bedrock",
            system="You are Aira.",
            history=({"role": "user", "content": "Remember how I brew tea."},),
        )
        chunks = list(bedrock.stream(profile, MODEL, request))
        check(
            "bedrock: the request goes to the model's converse-stream path",
            captured.get("url") == f"https://bedrock-runtime.eu-west-1.amazonaws.com/model/{MODEL}/converse-stream",
            str(captured.get("url")),
        )
        check(
            "bedrock: the system prompt and the message use the Converse shape",
            json.loads(captured.get("body") or b"{}").get("system") == [{"text": "You are Aira."}],
            str(captured.get("body"))[:200],
        )
        check(
            "bedrock: the request is signed with a SigV4 signature that verifies",
            _signature_verifies(captured, "live-secret-key", "eu-west-1"),
            str(captured.get("headers", {}).get("authorization"))[:200],
        )
        check("bedrock: the binary event stream is decoded to text", _text(chunks) == "Loose leaf.", repr(_text(chunks)))
        check(
            "bedrock: usage and the end of the stream are reported",
            any(chunk.usage for chunk in chunks) and any(chunk.finished for chunk in chunks),
            str(chunks)[:200],
        )
    finally:
        server.shutdown()
        server.server_close()
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
