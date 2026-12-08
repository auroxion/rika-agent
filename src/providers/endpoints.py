"""Custom endpoint lookup. Every provider reads <PROVIDER>_BASE_URL from the environment.

Empty or unset means the provider's default endpoint.
"""
import os
from typing import Optional

DEFAULT_ENDPOINTS = {
    "gemini": "",  # the google-genai SDK picks its own default
    "groq": "https://api.groq.com/openai",
    "openrouter": "https://openrouter.ai",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "vercel": "https://ai-gateway.vercel.sh/v1",
}


def custom_endpoint(provider: str, *legacy_vars: str) -> Optional[str]:
    """Return the user's endpoint (no trailing slash) or None for the default."""
    for var in (f"{provider.upper()}_BASE_URL", *legacy_vars):
        val = os.environ.get(var, "").strip()
        if val:
            return val.rstrip("/")
    return None


def endpoint(provider: str, *legacy_vars: str) -> str:
    return custom_endpoint(provider, *legacy_vars) or DEFAULT_ENDPOINTS[provider]
