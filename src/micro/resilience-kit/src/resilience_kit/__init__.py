"""Aira Desktop resilience contracts: typed errors, connectivity, and durable retries."""

from .backoff import BackoffPolicy, RetryAfterParseError, parse_retry_after
from .connectivity import ConnectivityState, ConnectivitySupervisor, LinuxNetlinkHintMonitor
from .coordinator import ExecutionResult, RetryCoordinator, RetryEvent
from .errors import AiraError, ErrorCode, classify_http_error, redact

__all__ = [
    "AiraError",
    "BackoffPolicy",
    "ConnectivityState",
    "ConnectivitySupervisor",
    "ErrorCode",
    "ExecutionResult",
    "LinuxNetlinkHintMonitor",
    "RetryAfterParseError",
    "RetryCoordinator",
    "RetryEvent",
    "classify_http_error",
    "parse_retry_after",
    "redact",
]
