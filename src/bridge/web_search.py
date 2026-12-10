"""Web search providers the bridge calls itself.

The agent's web_search tool used to be a DuckDuckGo HTML scrape run inside the
sandbox, which is why the Web search settings panel changed nothing. These are the
services that panel offers, called from the bridge with the key the user stored in
the OS keyring. DuckDuckGo stays available and needs no key.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_TIMEOUT = 15.0

#: Providers that need an API key before they can answer.
KEYED_PROVIDERS = ("tavily", "brave", "serper", "exa")
#: Providers that answer without a key.
KEYLESS_PROVIDERS = ("duckduckgo", "searxng")
PROVIDERS = KEYED_PROVIDERS + KEYLESS_PROVIDERS


class SearchError(RuntimeError):
    """A provider refused or failed the search; the message is safe to show."""


def _request_json(
    url: str,
    *,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    body = None if data is None else json.dumps(data).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"accept": "application/json", **(headers or {})},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            detail = ""
        raise SearchError(f"{error.code} {error.reason}{(': ' + detail) if detail else ''}") from error
    except urllib.error.URLError as error:
        raise SearchError(f"the search service is unreachable ({error.reason})") from error
    except (OSError, ValueError) as error:
        raise SearchError(str(error)) from error


def _clean(value: Any, limit: int = 300) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _rows(items: Any, *, title_key: str, url_key: str, snippet_key: str, limit: int) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    if not isinstance(items, list):
        return results
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        url = _clean(item.get(url_key), 2000)
        if not url.startswith(("http://", "https://")):
            continue
        results.append(
            {
                "title": _clean(item.get(title_key), 200) or url,
                "url": url,
                "snippet": _clean(item.get(snippet_key)),
            }
        )
    return results


def _tavily(query: str, count: int, depth: str, api_key: str, timeout: float) -> list[dict[str, str]]:
    payload = {
        "api_key": api_key,
        "query": query,
        "max_results": count,
        "search_depth": "advanced" if depth == "advanced" else "basic",
        "include_answer": False,
    }
    body = _request_json("https://api.tavily.com/search", data=payload, timeout=timeout)
    return _rows(body.get("results") if isinstance(body, dict) else None, title_key="title", url_key="url", snippet_key="content", limit=count)


def _brave(query: str, count: int, depth: str, api_key: str, timeout: float) -> list[dict[str, str]]:
    params = urllib.parse.urlencode({"q": query, "count": count})
    body = _request_json(
        f"https://api.search.brave.com/res/v1/web/search?{params}",
        headers={"x-subscription-token": api_key},
        timeout=timeout,
    )
    web = body.get("web") if isinstance(body, dict) else None
    items = web.get("results") if isinstance(web, dict) else None
    return _rows(items, title_key="title", url_key="url", snippet_key="description", limit=count)


def _serper(query: str, count: int, depth: str, api_key: str, timeout: float) -> list[dict[str, str]]:
    body = _request_json(
        "https://google.serper.dev/search",
        data={"q": query, "num": count},
        headers={"x-api-key": api_key},
        timeout=timeout,
    )
    return _rows(body.get("organic") if isinstance(body, dict) else None, title_key="title", url_key="link", snippet_key="snippet", limit=count)


def _exa(query: str, count: int, depth: str, api_key: str, timeout: float) -> list[dict[str, str]]:
    characters = 900 if depth == "advanced" else 300
    body = _request_json(
        "https://api.exa.ai/search",
        data={"query": query, "numResults": count, "contents": {"text": {"maxCharacters": characters}}},
        headers={"x-api-key": api_key},
        timeout=timeout,
    )
    return _rows(body.get("results") if isinstance(body, dict) else None, title_key="title", url_key="url", snippet_key="text", limit=count)


def _searxng(query: str, count: int, depth: str, api_key: str, timeout: float, base_url: str) -> list[dict[str, str]]:
    root = (base_url or "").strip().rstrip("/")
    if not root.startswith(("http://", "https://")):
        raise SearchError("the SearXNG instance address is not an http(s) URL")
    params = urllib.parse.urlencode({"q": query, "format": "json"})
    body = _request_json(f"{root}/search?{params}", timeout=timeout)
    return _rows(body.get("results") if isinstance(body, dict) else None, title_key="title", url_key="url", snippet_key="content", limit=count)


_DISPATCH = {
    "tavily": _tavily,
    "brave": _brave,
    "serper": _serper,
    "exa": _exa,
}


def search(
    provider: str,
    query: str,
    count: int,
    *,
    depth: str = "basic",
    api_key: str = "",
    base_url: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> list[dict[str, str]]:
    """Run one search and return title, url and snippet rows."""
    name = (provider or "").strip().lower()
    if name not in PROVIDERS:
        raise SearchError(f"unknown search service {provider!r}")
    if not query.strip():
        raise SearchError("a search query is required")
    count = max(1, min(10, count))
    if name in KEYED_PROVIDERS and not api_key.strip():
        raise SearchError(f"{name} needs an API key")
    if name == "searxng":
        return _searxng(query, count, depth, api_key, timeout, base_url)
    if name == "duckduckgo":
        raise SearchError("duckduckgo is run inside the chat sandbox, not here")
    return _DISPATCH[name](query, count, depth, api_key, timeout)
