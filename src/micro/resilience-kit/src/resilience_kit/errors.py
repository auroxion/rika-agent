"""Typed, redacted error contracts for Aira Desktop resilience paths."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping
from uuid import uuid4


class ErrorCode(StrEnum):
    NETWORK_UNAVAILABLE = "network_unavailable"
    RATE_LIMITED = "rate_limited"
    AUTHENTICATION = "authentication"
    POLICY_DENIED = "policy_denied"
    VALIDATION = "validation"
    NOT_FOUND = "not_found"
    STORAGE = "storage"
    CANCELLED = "cancelled"
    INTERNAL = "internal"


_SECRET_PATTERN = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|bearer\s+[A-Za-z0-9._-]{8,}|(?:api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+)"
)


def redact(value: Any) -> Any:
    """Return a recursively redacted value safe for events, diagnostics, and UI."""
    if isinstance(value, str):
        return _SECRET_PATTERN.sub("[REDACTED]", value)
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, child in value.items():
            if re.search(r"(?i)(?:api[_-]?key|token|secret|password|credential)", str(key)):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = redact(child)
        return result
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class AiraError(Exception):
    """A stable user-safe error with redacted diagnostic context."""

    code: ErrorCode
    message: str
    subsystem: str
    retryable: bool = False
    correlation_id: str = field(default_factory=lambda: f"err-{uuid4().hex}")
    provider_id: str | None = None
    model_id: str | None = None
    http_status: int | None = None
    retry_after_seconds: int | None = None
    occurred_at: datetime | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "message", str(redact(self.message)))
        object.__setattr__(self, "details", redact(dict(self.details)))
        if self.retry_after_seconds is not None and self.retry_after_seconds < 0:
            raise ValueError("retry_after_seconds cannot be negative")

    def public_payload(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "message": self.message,
            "subsystem": self.subsystem,
            "retryable": self.retryable,
            "correlation_id": self.correlation_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "http_status": self.http_status,
            "retry_after_seconds": self.retry_after_seconds,
            "details": dict(self.details),
        }


def classify_http_error(
    status: int,
    *,
    subsystem: str,
    provider_id: str | None = None,
    model_id: str | None = None,
    retry_after_seconds: int | None = None,
    message: str = "Provider request failed",
    details: Mapping[str, Any] | None = None,
) -> AiraError:
    """Map an HTTP result into Aira's retry-safe typed error vocabulary."""
    if status == 429:
        return AiraError(ErrorCode.RATE_LIMITED, message, subsystem, True, provider_id=provider_id, model_id=model_id, http_status=status, retry_after_seconds=retry_after_seconds, details=details or {})
    if status in {401, 403}:
        return AiraError(ErrorCode.AUTHENTICATION, message, subsystem, False, provider_id=provider_id, model_id=model_id, http_status=status, details=details or {})
    if status in {408, 425, 500, 502, 503, 504}:
        return AiraError(ErrorCode.NETWORK_UNAVAILABLE, message, subsystem, True, provider_id=provider_id, model_id=model_id, http_status=status, details=details or {})
    return AiraError(ErrorCode.INTERNAL, message, subsystem, False, provider_id=provider_id, model_id=model_id, http_status=status, details=details or {})
