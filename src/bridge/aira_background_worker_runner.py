"""Detached local provider-job runner for Aira Desktop.

This process deliberately accepts no provider credential argument.  It reconstructs
profiles through the bridge runtime, which resolves approved environment/keyring
references, and drains only `ProviderJob` records from the owner-only worker queue.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from background_worker import BackgroundJobPolicyError, BackgroundWorker, ProviderJob

_LOG = logging.getLogger("aira.background-worker")
from resilience_kit import AiraError, ConnectivityState, ConnectivitySupervisor, ErrorCode, ExecutionResult

from aira_backend import runtime


def _execute_provider_job(record: Any) -> ExecutionResult:
    try:
        job = ProviderJob.from_retry(record)
        terminal_event = None
        for event in runtime.conversations.stream(
            conversation_id=job.conversation_id,
            run_id=job.run_id,
            user_message_id=job.user_message_id,
            assistant_message_id=job.assistant_message_id,
            prompt=job.prompt,
            idempotency_key=record.idempotency_key,
            user_content=job.prompt,
            provider_context=job.provider_context,
            pinned_provider_id=job.pinned_provider_id,
            pinned_model_id=job.pinned_model_id,
        ):
            terminal_event = event
        if terminal_event is not None and terminal_event.event_type.value in {"run_failed", "run_cancelled"}:
            payload = terminal_event.payload if isinstance(terminal_event.payload, dict) else {}
            raw_error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            code_text = raw_error.get("code") if isinstance(raw_error.get("code"), str) else ErrorCode.INTERNAL.value
            try:
                code = ErrorCode(code_text)
            except ValueError:
                code = ErrorCode.INTERNAL
            return ExecutionResult(AiraError(code, "Background provider work did not complete.", "background-worker", bool(raw_error.get("retryable"))))
        return ExecutionResult()
    except BackgroundJobPolicyError as error:
        _LOG.warning("background_provider_job_rejected category=policy")
        return ExecutionResult(AiraError(ErrorCode.POLICY_DENIED, "The queued background request is not permitted.", "background-worker", False, details={"reason": str(error)}))
    except AiraError as error:
        _LOG.warning("background_provider_job_failed category=aira_error code=%s", error.code.value)
        return ExecutionResult(error)
    except Exception as error:
        _LOG.warning(
            "background_provider_job_failed category=%s sqlite_error=%s",
            type(error).__name__,
            getattr(error, "sqlite_errorname", "none"),
        )
        return ExecutionResult(AiraError(ErrorCode.INTERNAL, "Background provider work failed unexpectedly.", "background-worker", False, details={"exception": str(error)}))


def main() -> None:
    debug = os.environ.get("AIRA_DEBUG", "").strip().casefold() in {"1", "true", "yes"}
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO)
    data_dir = str(runtime.data_dir)
    # Provider adapters deliver retryable transport errors; probing inside this process
    # would duplicate provider traffic and can leak network topology, so every drain is
    # attempted and durable retry policy decides the next eligible attempt.
    connectivity = ConnectivitySupervisor(lambda: True, initial_state=ConnectivityState.ONLINE)
    worker = BackgroundWorker(data_dir, runtime.store, _execute_provider_job, connectivity, f"background-{os.getpid()}")
    worker.run()


if __name__ == "__main__":
    main()
