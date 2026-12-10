from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum

class ProviderKind(StrEnum):
    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    LOCAL = "local"

@dataclass(frozen=True)
class ProviderProfile:
    provider_id: str
    kind: ProviderKind
    models: tuple[str, ...]
    credential_key: str

@dataclass(frozen=True)
class StreamChunk:
    content: str
    finished: bool = False

class ProviderRouter:
    def __init__(self) -> None:
        self._profiles: dict[str, ProviderProfile] = {}
    def register(self, profile: ProviderProfile) -> None:
        if profile.provider_id in self._profiles:
            raise ValueError("duplicate provider profile")
        self._profiles[profile.provider_id] = profile
    def route(self, model: str) -> ProviderProfile:
        matches = [profile for profile in self._profiles.values() if model in profile.models]
        if len(matches) != 1:
            raise ValueError("model must resolve to exactly one provider")
        return matches[0]
