"""Optional durable local background-work primitives for Aira Desktop."""

from .ipc import OwnerOnlyControlServer, WorkerIpcError, WorkerIpcPolicyError, request, socket_path
from .jobs import BackgroundJobPolicyError, ProviderJob
from .worker import BackgroundWorker, BackgroundWorkerError

__all__ = [
    "BackgroundJobPolicyError",
    "BackgroundWorker",
    "BackgroundWorkerError",
    "OwnerOnlyControlServer",
    "ProviderJob",
    "WorkerIpcError",
    "WorkerIpcPolicyError",
    "request",
    "socket_path",
]
