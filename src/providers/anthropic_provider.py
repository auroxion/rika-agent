"""Anthropic (Claude) provider: native Messages API. NOT OpenAI-compatible.

Differences handled here:
  - POST {base}/v1/messages with x-api-key and anthropic-version headers
  - the system prompt is a top-level field, not a message
  - max_tokens is required
  - tools use input_schema; calls come back as tool_use content blocks and
    results go back as tool_result blocks inside a user message

The rest of the app speaks OpenAI-style messages, so to_anthropic() converts.

Environment variables:
  ANTHROPIC_API_KEY   key from https://console.anthropic.com
  ANTHROPIC_BASE_URL  optional, empty = https://api.anthropic.com
"""
from __future__ import annotations

import json
from typing import Any, AsyncGenerator, Dict, List, Tuple

import httpx

from src.providers.base_provider import (BaseProvider, ProviderAuthError, ProviderQuotaError,
                                          ProviderTransientError, StructuredResponse, ToolCall)
from src.providers.endpoints import endpoint

_DEFAULT_MODEL = "claude-sonnet-4-5"
_API_VERSION = "2023-06-01"
_MAX_TOKENS = 4096


def _text_blocks(content: Any) -> List[Dict[str, Any]]:
    if content is None or content == "":
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return list(content)  # already a list of blocks


def to_anthropic(messages: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
    """OpenAI-style messages -> (system text, Anthropic messages)."""
    system_parts: List[str] = []
    out: List[Dict[str, Any]] = []

    def push(role: str, blocks: List[Dict[str, Any]]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:      # roles must alternate: merge
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m.get("role")
        if role == "system":
            if isinstance(m.get("content"), str):
                system_parts.append(m["content"])
        elif role == "assistant":
            blocks = _text_blocks(m.get("content"))
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                raw = fn.get("arguments", "{}")
                try:
                    args = json.loads(raw) if isinstance(raw, str) else (raw or {})
                except json.JSONDecodeError:
                    args = {}
                blocks.append({"type": "tool_use", "id": tc.get("id", ""),
                               "name": fn.get("name", ""), "input": args})
            push("assistant", blocks)
        elif role == "tool":
            push("user", [{"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                           "content": str(m.get("content", ""))}])
        else:
            push("user", _text_blocks(m.get("content")))
    if out and out[0]["role"] != "user":         # must start with a user turn
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(start)"}]})
    return "\n\n".join(system_parts), out


class AnthropicProvider(BaseProvider):
    SUPPORTS_FUNCTION_CALLING = True

    def __init__(self, api_key: str, provider_name: str = "anthropic"):
        super().__init__(api_key, provider_name)
        self.base_url = endpoint("anthropic")

    def _headers(self) -> Dict[str, str]:
        return {"x-api-key": self.api_key, "anthropic-version": _API_VERSION,
                "content-type": "application/json"}

    def _raise(self, r: httpx.Response) -> None:
        if r.status_code in (401, 403):
            raise ProviderAuthError(f"Anthropic auth failed: {r.text[:200]}")
        if r.status_code in (429, 529):
            raise ProviderQuotaError(f"Anthropic quota/overloaded ({r.status_code}): {r.text[:200]}")
        if r.status_code >= 400:
            raise ProviderTransientError(f"Anthropic HTTP {r.status_code}: {r.text[:200]}")

    def _body(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        system, messages = to_anthropic(payload.get("messages", []))
        model = payload.get("model") or ""
        if not model.lower().startswith("claude"):
            model = _DEFAULT_MODEL
        body: Dict[str, Any] = {"model": model, "messages": messages,
                                "max_tokens": payload.get("max_tokens") or _MAX_TOKENS}
        if system:
            body["system"] = system
        if payload.get("temperature") is not None:
            body["temperature"] = payload["temperature"]
        return body

    @staticmethod
    def _parse(data: Dict[str, Any]) -> StructuredResponse:
        text, calls = [], []
        for b in data.get("content", []) or []:
            if b.get("type") == "text":
                text.append(b.get("text", ""))
            elif b.get("type") == "tool_use":
                calls.append(ToolCall(name=b.get("name", ""), arguments=b.get("input") or {},
                                      call_id=b.get("id", "")))
        u = data.get("usage", {}) or {}
        usage = {"prompt_tokens": u.get("input_tokens", 0), "completion_tokens": u.get("output_tokens", 0)}
        return StructuredResponse(content="".join(text), tool_calls=calls, usage=usage,
                                  model=data.get("model", ""))

    async def _post(self, body: Dict[str, Any]) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(f"{self.base_url}/v1/messages", json=body, headers=self._headers())
            self._raise(r)
            return r.json()

    async def request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        resp = self._parse(await self._post(self._body(payload)))
        return {"output": resp.content, "usage": resp.usage}

    async def request_with_tools(self, payload: Dict[str, Any], tool_schemas: List[Any]) -> StructuredResponse:
        body = self._body(payload)
        if tool_schemas:
            tools = []
            for s in tool_schemas:
                fn = s.to_openai()["function"]
                tools.append({"name": fn["name"], "description": fn["description"],
                              "input_schema": fn["parameters"]})
            body["tools"] = tools
            body["tool_choice"] = {"type": "auto"}
        return self._parse(await self._post(body))

    async def stream(self, payload: Dict[str, Any]) -> AsyncGenerator[str, None]:
        body = self._body(payload)
        body["stream"] = True
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{self.base_url}/v1/messages",
                                     json=body, headers=self._headers()) as r:
                self._raise(r)
                async for line in r.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        ev = json.loads(line[6:])
                        if ev.get("type") == "content_block_delta" and ev["delta"].get("type") == "text_delta":
                            yield ev["delta"]["text"]
                    except Exception:
                        continue

    async def test_key(self) -> bool:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(f"{self.base_url}/v1/models", headers=self._headers())
            if r.status_code == 200:
                return True
            self._raise(r)
            raise ProviderTransientError(f"Anthropic test: {r.status_code}")
