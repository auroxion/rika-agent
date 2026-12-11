"""Capability-aware provider routing with confirmed-limit-only failover."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from desktop_store import DesktopStore, DesktopStoreError
from desktop_store.models import ProviderProfileRecord
from resilience_kit import AiraError, ErrorCode

from .models import (
    Capability,
    HealthState,
    ModelSpec,
    ProviderActivity,
    ProviderChunk,
    ProviderHealth,
    ProviderKind,
    ProviderModelRemoval,
    ProviderProfile,
    ProviderRequest,
    ProviderRoute,
    ProviderUsage,
    UsageCertainty,
)
from .protocols import ProviderClient


ActivitySink = Callable[[ProviderActivity], None]
_MAX_COMPLETED_STREAMS = 128
_DUPLICATE_STREAM_WAIT_SECONDS = 60.0


class ProviderOrchestrator:
    """Owns profile routing, usage certainty, and safe pre-stream failover.

    A fallback is considered only if a provider reports confirmed quota
    exhaustion before any response content is yielded.  A generic 429 or an
    estimate never triggers switching, and a pinned route never switches.
    Retry scheduling belongs exclusively to ``resilience-kit``.
    """

    def __init__(self, store: DesktopStore, activity_sink: ActivitySink | None = None) -> None:
        self._store = store
        self._activity_sink = activity_sink
        self._profiles: dict[str, ProviderProfile] = {}
        self._clients: dict[str, ProviderClient] = {}
        self._health: dict[str, ProviderHealth] = {}
        self._completed_streams: OrderedDict[str, tuple[ProviderChunk, ...]] = OrderedDict()
        self._inflight_streams: dict[str, threading.Event] = {}
        self._lock = threading.RLock()

    def register_profile(self, profile: ProviderProfile) -> ProviderProfile:
        """Persist and make a credential-reference-only profile available."""
        configuration = {
            "kind": profile.kind.value,
            "models": [
                {
                    "model_id": model.model_id,
                    "capabilities": sorted(capability.value for capability in model.capabilities),
                    "context_window": model.context_window,
                }
                for model in profile.models
            ],
            "priority": profile.priority,
            "enabled": profile.enabled,
            "configuration": dict(profile.configuration),
        }
        self._store.upsert_provider_profile(
            profile.provider_id,
            profile.display_name,
            profile.credential_reference,
            configuration,
        )
        with self._lock:
            self._profiles[profile.provider_id] = profile
            self._health.setdefault(
                profile.provider_id,
                ProviderHealth(profile.provider_id, HealthState.UNKNOWN, self._now()),
            )
        return profile

    def remove_provider(self, provider_id: str) -> None:
        """Remove one provider profile and its in-memory route state, never its keyring secret."""
        profile = self._profile(provider_id)
        if not self._store.delete_provider_profile(profile.provider_id):
            raise AiraError(ErrorCode.VALIDATION, "The selected provider is no longer configured.", "provider", False)
        with self._lock:
            self._profiles.pop(profile.provider_id, None)
            self._clients.pop(profile.provider_id, None)
            self._health.pop(profile.provider_id, None)

    def remove_model_or_provider(self, provider_id: str, model_id: str) -> ProviderModelRemoval:
        """Remove one model, deleting the profile only when that model is its final route.

        The operation reads and mutates the durable provider state as one backend-owned
        decision.  It deliberately never resolves or removes the external keyring entry.
        """
        profile = self._profile(provider_id)
        models = tuple(model for model in profile.models if model.model_id != model_id)
        if len(models) == len(profile.models):
            raise AiraError(ErrorCode.VALIDATION, "The selected model is not configured for this provider.", "provider", False)
        if not models:
            self.remove_provider(profile.provider_id)
            return ProviderModelRemoval(profile.provider_id, model_id, True, None)
        remaining = self.register_profile(
            ProviderProfile(
                provider_id=profile.provider_id,
                display_name=profile.display_name,
                kind=profile.kind,
                credential_reference=profile.credential_reference,
                models=models,
                priority=profile.priority,
                enabled=profile.enabled,
                configuration=profile.configuration,
            )
        )
        return ProviderModelRemoval(profile.provider_id, model_id, False, remaining)

    def remove_model(self, provider_id: str, model_id: str) -> ProviderProfile:
        """Compatibility removal that protects callers expecting a retained profile."""
        profile = self._profile(provider_id)
        if profile.model(model_id) is None:
            raise AiraError(ErrorCode.VALIDATION, "The selected model is not configured for this provider.", "provider", False)
        if len(profile.models) == 1:
            raise AiraError(ErrorCode.VALIDATION, "A provider must keep at least one configured model.", "provider", False)
        result = self.remove_model_or_provider(provider_id, model_id)
        if result.profile is None:
            raise RuntimeError("provider model removal unexpectedly omitted a remaining profile")
        return result.profile

    def move_model(self, provider_id: str, model_id: str, direction: int) -> ProviderProfile:
        """Move one configured model by one accessible step in durable routing order."""
        if direction not in {-1, 1}:
            raise AiraError(ErrorCode.VALIDATION, "Model movement must be one position at a time.", "provider", False)
        profile = self._profile(provider_id)
        index = next((position for position, model in enumerate(profile.models) if model.model_id == model_id), None)
        if index is None:
            raise AiraError(ErrorCode.VALIDATION, "The selected model is not configured for this provider.", "provider", False)
        destination = index + direction
        if destination < 0 or destination >= len(profile.models):
            raise AiraError(ErrorCode.VALIDATION, "The selected model cannot move further in that direction.", "provider", False)
        models = list(profile.models)
        models[index], models[destination] = models[destination], models[index]
        return self.register_profile(
            ProviderProfile(
                provider_id=profile.provider_id,
                display_name=profile.display_name,
                kind=profile.kind,
                credential_reference=profile.credential_reference,
                models=tuple(models),
                priority=profile.priority,
                enabled=profile.enabled,
                configuration=profile.configuration,
            )
        )

    def restore_profiles(self) -> tuple[ProviderProfile, ...]:
        """Restore persisted non-secret profile metadata after an app restart."""
        restored = tuple(self._deserialize_profile(record) for record in self._store.list_provider_profiles())
        with self._lock:
            for profile in restored:
                self._profiles[profile.provider_id] = profile
                self._health.setdefault(
                    profile.provider_id,
                    ProviderHealth(profile.provider_id, HealthState.UNKNOWN, self._now()),
                )
        return restored

    def register_client(self, provider_id: str, client: ProviderClient) -> None:
        with self._lock:
            if provider_id not in self._profiles:
                raise AiraError(ErrorCode.VALIDATION, "Register the provider profile before its client.", "provider", False)
            self._clients[provider_id] = client

    def profiles(self) -> tuple[ProviderProfile, ...]:
        """Return durable profile metadata without resolving any credentials."""
        with self._lock:
            return tuple(self._profiles[key] for key in sorted(self._profiles))

    def check_health(self, provider_id: str) -> ProviderHealth:
        profile = self._profile(provider_id)
        with self._lock:
            client = self._clients.get(provider_id)
        if client is None:
            return self._set_health(provider_id, HealthState.UNAVAILABLE, "No provider client is registered.")
        try:
            healthy = bool(client.health_check(profile))
        except Exception:
            return self._set_health(provider_id, HealthState.UNAVAILABLE, "Health check failed.")
        return self._set_health(provider_id, HealthState.HEALTHY if healthy else HealthState.DEGRADED)

    def health(self, provider_id: str) -> ProviderHealth:
        with self._lock:
            known = self._health.get(provider_id)
        if known is None:
            raise AiraError(ErrorCode.VALIDATION, "Unknown provider profile.", "provider", False)
        return known

    def route(self, request: ProviderRequest) -> tuple[ProviderRoute, ...]:
        """Return compatible candidates in deterministic preference order."""
        with self._lock:
            profiles = tuple(self._profiles.values())
            health = dict(self._health)
        if request.pinned_provider_id is not None:
            profile = next((item for item in profiles if item.provider_id == request.pinned_provider_id), None)
            if profile is None or not profile.enabled:
                raise AiraError(ErrorCode.VALIDATION, "The pinned provider is unavailable.", "provider", False)
            if request.pinned_model_id is None:
                raise AiraError(ErrorCode.VALIDATION, "The pinned route is missing its model.", "provider", False)
            model = profile.model(request.pinned_model_id)
            if model is None or not request.required_capabilities.issubset(model.capabilities):
                raise AiraError(ErrorCode.VALIDATION, "The pinned model does not meet this request's capabilities.", "provider", False)
            return (ProviderRoute(profile.provider_id, model.model_id, "chat_pinned"),)
        if not any(profile.enabled for profile in profiles):
            # Nothing is configured at all, which is a different problem from a
            # configured model that lacks a capability. Saying "no model supports
            # the requested capabilities" here sends whoever reads it looking for
            # a capability bug in a profile that does not exist.
            raise AiraError(ErrorCode.VALIDATION, "No provider is configured yet.", "provider", False)
        candidates: list[tuple[int, str, str, ProviderRoute]] = []
        for profile in profiles:
            if not profile.enabled:
                continue
            if health.get(profile.provider_id, ProviderHealth(profile.provider_id, HealthState.UNKNOWN, self._now())).state is HealthState.UNAVAILABLE:
                continue
            for model in profile.models:
                if request.required_capabilities.issubset(model.capabilities):
                    candidates.append((profile.priority, profile.provider_id, model.model_id, ProviderRoute(profile.provider_id, model.model_id, "capability_match")))
        candidates.sort(key=lambda item: item[:3])
        if not candidates:
            requested = ", ".join(sorted(capability.value for capability in request.required_capabilities))
            raise AiraError(
                ErrorCode.VALIDATION,
                f"No enabled provider model supports the requested capabilities ({requested}).",
                "provider",
                False,
            )
        return tuple(candidate[-1] for candidate in candidates)

    def stream(self, request: ProviderRequest) -> Iterator[ProviderChunk]:
        """Stream a real adapter response with quota-confirmed safe failover.

        Failover cannot happen after content has been exposed: resubmitting then
        might duplicate a tool call or alter an already-visible response. A
        duplicate idempotency key replays only a completed local stream and
        never invokes an adapter a second time in this process.
        """
        with self._lock:
            completed = self._completed_streams.get(request.idempotency_key)
            owner_event = self._inflight_streams.get(request.idempotency_key)
            if completed is None and owner_event is None:
                owner_event = threading.Event()
                self._inflight_streams[request.idempotency_key] = owner_event
                owns_invocation = True
            else:
                owns_invocation = False
        if completed is not None:
            yield from completed
            return
        assert owner_event is not None
        if not owns_invocation:
            if not owner_event.wait(_DUPLICATE_STREAM_WAIT_SECONDS):
                raise AiraError(ErrorCode.NETWORK_UNAVAILABLE, "The original provider invocation did not complete in time.", "provider", True)
            with self._lock:
                completed = self._completed_streams.get(request.idempotency_key)
            if completed is None:
                raise AiraError(ErrorCode.INTERNAL, "The original provider invocation did not complete.", "provider", False)
            yield from completed
            return

        emitted: list[ProviderChunk] = []
        succeeded = False
        try:
            candidates = self.route(request)
            last_error: AiraError | None = None
            for index, route in enumerate(candidates):
                profile = self._profile(route.provider_id)
                with self._lock:
                    client = self._clients.get(route.provider_id)
                if client is None:
                    last_error = AiraError(ErrorCode.INTERNAL, "No provider client is registered for the selected route.", "provider", False)
                    continue
                self._record_route(request, route)
                yielded_content = False
                saw_reported_usage = False
                output_text = ""
                try:
                    for chunk in client.stream(profile, route.model_id, request):
                        if not isinstance(chunk, ProviderChunk):
                            raise AiraError(ErrorCode.INTERNAL, "Provider adapter emitted an invalid stream frame.", "provider", False)
                        if chunk.content:
                            yielded_content = True
                            output_text += chunk.content
                        if chunk.usage is not None:
                            saw_reported_usage = True
                            self._record_usage(
                                request.conversation_id,
                                route,
                                chunk.usage.get("input_tokens"),
                                chunk.usage.get("output_tokens"),
                                UsageCertainty.REPORTED,
                            )
                        emitted.append(chunk)
                        yield chunk
                    if not saw_reported_usage:
                        self._record_usage(
                            request.conversation_id,
                            route,
                            max(1, len(request.prompt) // 4),
                            max(0, len(output_text) // 4),
                            UsageCertainty.ESTIMATED,
                        )
                    self._set_health(route.provider_id, HealthState.HEALTHY)
                    succeeded = True
                    return
                except AiraError as error:
                    last_error = error
                    if error.code is ErrorCode.RATE_LIMITED:
                        self._record_usage(request.conversation_id, route, None, None, UsageCertainty.ERROR_CONFIRMED, error.public_payload())
                        self._emit("provider_limit", route.provider_id, route.model_id, error.public_payload())
                    quota_confirmed = bool(error.details.get("quota_exhausted_confirmed"))
                    can_failover = (
                        error.code is ErrorCode.RATE_LIMITED
                        and quota_confirmed
                        and request.pinned_provider_id is None
                        and not yielded_content
                        and index + 1 < len(candidates)
                    )
                    if can_failover:
                        next_route = candidates[index + 1]
                        self._emit(
                            "provider_failover",
                            next_route.provider_id,
                            next_route.model_id,
                            {"from_provider_id": route.provider_id, "reason": "confirmed_quota_exhaustion"},
                        )
                        continue
                    raise
                except Exception as exc:
                    last_error = AiraError(
                        ErrorCode.INTERNAL,
                        "Provider adapter failed unexpectedly.",
                        "provider",
                        False,
                        details={"exception": str(exc), "provider_id": route.provider_id},
                    )
                    raise last_error from exc
            raise last_error or AiraError(ErrorCode.INTERNAL, "No provider route could be started.", "provider", False)
        finally:
            with self._lock:
                if succeeded:
                    self._completed_streams[request.idempotency_key] = tuple(emitted)
                    self._completed_streams.move_to_end(request.idempotency_key)
                    while len(self._completed_streams) > _MAX_COMPLETED_STREAMS:
                        self._completed_streams.popitem(last=False)
                event = self._inflight_streams.pop(request.idempotency_key, None)
            if event is not None:
                event.set()

    def usage_ledger(
        self,
        provider_id: str | None = None,
        conversation_id: str | None = None,
    ) -> tuple[ProviderUsage, ...]:
        """Return durable adapter-derived usage records, optionally scoped to one chat."""
        try:
            records = self._store.list_provider_usage(provider_id=provider_id, conversation_id=conversation_id)
            return tuple(
                ProviderUsage(
                    record.conversation_id,
                    record.provider_id,
                    record.model_id,
                    record.input_tokens,
                    record.output_tokens,
                    UsageCertainty(record.certainty),
                    record.recorded_at,
                    dict(record.details),
                )
                for record in records
            )
        except (DesktopStoreError, ValueError) as exc:
            raise AiraError(ErrorCode.STORAGE, "Provider usage records could not be read.", "provider", False) from exc

    def _record_route(self, request: ProviderRequest, route: ProviderRoute) -> None:
        self._store.record_provider_route(
            f"route-{uuid4().hex}",
            request.conversation_id,
            route.provider_id,
            route.model_id,
            route.reason,
        )
        self._emit("provider_route", route.provider_id, route.model_id, {"reason": route.reason, "conversation_id": request.conversation_id})

    def _record_usage(
        self,
        conversation_id: str,
        route: ProviderRoute,
        input_tokens: int | None,
        output_tokens: int | None,
        certainty: UsageCertainty,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        usage = ProviderUsage(conversation_id, route.provider_id, route.model_id, input_tokens, output_tokens, certainty, self._now(), dict(details or {}))
        try:
            self._store.record_provider_usage(
                f"usage-{uuid4().hex}",
                usage.conversation_id,
                usage.provider_id,
                usage.model_id,
                usage.input_tokens,
                usage.output_tokens,
                usage.certainty.value,
                usage.details,
                usage.recorded_at,
            )
        except DesktopStoreError as exc:
            raise AiraError(ErrorCode.STORAGE, "Provider usage could not be recorded.", "provider", False) from exc

    def _emit(self, event_type: str, provider_id: str, model_id: str | None, payload: Mapping[str, Any]) -> None:
        if self._activity_sink is not None:
            self._activity_sink(ProviderActivity(event_type, provider_id, model_id, dict(payload)))

    def _set_health(self, provider_id: str, state: HealthState, detail: str | None = None) -> ProviderHealth:
        health = ProviderHealth(provider_id, state, self._now(), detail)
        with self._lock:
            self._health[provider_id] = health
        return health

    def _profile(self, provider_id: str) -> ProviderProfile:
        with self._lock:
            profile = self._profiles.get(provider_id)
        if profile is None:
            raise AiraError(ErrorCode.VALIDATION, "Unknown provider profile.", "provider", False)
        return profile

    @staticmethod
    def _deserialize_profile(record: ProviderProfileRecord) -> ProviderProfile:
        configuration = record.configuration
        try:
            models = tuple(
                ModelSpec(
                    model_id=str(item["model_id"]),
                    capabilities=frozenset(Capability(str(capability)) for capability in item["capabilities"]),
                    context_window=int(item["context_window"]),
                )
                for item in configuration["models"]
            )
            return ProviderProfile(
                provider_id=record.provider_id,
                display_name=record.display_name,
                kind=ProviderKind(str(configuration["kind"])),
                credential_reference=record.credential_reference,
                models=models,
                priority=int(configuration.get("priority", 100)),
                enabled=bool(configuration.get("enabled", True)),
                configuration=dict(configuration.get("configuration", {})),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise AiraError(ErrorCode.STORAGE, "Stored provider profile configuration is invalid.", "provider", False) from exc

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)
