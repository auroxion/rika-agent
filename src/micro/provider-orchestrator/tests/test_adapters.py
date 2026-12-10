"""Adapter payload regressions.

The generation-settings work rewrote every streaming adapter's payload line and
dropped the assignment, so ``payload`` was never bound and every provider call
raised ``NameError``. These tests keep the payload-building result bound and
check that the user's sampling choices actually reach the request body.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from provider_orchestrator.adapters import OpenAICompatibleClient
from provider_orchestrator.models import (
    Capability,
    GenerationSettings,
    ModelSpec,
    ProviderKind,
    ProviderProfile,
    ProviderRequest,
)

ADAPTERS_SOURCE = Path(__file__).resolve().parents[1] / "src" / "provider_orchestrator" / "adapters.py"

#: Helpers that build a provider payload and return it. Their result has to be
#: bound to ``payload``; calling one as a bare statement throws the body away.
PAYLOAD_BUILDERS = {
    "_sampling",
    "_responses_sampling",
    "_anthropic_sampling",
    "_gemini_sampling",
    "_ollama_sampling",
    "_bedrock_sampling",
}


class _FakeResponse:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines

    def __iter__(self) -> Iterator[bytes]:
        return iter(self._lines)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _profile() -> ProviderProfile:
    return ProviderProfile(
        provider_id="provider-test",
        display_name="Test provider",
        kind=ProviderKind.OPENAI,
        credential_reference="keyring://aira-desktop/provider-test",
        models=(ModelSpec(model_id="model-test", capabilities=frozenset({Capability.CHAT}), context_window=8192),),
        configuration={"base_url": "https://provider.test/v1"},
    )


def _request(settings: GenerationSettings | None = None) -> ProviderRequest:
    return ProviderRequest(
        conversation_id="conversation-1",
        prompt="Say hello",
        idempotency_key="idempotency-1",
        generation=settings,
    )


def _capture_client(bodies: list[dict[str, Any]]) -> OpenAICompatibleClient:
    def opener(request: Any, timeout: float | None = None) -> _FakeResponse:
        bodies.append(json.loads(request.data.decode("utf-8")))
        return _FakeResponse(
            [
                b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n',
                b"data: [DONE]\n\n",
            ]
        )

    return OpenAICompatibleClient(lambda reference: "secret-value", opener=opener)


def test_chat_completions_stream_sends_the_payload() -> None:
    bodies: list[dict[str, Any]] = []
    client = _capture_client(bodies)

    chunks = list(client.stream(_profile(), "model-test", _request()))

    assert [chunk.content for chunk in chunks if chunk.content] == ["hello"]
    assert bodies == [
        {
            "model": "model-test",
            "messages": [{"role": "user", "content": "Say hello"}],
            "stream": True,
        }
    ]


def test_chat_completions_stream_carries_sampling_settings() -> None:
    bodies: list[dict[str, Any]] = []
    client = _capture_client(bodies)
    settings = GenerationSettings(temperature=0, top_p=0.9, max_output_tokens=256, seed=7)

    list(client.stream(_profile(), "model-test", _request(settings)))

    body = bodies[0]
    assert body["temperature"] == 0
    assert body["top_p"] == 0.9
    assert body["max_tokens"] == 256
    assert body["seed"] == 7


def test_no_adapter_discards_its_payload() -> None:
    tree = ast.parse(ADAPTERS_SOURCE.read_text(encoding="utf-8"))
    discarded: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr):
            continue
        call = node.value
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        if call.func.id in PAYLOAD_BUILDERS:
            discarded.append(f"{call.func.id} on line {call.lineno}")
    assert discarded == [], f"payload builder result is thrown away: {discarded}"


@pytest.mark.parametrize("builder", sorted(PAYLOAD_BUILDERS))
def test_payload_builders_return_the_payload(builder: str) -> None:
    module = ast.parse(ADAPTERS_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == builder
    )
    returns = [node for node in ast.walk(function) if isinstance(node, ast.Return)]
    assert returns, f"{builder} does not return the payload it edited"
