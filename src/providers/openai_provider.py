"""OpenAI provider: the official Chat Completions API (OpenAI-compatible shape).

Environment variables:
  OPENAI_API_KEY   key from https://platform.openai.com/api-keys
  OPENAI_BASE_URL  optional, empty = https://api.openai.com/v1
"""
from __future__ import annotations

import json
from typing import Any, AsyncGenerator, Dict, List

import httpx

from src.providers.base_provider import (BaseProvider, ProviderAuthError, ProviderQuotaError,
                                          ProviderTransientError, StructuredResponse)
from src.providers.endpoints import endpoint

_DEFAULT_MODEL = "gpt-4o-mini"


class OpenAIProvider(BaseProvider):
    SUPPORTS_FUNCTION_CALLING = True

    def __init__(self, api_key: str, provider_name: str = "openai"):
        super().__init__(api_key, provider_name)
        self.base_url = endpoint("openai")

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _fix_model(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(payload)
        m = (payload.get("model") or "").lower()
        # a model name from another provider (gemini, llama...) is not valid here
        if not m or m.startswith(("gemini", "llama", "meta/", "claude")) or "/" in m:
            payload["model"] = _DEFAULT_MODEL
        return payload

    def _raise(self, r: httpx.Response) -> None:
        if r.status_code in (401, 403):
            raise ProviderAuthError(f"OpenAI auth failed: {r.text[:200]}")
        if r.status_code == 429:
            raise ProviderQuotaError(f"OpenAI quota/rate limit (429): {r.text[:200]}")
        if r.status_code >= 400:
            raise ProviderTransientError(f"OpenAI HTTP {r.status_code}: {r.text[:200]}")

    async def request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(f"{self.base_url}/chat/completions",
                                  json=self._fix_model(payload), headers=self._headers())
            self._raise(r)
            data = r.json()
            return {"output": self._extract_openai_content(data.get("choices", [])),
                    "usage": data.get("usage", {})}

    async def request_with_tools(self, payload: Dict[str, Any], tool_schemas: List[Any]) -> StructuredResponse:
        payload = self._fix_model(payload)
        if tool_schemas:
            payload["tools"] = [s.to_openai() for s in tool_schemas]
            payload["tool_choice"] = "auto"
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(f"{self.base_url}/chat/completions",
                                  json=payload, headers=self._headers())
            self._raise(r)
            data = r.json()
            choices = data.get("choices", [])
            return StructuredResponse(
                content=self._extract_openai_content(choices),
                tool_calls=self._parse_openai_tool_calls(choices) if tool_schemas else [],
                usage=data.get("usage", {}), model=data.get("model", ""))

    async def stream(self, payload: Dict[str, Any]) -> AsyncGenerator[str, None]:
        payload = self._fix_model(payload)
        payload["stream"] = True
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{self.base_url}/chat/completions",
                                     json=payload, headers=self._headers()) as r:
                self._raise(r)
                async for line in r.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        if c := json.loads(raw)["choices"][0].get("delta", {}).get("content"):
                            yield c
                    except Exception:
                        continue

    async def test_key(self) -> bool:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(f"{self.base_url}/models", headers=self._headers())
            if r.status_code == 200:
                return True
            self._raise(r)
            raise ProviderTransientError(f"OpenAI test: {r.status_code}")
