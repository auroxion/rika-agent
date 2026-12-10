"""OpenCode-class provider catalog and protocol selection.

Catalog metadata is intentionally public: credentials are always supplied through
``ProviderProfile.credential_reference`` or an explicitly named ``*_reference``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from resilience_kit import AiraError, ErrorCode

from .models import ProviderKind, ProviderProfile, ProviderProtocol


@dataclass(frozen=True, slots=True)
class ProviderCatalogEntry:
    kind: ProviderKind
    display_name: str
    protocol: ProviderProtocol
    default_base_url: str | None = None


_OPENAI = ProviderProtocol.OPENAI_CHAT


def _openai(*kinds: ProviderKind) -> dict[ProviderKind, ProviderCatalogEntry]:
    return {kind: ProviderCatalogEntry(kind, kind.value.replace("-", " ").replace("_", " ").title(), _OPENAI) for kind in kinds}


CATALOG: Mapping[ProviderKind, ProviderCatalogEntry] = {
    **_openai(
        ProviderKind.AI_302, ProviderKind.ATOMIC_CHAT, ProviderKind.BASETEN, ProviderKind.CEREBRAS,
        ProviderKind.CLOUDFLARE_AI_GATEWAY, ProviderKind.CORTECS, ProviderKind.DEEP_INFRA,
        ProviderKind.DIGITALOCEAN, ProviderKind.FIREWORKS_AI, ProviderKind.FROGBOT,
        ProviderKind.GITHUB_COPILOT, ProviderKind.GITLAB_DUO, ProviderKind.GMI_CLOUD,
        ProviderKind.GROQ, ProviderKind.HUGGING_FACE, ProviderKind.HELICONE, ProviderKind.IO_NET,
        ProviderKind.LLAMA_CPP, ProviderKind.LM_STUDIO, ProviderKind.LLM_GATEWAY, ProviderKind.MINIMAX,
        ProviderKind.MISTRAL, ProviderKind.MODAL, ProviderKind.MOONSHOT_AI, ProviderKind.NEBIUS_TOKEN_FACTORY,
        ProviderKind.NVIDIA, ProviderKind.OLLAMA_CLOUD, ProviderKind.OPENAI, ProviderKind.OPENAI_COMPATIBLE,
        ProviderKind.OPENCODE_ZEN, ProviderKind.OPENROUTER, ProviderKind.OVHCLOUD_AI_ENDPOINTS,
        ProviderKind.PERPLEXITY, ProviderKind.POOLSIDE, ProviderKind.SAP_AI_CORE, ProviderKind.SCALEWAY,
        ProviderKind.SNOWFLAKE_CORTEX, ProviderKind.STACKIT, ProviderKind.TOGETHER_AI,
        ProviderKind.VENICE_AI, ProviderKind.VERCEL_AI_GATEWAY, ProviderKind.XAI, ProviderKind.Z_AI,
        ProviderKind.ZENMUX, ProviderKind.LOCAL, ProviderKind.CUSTOM,
    ),
    ProviderKind.ANTHROPIC: ProviderCatalogEntry(ProviderKind.ANTHROPIC, "Anthropic", ProviderProtocol.ANTHROPIC_MESSAGES, "https://api.anthropic.com/v1"),
    ProviderKind.AMAZON_BEDROCK: ProviderCatalogEntry(ProviderKind.AMAZON_BEDROCK, "Amazon Bedrock", ProviderProtocol.AWS_BEDROCK),
    ProviderKind.AZURE_OPENAI: ProviderCatalogEntry(ProviderKind.AZURE_OPENAI, "Azure OpenAI", ProviderProtocol.AZURE_OPENAI),
    ProviderKind.AZURE_COGNITIVE_SERVICES: ProviderCatalogEntry(ProviderKind.AZURE_COGNITIVE_SERVICES, "Azure Cognitive Services", ProviderProtocol.AZURE_OPENAI),
    ProviderKind.CLOUDFLARE_WORKERS_AI: ProviderCatalogEntry(ProviderKind.CLOUDFLARE_WORKERS_AI, "Cloudflare Workers AI", ProviderProtocol.CLOUDFLARE_WORKERS),
    ProviderKind.DEEPSEEK: ProviderCatalogEntry(ProviderKind.DEEPSEEK, "DeepSeek", _OPENAI, "https://api.deepseek.com/v1"),
    ProviderKind.GOOGLE_GEMINI: ProviderCatalogEntry(ProviderKind.GOOGLE_GEMINI, "Google Gemini", ProviderProtocol.GOOGLE_GEMINI, "https://generativelanguage.googleapis.com/v1beta"),
    ProviderKind.GOOGLE_VERTEX_AI: ProviderCatalogEntry(ProviderKind.GOOGLE_VERTEX_AI, "Google Vertex AI", ProviderProtocol.GOOGLE_VERTEX),
    ProviderKind.OLLAMA: ProviderCatalogEntry(ProviderKind.OLLAMA, "Ollama", ProviderProtocol.OLLAMA, "http://127.0.0.1:11434"),
}

# Well-known, vendor-stable OpenAI-compatible endpoints for catalog kinds whose
# `_openai(...)` entry ships without one; without a default, `base_url_for`
# refuses to run the profile until the user types a URL by hand.  Live-verified
# against the real API during provider testing (2026-10-15).  Kinds absent here
# still require an explicit ``configuration.base_url``.
_DEFAULT_BASE_URLS: Mapping[ProviderKind, str] = {
    ProviderKind.GROQ: "https://api.groq.com/openai/v1",
}

CATALOG = {
    kind: (
        entry
        if entry.default_base_url is not None or kind not in _DEFAULT_BASE_URLS
        else ProviderCatalogEntry(entry.kind, entry.display_name, entry.protocol, _DEFAULT_BASE_URLS[kind])
    )
    for kind, entry in CATALOG.items()
}


def entry_for(kind: ProviderKind) -> ProviderCatalogEntry:
    try:
        return CATALOG[kind]
    except KeyError as exc:  # Defensive even though the catalog should be exhaustive.
        raise AiraError(ErrorCode.VALIDATION, "The selected provider identity is not supported.", "provider", False) from exc


def protocol_for(profile: ProviderProfile) -> ProviderProtocol:
    configured = profile.configuration.get("protocol")
    if configured is None:
        return entry_for(profile.kind).protocol
    try:
        return ProviderProtocol(str(configured))
    except ValueError as exc:
        raise AiraError(ErrorCode.VALIDATION, "The selected provider protocol is not supported.", "provider", False) from exc


def base_url_for(profile: ProviderProfile) -> str:
    configured = profile.configuration.get("base_url")
    if isinstance(configured, str) and configured.startswith(("https://", "http://")):
        return configured.rstrip("/")
    default = entry_for(profile.kind).default_base_url
    if default is not None:
        return default.rstrip("/")
    raise AiraError(ErrorCode.VALIDATION, "The provider profile requires a valid base URL.", "provider", False)
