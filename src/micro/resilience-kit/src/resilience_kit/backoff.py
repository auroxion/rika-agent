"""Deterministic full-jitter retry timing and HTTP Retry-After support."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Callable


class RetryAfterParseError(ValueError):
    """Raised when a Retry-After header cannot be interpreted safely."""


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Return a non-negative delay from RFC 9110 delta-seconds or an HTTP date.

    Invalid values are intentionally ignored rather than guessed.  Callers fall
    back to the ordinary bounded backoff policy.
    """
    if value is None or not value.strip():
        return None
    stripped = value.strip()
    if stripped.isdigit():
        return float(int(stripped))
    try:
        retry_at = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, IndexError) as exc:
        raise RetryAfterParseError("Retry-After must be delta-seconds or an HTTP date") from exc
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return max(0.0, (retry_at.astimezone(UTC) - current.astimezone(UTC)).total_seconds())


@dataclass(frozen=True, slots=True)
class BackoffPolicy:
    """Full-jitter exponential retry policy.

    `attempt` is one-based: attempt one samples in `[0, base_delay]`, attempt
    two in `[0, base_delay * multiplier]`, and all later attempts are bounded
    by `max_delay`.  The random source is injected for reproducible tests.
    """

    base_delay: float = 1.0
    max_delay: float = 60.0
    multiplier: float = 2.0
    max_rate_limit_delay: float = 15 * 60.0

    def __post_init__(self) -> None:
        if self.base_delay <= 0:
            raise ValueError("base_delay must be positive")
        if self.max_delay < self.base_delay:
            raise ValueError("max_delay must be at least base_delay")
        if self.multiplier < 1:
            raise ValueError("multiplier must be at least one")
        if self.max_rate_limit_delay <= 0:
            raise ValueError("max_rate_limit_delay must be positive")

    def ceiling_for(self, attempt: int) -> float:
        if attempt < 1:
            raise ValueError("attempt must be one-based and positive")
        return min(self.max_delay, self.base_delay * (self.multiplier ** (attempt - 1)))

    def delay_for(self, attempt: int, *, random_float: Callable[[], float] | None = None) -> float:
        source = random_float or random.random
        sample = source()
        if not 0.0 <= sample <= 1.0:
            raise ValueError("random_float must return a value in [0, 1]")
        return self.ceiling_for(attempt) * sample

    def delay_for_rate_limit(
        self,
        attempt: int,
        *,
        retry_after: float | None,
        random_float: Callable[[], float] | None = None,
    ) -> float:
        if retry_after is not None:
            return min(max(0.0, retry_after), self.max_rate_limit_delay)
        return min(self.delay_for(attempt, random_float=random_float), self.max_rate_limit_delay)
