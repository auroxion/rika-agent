"""Durable retry coordination backed by the Aira Desktop store."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import uuid4

from desktop_store import DesktopStore
from desktop_store.models import RetryQueueRecord

from .backoff import BackoffPolicy
from .connectivity import ConnectivityState, ConnectivitySupervisor
from .errors import AiraError, ErrorCode


class RetryExecutor(Protocol):
    def __call__(self, record: RetryQueueRecord) -> "ExecutionResult | None": ...


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """A retry executor outcome; absence of an error denotes success."""

    error: AiraError | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None


@dataclass(frozen=True, slots=True)
class RetryEvent:
    operation_id: str
    state: str
    attempt_count: int
    error: AiraError | None = None
    next_attempt_at: datetime | None = None


@dataclass(slots=True)
class RetryCoordinator:
    """The only component allowed to consume durable retry records for a profile.

    The coordinator never auto-retries an operation unless its caller explicitly
    declared it safe and supplied an idempotency key.  Offline work is retained
    without a retry cap unless the caller provided an expiry timestamp.
    """

    store: DesktopStore
    connectivity: ConnectivitySupervisor
    policy: BackoffPolicy = field(default_factory=BackoffPolicy)
    worker_id: str = field(default_factory=lambda: f"retry-{uuid4().hex}")
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    random_float: Callable[[], float] | None = None
    lease_seconds: int = 60
    batch_limit: int = 10

    def __post_init__(self) -> None:
        if not self.worker_id or len(self.worker_id) > 128:
            raise ValueError("worker_id must be a normalized non-empty identifier")
        if not 1 <= self.lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 1 and 3600")
        if not 1 <= self.batch_limit <= 100:
            raise ValueError("batch_limit must be between 1 and 100")

    def enqueue(
        self,
        *,
        operation_id: str,
        operation_type: str,
        payload: Mapping[str, Any],
        idempotency_key: str,
        safe_to_retry: bool,
        expires_at: datetime | None = None,
    ) -> RetryQueueRecord:
        """Persist a retriable operation only after explicit replay safety proof."""
        if not safe_to_retry:
            raise AiraError(
                ErrorCode.POLICY_DENIED,
                "This operation cannot be automatically retried because its write outcome may be ambiguous.",
                "resilience",
                False,
                details={"operation_type": operation_type},
            )
        now = self._now()
        if expires_at is not None and expires_at <= now:
            raise AiraError(ErrorCode.VALIDATION, "Retry expiry must be in the future.", "resilience", False)
        return self.store.enqueue_retry(operation_id, operation_type, payload, idempotency_key, now, expires_at)

    def cancel(self, operation_id: str) -> RetryQueueRecord:
        """Stop queued or leased work durably; future drains cannot reclaim it."""
        return self.store.cancel_retry(operation_id)

    def drain(self, executor: RetryExecutor) -> tuple[RetryEvent, ...]:
        """Execute one due batch only when the profile is confirmed online."""
        if self.connectivity.state is not ConnectivityState.ONLINE:
            return ()
        records = self.store.claim_due_retries(
            self.worker_id,
            now=self._now(),
            lease_seconds=self.lease_seconds,
            limit=self.batch_limit,
        )
        events: list[RetryEvent] = []
        for record in records:
            try:
                outcome = executor(record) or ExecutionResult()
                if not isinstance(outcome, ExecutionResult):
                    raise TypeError("retry executor must return ExecutionResult or None")
            except AiraError as error:
                outcome = ExecutionResult(error)
            except Exception as exc:
                outcome = ExecutionResult(
                    AiraError(
                        ErrorCode.INTERNAL,
                        "Retry execution failed unexpectedly.",
                        "resilience",
                        False,
                        details={"exception": str(exc)},
                    )
                )
            events.append(self._finish(record, outcome))
        return tuple(events)

    def _finish(self, record: RetryQueueRecord, outcome: ExecutionResult) -> RetryEvent:
        if outcome.succeeded:
            completed = self.store.finish_claimed_retry(record.operation_id, self.worker_id, state="succeeded")
            return RetryEvent(completed.operation_id, completed.state, completed.attempt_count)
        error = outcome.error
        assert error is not None
        if error.code is ErrorCode.CANCELLED:
            cancelled = self.store.finish_claimed_retry(record.operation_id, self.worker_id, state="cancelled")
            return RetryEvent(cancelled.operation_id, cancelled.state, cancelled.attempt_count, error)
        if not error.retryable:
            failed = self.store.finish_claimed_retry(record.operation_id, self.worker_id, state="failed")
            return RetryEvent(failed.operation_id, failed.state, failed.attempt_count, error)
        delay = self._delay_for(record.attempt_count, error)
        next_attempt_at = self._now() + timedelta(seconds=delay)
        if record.expires_at is not None and next_attempt_at >= record.expires_at:
            expired = self.store.finish_claimed_retry(record.operation_id, self.worker_id, state="expired")
            return RetryEvent(expired.operation_id, expired.state, expired.attempt_count, error)
        pending = self.store.finish_claimed_retry(
            record.operation_id,
            self.worker_id,
            state="pending",
            next_attempt_at=next_attempt_at,
        )
        return RetryEvent(pending.operation_id, pending.state, pending.attempt_count, error, pending.next_attempt_at)

    def _delay_for(self, attempt_count: int, error: AiraError) -> float:
        if error.code is ErrorCode.RATE_LIMITED:
            return self.policy.delay_for_rate_limit(
                attempt_count,
                retry_after=float(error.retry_after_seconds) if error.retry_after_seconds is not None else None,
                random_float=self.random_float,
            )
        return self.policy.delay_for(attempt_count, random_float=self.random_float)

    def _now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return now.astimezone(UTC)
