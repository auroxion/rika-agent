import pytest

from src.providers.endpoints import DEFAULT_ENDPOINTS, custom_endpoint


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for p in DEFAULT_ENDPOINTS:
        monkeypatch.delenv(f"{p.upper()}_BASE_URL", raising=False)
    monkeypatch.delenv("VERCEL_GATEWAY_URL", raising=False)


def make(name):
    if name == "groq":
        from src.providers.groq_provider import GroqProvider as P
    elif name == "openrouter":
        from src.providers.openrouter_provider import OpenRouterProvider as P
    elif name == "openai":
        from src.providers.openai_provider import OpenAIProvider as P
    elif name == "anthropic":
        from src.providers.anthropic_provider import AnthropicProvider as P
    elif name == "nvidia":
        from src.providers.nvidia_provider import NvidiaProvider as P
    else:
        from src.providers.vercel_provider import VercelProvider as P
    return P("k")


@pytest.mark.parametrize("name", ["groq", "openrouter", "nvidia", "vercel", "openai", "anthropic"])
def test_default_and_custom(name, monkeypatch):
    assert make(name).base_url == DEFAULT_ENDPOINTS[name]
    monkeypatch.setenv(f"{name.upper()}_BASE_URL", "")
    assert make(name).base_url == DEFAULT_ENDPOINTS[name]          # empty = default
    monkeypatch.setenv(f"{name.upper()}_BASE_URL", " https://my.proxy/v1/ ")
    assert make(name).base_url == "https://my.proxy/v1"            # trimmed, no trailing slash


def test_vercel_legacy_var_still_works(monkeypatch):
    monkeypatch.setenv("VERCEL_GATEWAY_URL", "https://old.example/v1")
    assert make("vercel").base_url == "https://old.example/v1"
    monkeypatch.setenv("VERCEL_BASE_URL", "https://new.example/v1")
    assert make("vercel").base_url == "https://new.example/v1"


def test_gemini_client_uses_custom_endpoint(monkeypatch):
    from src.providers import gemini_provider as g
    monkeypatch.setenv("GEMINI_BASE_URL", "https://gem.example")
    c = g.GeminiProvider("k")._client()
    assert c._api_client._http_options.base_url.startswith("https://gem.example")
    monkeypatch.delenv("GEMINI_BASE_URL")
    c = g.GeminiProvider("k")._client()
    assert "googleapis.com" in c._api_client._http_options.base_url


def test_ollama_is_gone():
    import pathlib
    assert not pathlib.Path("src/providers/ollama_provider.py").exists()
    from src.utils.parse_keys import parse_keys
    assert parse_keys('ollama:"abcdefghijklmnop"') == {}


def test_model_and_priority_env_overrides(monkeypatch):
    from src.config import Config
    monkeypatch.setenv("GROQ_MODEL", "my-groq-model")
    monkeypatch.setenv("OPENAI_MODEL", " gpt-x ")
    monkeypatch.setenv("PROVIDER_PRIORITY", "openai, groq")
    cfg = Config.load()
    assert cfg.groq_model == "my-groq-model" and cfg.openai_model == "gpt-x"
    assert cfg.default_provider_priority[:2] == ["openai", "groq"]
    monkeypatch.delenv("GROQ_MODEL"); monkeypatch.delenv("OPENAI_MODEL"); monkeypatch.delenv("PROVIDER_PRIORITY")
    cfg = Config.load()
    assert cfg.groq_model == "llama-3.3-70b-versatile"
