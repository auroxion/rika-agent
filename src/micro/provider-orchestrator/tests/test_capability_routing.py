"""Capabilities have to survive the store, and the router has to match on them.

A provider profile keeps its models' capabilities inside the profile's
configuration JSON, so a restart rebuilds them from storage and the router
matches every request against them. Two failures hide behind one message here:

* a model that declares tool calling loses it across the round trip, so every
  agentic run stops before a tool is reached;
* nothing is configured at all, which used to report the same capability
  message and send the reader looking for a capability bug in a profile that
  does not exist.
"""

from __future__ import annotations

import pytest

from desktop_store import DesktopStore
from provider_orchestrator import ProviderOrchestrator
from provider_orchestrator.models import (
    Capability,
    ModelSpec,
    ProviderKind,
    ProviderProfile,
    ProviderRequest,
)
from resilience_kit import AiraError


def _profile(*capabilities: Capability, enabled: bool = True) -> ProviderProfile:
    return ProviderProfile(
        provider_id="provider-caps",
        display_name="Capability provider",
        kind=ProviderKind.OPENAI,
        credential_reference="env://AIRA_TEST_PROVIDER_KEY",
        models=(
            ModelSpec(
                model_id="model-caps",
                capabilities=frozenset(capabilities),
                context_window=8192,
            ),
        ),
        priority=1,
        enabled=enabled,
        configuration={"base_url": "https://provider.test/v1"},
    )


def _restarted(tmp_path, profile: ProviderProfile) -> ProviderOrchestrator:
    """Register a profile, then rebuild the orchestrator from storage as a restart does."""
    store = DesktopStore(tmp_path / "aira.sqlite3")
    ProviderOrchestrator(store).register_profile(profile)
    reopened = ProviderOrchestrator(store)
    reopened.restore_profiles()
    return reopened


def _request(*capabilities: Capability) -> ProviderRequest:
    return ProviderRequest(
        conversation_id="conversation-caps",
        prompt="Say hello",
        idempotency_key="idempotency-caps",
        required_capabilities=frozenset(capabilities),
    )


def test_declared_capabilities_survive_the_store_round_trip(tmp_path) -> None:
    orchestrator = _restarted(tmp_path, _profile(Capability.CHAT, Capability.TOOLS, Capability.VISION))

    (profile,) = orchestrator.profiles()
    (model,) = profile.models
    assert model.capabilities == frozenset({Capability.CHAT, Capability.TOOLS, Capability.VISION})


def test_a_tool_capable_model_is_offered_for_a_chat_request(tmp_path) -> None:
    orchestrator = _restarted(tmp_path, _profile(Capability.CHAT, Capability.TOOLS))

    (route,) = orchestrator.route(_request(Capability.CHAT))
    assert (route.provider_id, route.model_id) == ("provider-caps", "model-caps")


def test_a_tool_capable_model_is_offered_for_a_request_that_needs_tools(tmp_path) -> None:
    orchestrator = _restarted(tmp_path, _profile(Capability.CHAT, Capability.TOOLS))

    (route,) = orchestrator.route(_request(Capability.CHAT, Capability.TOOLS))
    assert route.model_id == "model-caps"


def test_an_undeclared_capability_is_refused_and_named(tmp_path) -> None:
    orchestrator = _restarted(tmp_path, _profile(Capability.CHAT))

    with pytest.raises(AiraError) as raised:
        orchestrator.route(_request(Capability.CHAT, Capability.VISION))
    assert "capabilities (chat, vision)" in str(raised.value)


def test_a_disabled_profile_is_not_offered(tmp_path) -> None:
    orchestrator = _restarted(tmp_path, _profile(Capability.CHAT, enabled=False))

    with pytest.raises(AiraError) as raised:
        orchestrator.route(_request(Capability.CHAT))
    assert "No provider is configured yet." in str(raised.value)


def test_no_configured_provider_says_so_instead_of_blaming_capabilities(tmp_path) -> None:
    store = DesktopStore(tmp_path / "aira.sqlite3")
    orchestrator = ProviderOrchestrator(store)

    with pytest.raises(AiraError) as raised:
        orchestrator.route(_request(Capability.CHAT))
    assert "No provider is configured yet." in str(raised.value)
    assert "capabilities" not in str(raised.value)
