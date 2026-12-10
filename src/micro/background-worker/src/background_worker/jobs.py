"""Strict durable job payload contracts for Aira's detached local worker."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from desktop_store.models import RetryQueueRecord


class BackgroundJobPolicyError(ValueError):
    """Raised when a durable background job would expand the approved capability set."""


@dataclass(frozen=True, slots=True)
class ProviderJob:
    """A replay-safe, chat-only provider job with no credential material."""

    conversation_id: str
    run_id: str
    user_message_id: str
    assistant_message_id: str
    prompt: str
    provider_context: str
    pinned_provider_id: str | None
    pinned_model_id: str | None

    OPERATION_TYPE = "provider.chat.v1"

    def payload(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "run_id": self.run_id,
            "user_message_id": self.user_message_id,
            "assistant_message_id": self.assistant_message_id,
            "prompt": self.prompt,
            "provider_context": self.provider_context,
            "pinned_provider_id": self.pinned_provider_id,
            "pinned_model_id": self.pinned_model_id,
            "capabilities": ["chat"],
        }

    @classmethod
    def from_retry(cls, record: RetryQueueRecord) -> "ProviderJob":
        if record.operation_type != cls.OPERATION_TYPE:
            raise BackgroundJobPolicyError("background worker operation is not a released provider chat job")
        payload: Mapping[str, Any] = record.payload
        capabilities = payload.get("capabilities")
        if capabilities != ["chat"]:
            raise BackgroundJobPolicyError("background provider work may only use the chat capability")
        required = ("conversation_id", "run_id", "user_message_id", "assistant_message_id", "prompt", "provider_context")
        values: dict[str, str] = {}
        for key in required:
            value = payload.get(key)
            if not isinstance(value, str) or not value or len(value) > 250_000:
                raise BackgroundJobPolicyError("background provider job is invalid")
            values[key] = value
        provider_id = payload.get("pinned_provider_id")
        model_id = payload.get("pinned_model_id")
        if provider_id is not None and (not isinstance(provider_id, str) or not provider_id):
            raise BackgroundJobPolicyError("background provider selection is invalid")
        if model_id is not None and (not isinstance(model_id, str) or not model_id):
            raise BackgroundJobPolicyError("background model selection is invalid")
        return cls(
            conversation_id=values["conversation_id"],
            run_id=values["run_id"],
            user_message_id=values["user_message_id"],
            assistant_message_id=values["assistant_message_id"],
            prompt=values["prompt"],
            provider_context=values["provider_context"],
            pinned_provider_id=provider_id,
            pinned_model_id=model_id,
        )
