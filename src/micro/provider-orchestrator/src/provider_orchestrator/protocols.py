"""Provider adapter protocols intentionally independent of any SDK."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from .models import ProviderProfile, ProviderRequest, ProviderChunk


class ProviderClient(Protocol):
    """A real provider adapter selected by profile id.

    Implementations resolve credential references at invocation time through the
    desktop credential boundary; raw tokens never enter an orchestrator model,
    store record, activity event, or exception payload.
    """

    def stream(self, profile: ProviderProfile, model_id: str, request: ProviderRequest) -> Iterator[ProviderChunk]: ...

    def health_check(self, profile: ProviderProfile) -> bool: ...
