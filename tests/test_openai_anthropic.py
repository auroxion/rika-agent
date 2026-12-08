import asyncio
import json

import httpx
import pytest

from src.providers import anthropic_provider as ap
from src.providers import openai_provider as op
from src.providers.base_provider import ProviderAuthError, ProviderQuotaError
from src.tools.schemas import ToolSchema


def run(c):
    return asyncio.run(c)


_REAL = httpx.AsyncClient


def patch_client(monkeypatch, module, handler):
    real = _REAL
    monkeypatch.setattr(module.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))


HISTORY = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": None, "tool_calls": [
        {"id": "t1", "type": "function", "function": {"name": "a", "arguments": '{"x": 1}'}},
        {"id": "t2", "type": "function", "function": {"name": "b", "arguments": "{}"}}]},
    {"role": "tool", "content": "r1", "tool_call_id": "t1"},
    {"role": "tool", "content": "r2", "tool_call_id": "t2"},
]


def test_to_anthropic_conversion():
    system, msgs = ap.to_anthropic(HISTORY)
    assert system == "sys"
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert [b["type"] for b in msgs[1]["content"]] == ["tool_use", "tool_use"]
    assert msgs[1]["content"][0]["input"] == {"x": 1}
    results = msgs[2]["content"]                      # both results merged in one user turn
    assert [b["tool_use_id"] for b in results] == ["t1", "t2"]


def test_anthropic_request_shape_and_parse(monkeypatch):
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["h"] = req.headers
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={
            "model": "claude-x", "usage": {"input_tokens": 3, "output_tokens": 4},
            "content": [{"type": "text", "text": "ok"},
                        {"type": "tool_use", "id": "u1", "name": "end_thinking", "input": {"message": "m"}}]})
    patch_client(monkeypatch, ap, handler)
    schema = ToolSchema(name="end_thinking", description="d",
                        parameters={"type": "object", "properties": {"message": {"type": "string"}}},
                        required_params=["message"])
    resp = run(ap.AnthropicProvider("sk-ant-test").request_with_tools(
        {"model": "gemini-2.0-flash", "messages": HISTORY}, [schema]))
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["h"]["x-api-key"] == "sk-ant-test" and seen["h"]["anthropic-version"]
    assert seen["body"]["model"].startswith("claude")          # foreign model name replaced
    assert seen["body"]["max_tokens"] > 0 and seen["body"]["system"] == "sys"
    assert seen["body"]["tools"][0]["input_schema"]["required"] == ["message"]
    assert resp.content == "ok"
    assert resp.tool_calls[0].name == "end_thinking" and resp.tool_calls[0].call_id == "u1"
    assert resp.tool_calls[0].arguments == {"message": "m"}


def test_openai_request_and_errors(monkeypatch):
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"model": "gpt", "choices": [{"message": {
            "content": "hello", "tool_calls": [
                {"id": "c1", "function": {"name": "f", "arguments": '{"q": "z"}'}}]}}]})
    patch_client(monkeypatch, op, handler)
    p = op.OpenAIProvider("sk-test")
    resp = run(p.request_with_tools({"model": "llama-3.3", "messages": HISTORY[:2]}, []))
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["body"]["model"] == "gpt-4o-mini"
    assert resp.content == "hello"

    patch_client(monkeypatch, op, lambda r: httpx.Response(401, text="bad"))
    with pytest.raises(ProviderAuthError):
        run(p.test_key())
    patch_client(monkeypatch, op, lambda r: httpx.Response(429, text="slow"))
    with pytest.raises(ProviderQuotaError):
        run(p.request({"model": "gpt-4o", "messages": []}))


def test_pool_and_keys():
    from src.providers.provider_pool import ProviderPool
    from src.utils.parse_keys import parse_keys
    pool = ProviderPool()
    assert type(pool._make_adapter("openai", "k")).__name__ == "OpenAIProvider"
    assert type(pool._make_adapter("claude", "k")).__name__ == "AnthropicProvider"
    assert pool._normalize("Claude") == "anthropic"
    assert parse_keys('claude:"sk-ant-abcdefghijk"') == {"claude": "sk-ant-abcdefghijk"}
