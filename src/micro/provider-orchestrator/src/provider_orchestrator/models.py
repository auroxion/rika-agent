"""Typed public data contracts for provider orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping


class ProviderKind(StrEnum):
    """Named provider identities available in the OpenCode-compatible catalog."""

    AI_302 = "302-ai"
    AMAZON_BEDROCK = "amazon-bedrock"
    ANTHROPIC = "anthropic"
    ATOMIC_CHAT = "atomic-chat"
    AZURE_OPENAI = "azure-openai"
    AZURE_COGNITIVE_SERVICES = "azure-cognitive-services"
    BASETEN = "baseten"
    CEREBRAS = "cerebras"
    CLOUDFLARE_AI_GATEWAY = "cloudflare-ai-gateway"
    CLOUDFLARE_WORKERS_AI = "cloudflare-workers-ai"
    CORTECS = "cortecs"
    DEEPSEEK = "deepseek"
    DEEP_INFRA = "deep-infra"
    DIGITALOCEAN = "digitalocean"
    FIREWORKS_AI = "fireworks-ai"
    FROGBOT = "frogbot"
    GITHUB_COPILOT = "github-copilot"
    GITLAB_DUO = "gitlab-duo"
    GMI_CLOUD = "gmi-cloud"
    GOOGLE_GEMINI = "google-gemini"
    GOOGLE_VERTEX_AI = "google-vertex-ai"
    GROQ = "groq"
    HUGGING_FACE = "hugging-face"
    HELICONE = "helicone"
    IO_NET = "io-net"
    LLAMA_CPP = "llama-cpp"
    LM_STUDIO = "lm-studio"
    LLM_GATEWAY = "llm-gateway"
    MINIMAX = "minimax"
    MISTRAL = "mistral"
    MODAL = "modal"
    MOONSHOT_AI = "moonshot-ai"
    NEBIUS_TOKEN_FACTORY = "nebius-token-factory"
    NVIDIA = "nvidia"
    OLLAMA = "ollama"
    OLLAMA_CLOUD = "ollama-cloud"
    OPENAI = "openai"
    OPENAI_COMPATIBLE = "openai_compatible"
    OPENCODE_ZEN = "opencode-zen"
    OPENROUTER = "openrouter"
    OVHCLOUD_AI_ENDPOINTS = "ovhcloud-ai-endpoints"
    PERPLEXITY = "perplexity"
    POOLSIDE = "poolside"
    SAP_AI_CORE = "sap-ai-core"
    SCALEWAY = "scaleway"
    SNOWFLAKE_CORTEX = "snowflake-cortex"
    STACKIT = "stackit"
    TOGETHER_AI = "together-ai"
    VENICE_AI = "venice-ai"
    VERCEL_AI_GATEWAY = "vercel-ai-gateway"
    XAI = "xai"
    Z_AI = "z-ai"
    ZENMUX = "zenmux"
    LOCAL = "local"
    CUSTOM = "custom"


class ProviderProtocol(StrEnum):
    """Wire protocols implemented locally without a vendor SDK dependency."""

    OPENAI_CHAT = "openai_chat"
    OPENAI_RESPONSES = "openai_responses"
    ANTHROPIC_MESSAGES = "anthropic_messages"
    GOOGLE_GEMINI = "google_gemini"
    GOOGLE_VERTEX = "google_vertex"
    AZURE_OPENAI = "azure_openai"
    AWS_BEDROCK = "aws_bedrock"
    CLOUDFLARE_WORKERS = "cloudflare_workers"
    OLLAMA = "ollama"


class Capability(StrEnum):
    CHAT = "chat"
    TOOLS = "tools"
    VISION = "vision"
    REASONING = "reasoning"
    EMBEDDINGS = "embeddings"


class UsageCertainty(StrEnum):
    REPORTED = "reported"
    ERROR_CONFIRMED = "error_confirmed"
    ESTIMATED = "estimated"


class HealthState(StrEnum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class ModelSpec:
    model_id: str
    capabilities: frozenset[Capability]
    context_window: int

    def __post_init__(self) -> None:
        if not self.model_id or len(self.model_id) > 128:
            raise ValueError("model_id must be a non-empty identifier")
        if Capability.CHAT not in self.capabilities:
            raise ValueError("every routed model must support chat")
        if self.context_window < 1:
            raise ValueError("context_window must be positive")


@dataclass(frozen=True, slots=True)
class ProviderModelRemoval:
    """Public, credential-free outcome of one durable provider model removal."""

    provider_id: str
    model_id: str
    removed_provider: bool
    profile: "ProviderProfile | None"


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    provider_id: str
    display_name: str
    kind: ProviderKind
    credential_reference: str
    models: tuple[ModelSpec, ...]
    priority: int = 100
    enabled: bool = True
    configuration: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.provider_id or len(self.provider_id) > 128:
            raise ValueError("provider_id must be a non-empty identifier")
        if not self.display_name.strip():
            raise ValueError("display_name must be non-empty")
        if not self.credential_reference.startswith(("keyring://", "secret://", "env://")):
            raise ValueError("credential_reference must be an approved external reference")
        if not self.models:
            raise ValueError("provider profile must declare at least one model")
        if len({model.model_id for model in self.models}) != len(self.models):
            raise ValueError("provider profile model ids must be unique")
        _assert_public_configuration(self.configuration)
        transport = self.configuration.get("protocol")
        if transport is not None:
            try:
                ProviderProtocol(str(transport))
            except ValueError as exc:
                raise ValueError("provider configuration protocol is unsupported") from exc

    def model(self, model_id: str) -> ModelSpec | None:
        return next((item for item in self.models if item.model_id == model_id), None)


def _assert_public_configuration(value: Any, path: str = "configuration") -> None:
    """Reject raw/secondary credential fields before metadata can reach storage."""

    forbidden = ("api_key", "apikey", "secret", "password", "access_token", "refresh_token", "credential")
    if isinstance(value, Mapping):
        for key, nested in value.items():
            normalized = str(key).lower().replace("-", "_")
            if normalized.endswith("_reference"):
                if not isinstance(nested, str) or not nested.startswith(("keyring://", "secret://", "env://")):
                    raise ValueError(f"{path}.{key} must be an approved external reference")
                continue
            if any(marker in normalized for marker in forbidden):
                raise ValueError(f"{path} must not contain raw credentials")
            _assert_public_configuration(nested, f"{path}.{key}")
    elif isinstance(value, (tuple, list)):
        for index, nested in enumerate(value):
            _assert_public_configuration(nested, f"{path}[{index}]")


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A provider-neutral tool definition advertised to the model."""

    name: str
    description: str
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        import re

        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.name):
            raise ValueError("tool name must be 1-64 characters of [a-zA-Z0-9_-]")
        if not self.description.strip():
            raise ValueError("tool description must be non-empty")


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One complete tool invocation requested by the model."""

    call_id: str
    name: str
    arguments: str  # raw JSON object text as produced by the provider

    def decoded_arguments(self) -> dict[str, Any]:
        import json

        try:
            value = json.loads(self.arguments or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"tool arguments were not valid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise ValueError("tool arguments must decode to a JSON object")
        return value


@dataclass(frozen=True, slots=True)
class GenerationSettings:
    """Sampling controls the user chose for this request.

    ``None`` means "leave it to the provider", which is different from a
    deliberate zero (temperature 0 is a real, common choice), so every field
    stays optional and an empty settings object adds nothing to the payload.
    """

    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    max_output_tokens: int | None = None
    frequency_penalty: float | None = None
    presence_penalty: float | None = None
    seed: int | None = None
    stop: tuple[str, ...] = ()
    service_tier: str | None = None
    thinking_budget: int | None = None

    def __post_init__(self) -> None:
        def number(name: str, value: Any, low: float, high: float) -> None:
            if value is None:
                return
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a number when provided")
            if not low <= float(value) <= high:
                raise ValueError(f"{name} must be between {low} and {high}")

        def whole(name: str, value: Any, low: int, high: int | None = None) -> None:
            if value is None:
                return
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be a whole number when provided")
            if value < low:
                raise ValueError(f"{name} must be at least {low}")
            if high is not None and value > high:
                raise ValueError(f"{name} must be at most {high}")

        number("temperature", self.temperature, 0.0, 2.0)
        number("top_p", self.top_p, 0.0, 1.0)
        whole("top_k", self.top_k, 1, 1000)
        whole("max_output_tokens", self.max_output_tokens, 1)
        number("frequency_penalty", self.frequency_penalty, -2.0, 2.0)
        number("presence_penalty", self.presence_penalty, -2.0, 2.0)
        whole("seed", self.seed, 0, 2_147_483_647)
        whole("thinking_budget", self.thinking_budget, 1024)
        if self.stop:
            if not isinstance(self.stop, tuple) or len(self.stop) > 4:
                raise ValueError("at most four stop sequences are supported")
            for item in self.stop:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError("stop sequences must be non-empty strings")
        if self.service_tier is not None and self.service_tier not in {"standard", "flex", "priority"}:
            raise ValueError("service_tier must be standard, flex or priority")

    def is_empty(self) -> bool:
        """True when the user asked for nothing, so the provider decides."""
        return self == GenerationSettings()


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    conversation_id: str
    prompt: str
    idempotency_key: str
    required_capabilities: frozenset[Capability] = field(default_factory=lambda: frozenset({Capability.CHAT}))
    pinned_provider_id: str | None = None
    pinned_model_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    tools: tuple[ToolSpec, ...] = ()
    history: tuple[Mapping[str, Any], ...] = ()
    system: str | None = None
    generation: GenerationSettings | None = None

    def __post_init__(self) -> None:
        if not self.conversation_id or not self.idempotency_key:
            raise ValueError("conversation_id and idempotency_key are required")
        if not self.prompt:
            raise ValueError("prompt must be non-empty")
        if self.system is not None and not self.system.strip():
            raise ValueError("system instructions must be non-empty when provided")
        if Capability.CHAT not in self.required_capabilities:
            raise ValueError("chat capability is always required")
        if self.pinned_provider_id is None and self.pinned_model_id is not None:
            raise ValueError("a pinned model requires a pinned provider")
        names = [tool.name for tool in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("tool names must be unique")
        for message in self.history:
            if not isinstance(message, Mapping) or message.get("role") not in {"user", "assistant", "tool"}:
                raise ValueError("history messages must be mappings with a known role")


@dataclass(frozen=True, slots=True)
class ProviderChunk:
    content: str
    finished: bool = False
    usage: Mapping[str, int] | None = None
    tool_calls: tuple[ToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class ProviderRoute:
    provider_id: str
    model_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    conversation_id: str
    provider_id: str
    model_id: str
    input_tokens: int | None
    output_tokens: int | None
    certainty: UsageCertainty
    recorded_at: datetime
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    provider_id: str
    state: HealthState
    checked_at: datetime
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderActivity:
    event_type: str
    provider_id: str
    model_id: str | None
    payload: Mapping[str, Any]
