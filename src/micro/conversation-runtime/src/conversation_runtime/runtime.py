"""Durable conversation streaming and bounded task coordination."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import asdict
from typing import Any
from uuid import uuid4

from desktop_store import DesktopStore
from provider_orchestrator import Capability, GenerationSettings, ProviderOrchestrator, ProviderRequest
from resilience_kit import AiraError, BackoffPolicy, ErrorCode

from .models import AgentTask, ConversationEvent, ConversationEventType, TaskBudget, TaskState


_STREAM_CHECKPOINT_CHARS = 1_024
_STREAM_CHECKPOINT_SECONDS = 0.75


class ConversationRuntime:
    """Streams one persistent provider run and manages bounded task state.

    Each stream mutation is reflected in a local assistant message and ordered
    activity event.  Cancellation is durable: a resumed or active producer
    observes the run status before accepting the next frame.
    """

    def __init__(self, store: DesktopStore, providers: ProviderOrchestrator) -> None:
        self._store = store
        self._providers = providers
        self._lock = threading.RLock()
        self._tasks: dict[str, AgentTask] = {}
        self._restore_recoverable_tasks()

    def stream(
        self,
        *,
        conversation_id: str,
        run_id: str,
        user_message_id: str,
        assistant_message_id: str,
        prompt: str,
        idempotency_key: str,
        user_content: str | None = None,
        provider_context: str | None = None,
        max_preoutput_retries: int | None = 0,
        retry_policy: BackoffPolicy | None = None,
        required_capabilities: frozenset[Capability] = frozenset({Capability.CHAT}),
        pinned_provider_id: str | None = None,
        pinned_model_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        history: tuple[Mapping[str, Any], ...] | None = None,
        system: str | None = None,
        generation: GenerationSettings | None = None,
    ) -> Iterator[ConversationEvent]:
        """Persist and stream a single assistant response through the router."""
        run = self._store.create_or_get_run(run_id, conversation_id, idempotency_key, status="queued")
        if run.run_id != run_id:
            yield from self._replay_completed_run(run.run_id, conversation_id)
            return
        existing = self._store.get_run(run_id)
        assert existing is not None
        if existing.status in {"completed", "failed", "cancelled"}:
            yield from self._replay_completed_run(run_id, conversation_id)
            return
        user_message = self._store.get_message(user_message_id)
        if user_message is None:
            self._store.append_message(user_message_id, conversation_id, "user", user_content if user_content is not None else prompt, status="complete")
        elif user_message.failure_code is not None or user_message.status != "complete":
            self._store.update_message(user_message_id, user_message.content, "complete")
        if self._store.get_message(assistant_message_id) is None:
            self._store.append_message(assistant_message_id, conversation_id, "assistant", "", status="streaming")
        self._store.update_run_status(run_id, "running")
        self._append_activity(
            run_id,
            conversation_id,
            "run_started",
            "running",
            "Assistant run started",
            {"assistant_message_id": assistant_message_id, "user_message_id": user_message_id},
        )
        yield ConversationEvent(ConversationEventType.RUN_STARTED, run_id, conversation_id, assistant_message_id)
        content = ""
        pending_delta = ""
        last_checkpoint = time.monotonic()

        def flush_delta_checkpoint() -> ConversationEvent | None:
            """Durably flush one bounded assistant delta while retaining exact replay text."""
            nonlocal pending_delta, last_checkpoint
            if not pending_delta:
                return None
            delta = pending_delta
            self._store.update_message(assistant_message_id, content, "streaming")
            self._append_activity(
                run_id,
                conversation_id,
                "assistant_delta",
                "streaming",
                "Assistant response streamed",
                {
                    "assistant_message_id": assistant_message_id,
                    "character_count": len(content),
                    "delta": delta,
                },
            )
            pending_delta = ""
            last_checkpoint = time.monotonic()
            return ConversationEvent(ConversationEventType.ASSISTANT_DELTA, run_id, conversation_id, assistant_message_id, delta)

        request = ProviderRequest(
            conversation_id,
            provider_context if provider_context is not None else prompt,
            idempotency_key,
            required_capabilities,
            pinned_provider_id,
            pinned_model_id,
            dict(metadata or {}),
            history=tuple(dict(message) for message in (history or ())),
            system=system,
            generation=generation,
        )
        try:
            if max_preoutput_retries is not None and (isinstance(max_preoutput_retries, bool) or not isinstance(max_preoutput_retries, int) or not 0 <= max_preoutput_retries <= 100_000):
                raise AiraError(ErrorCode.VALIDATION, "Automatic retry count must be a non-negative whole number or unlimited.", "resilience", False)
            policy = retry_policy or BackoffPolicy()
            attempt = 0
            while True:
                try:
                    for chunk in self._providers.stream(request):
                        if self._is_cancelled(run_id):
                            raise AiraError(ErrorCode.CANCELLED, "The run was cancelled.", "conversation", False)
                        if chunk.content:
                            content += chunk.content
                            pending_delta += chunk.content
                            if (
                                len(pending_delta) >= _STREAM_CHECKPOINT_CHARS
                                or time.monotonic() - last_checkpoint >= _STREAM_CHECKPOINT_SECONDS
                            ):
                                checkpoint = flush_delta_checkpoint()
                                if checkpoint is not None:
                                    yield checkpoint
                    checkpoint = flush_delta_checkpoint()
                    if checkpoint is not None:
                        yield checkpoint
                    break
                except AiraError as error:
                    # Once visible content exists, retrying could duplicate or corrupt the
                    # answer. The desktop shows an explicit manual retry for that case.
                    if content or not error.retryable or (max_preoutput_retries is not None and attempt >= max_preoutput_retries):
                        raise
                    attempt += 1
                    delay = (
                        policy.delay_for_rate_limit(attempt, retry_after=float(error.retry_after_seconds) if error.retry_after_seconds is not None else None)
                        if error.code is ErrorCode.RATE_LIMITED
                        else policy.delay_for(attempt)
                    )
                    retry_payload = {"attempt": attempt, "delay_seconds": delay, "error": error.public_payload()}
                    self._append_activity(run_id, conversation_id, "run_retry_scheduled", "pending", "Assistant request will retry", retry_payload)
                    yield ConversationEvent(ConversationEventType.RETRY_SCHEDULED, run_id, conversation_id, assistant_message_id, payload=retry_payload)
                    time.sleep(delay)
            if self._is_cancelled(run_id):
                raise AiraError(ErrorCode.CANCELLED, "The run was cancelled.", "conversation", False)
            self._store.update_message(assistant_message_id, content, "complete")
            self._store.update_run_status(run_id, "completed")
            self._append_activity(run_id, conversation_id, "run_completed", "completed", "Assistant run completed", {"assistant_message_id": assistant_message_id})
            yield ConversationEvent(ConversationEventType.RUN_COMPLETED, run_id, conversation_id, assistant_message_id, content)
        except AiraError as error:
            checkpoint = flush_delta_checkpoint()
            if checkpoint is not None:
                yield checkpoint
            state = "cancelled" if error.code is ErrorCode.CANCELLED else "failed"
            self._store.update_message(assistant_message_id, content, state)
            self._store.update_run_status(run_id, state)
            self._append_activity(
                run_id,
                conversation_id,
                "run_cancelled" if state == "cancelled" else "run_failed",
                state,
                "Assistant run cancelled" if state == "cancelled" else "Assistant run failed",
                {"assistant_message_id": assistant_message_id, "user_message_id": user_message_id, "error": error.public_payload()},
            )
            self._store.update_message(user_message_id, self._store.get_message(user_message_id).content, "failed", error.code.value)
            event_type = ConversationEventType.RUN_CANCELLED if state == "cancelled" else ConversationEventType.RUN_FAILED
            yield ConversationEvent(
                event_type,
                run_id,
                conversation_id,
                assistant_message_id,
                payload={"user_message_id": user_message_id, "error": error.public_payload()},
            )
        except Exception as exc:
            checkpoint = flush_delta_checkpoint()
            if checkpoint is not None:
                yield checkpoint
            error = AiraError(ErrorCode.INTERNAL, "Conversation execution failed unexpectedly.", "conversation", False, details={"exception": str(exc)})
            self._store.update_message(assistant_message_id, content, "failed")
            self._store.update_run_status(run_id, "failed")
            self._append_activity(
                run_id,
                conversation_id,
                "run_failed",
                "failed",
                "Assistant run failed",
                {"assistant_message_id": assistant_message_id, "user_message_id": user_message_id, "error": error.public_payload()},
            )
            self._store.update_message(user_message_id, self._store.get_message(user_message_id).content, "failed", error.code.value)
            yield ConversationEvent(
                ConversationEventType.RUN_FAILED,
                run_id,
                conversation_id,
                assistant_message_id,
                payload={"user_message_id": user_message_id, "error": error.public_payload()},
            )

    def cancel_run(self, run_id: str) -> None:
        """Persist cancellation and prevent the active stream from accepting more work."""
        run = self._store.get_run(run_id)
        if run is None:
            raise AiraError(ErrorCode.VALIDATION, "The requested run does not exist.", "conversation", False)
        if run.status in {"completed", "failed", "cancelled"}:
            return
        self._store.update_run_status(run_id, "cancelled")
        assistant_message_id = self._assistant_message_id(run_id)
        if assistant_message_id is not None:
            message = self._store.get_message(assistant_message_id)
            if message is not None and message.status == "streaming":
                self._store.update_message(assistant_message_id, message.content, "cancelled")

    def start_task(self, *, task_id: str, run_id: str, title: str, budget: TaskBudget, parent_task_id: str | None = None) -> AgentTask:
        """Create one bounded root or subagent task and persist an activity audit."""
        run = self._store.get_run(run_id)
        if run is None:
            raise AiraError(ErrorCode.VALIDATION, "A task requires an existing run.", "conversation", False)
        with self._lock:
            if task_id in self._tasks:
                return self._tasks[task_id]
            siblings = [task for task in self._tasks.values() if task.run_id == run_id and task.parent_task_id == parent_task_id]
            if parent_task_id is not None:
                parent = self._tasks.get(parent_task_id)
                if parent is None:
                    raise AiraError(ErrorCode.VALIDATION, "Parent task does not exist.", "conversation", False)
                if len(siblings) >= parent.budget.max_subagents:
                    raise AiraError(ErrorCode.POLICY_DENIED, "The parent task subagent budget is exhausted.", "conversation", False)
            task = AgentTask(task_id, run_id, parent_task_id, title, TaskState.RUNNING, 0, budget)
            self._persist_task(task)
            self._tasks[task_id] = task
        self._append_activity(run_id, run.conversation_id, "task_started", "running", title, {"task_id": task_id, "parent_task_id": parent_task_id, "budget": asdict(budget)})
        return task

    def record_task_step(self, task_id: str) -> AgentTask:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise AiraError(ErrorCode.VALIDATION, "Task does not exist.", "conversation", False)
            if task.state is not TaskState.RUNNING:
                raise AiraError(ErrorCode.POLICY_DENIED, "Only a running task can consume a step.", "conversation", False)
            if task.step_count >= task.budget.max_steps:
                failed = AgentTask(task.task_id, task.run_id, task.parent_task_id, task.title, TaskState.FAILED, task.step_count, task.budget)
                self._persist_task(failed)
                self._tasks[task_id] = failed
                raise AiraError(ErrorCode.POLICY_DENIED, "The task step budget is exhausted.", "conversation", False)
            updated = AgentTask(task.task_id, task.run_id, task.parent_task_id, task.title, TaskState.RUNNING, task.step_count + 1, task.budget)
            self._persist_task(updated)
            self._tasks[task_id] = updated
            return updated

    def finish_task(self, task_id: str, *, succeeded: bool) -> AgentTask:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise AiraError(ErrorCode.VALIDATION, "Task does not exist.", "conversation", False)
            state = TaskState.COMPLETED if succeeded else TaskState.FAILED
            updated = AgentTask(task.task_id, task.run_id, task.parent_task_id, task.title, state, task.step_count, task.budget)
            self._persist_task(updated)
            self._tasks[task_id] = updated
        run = self._store.get_run(updated.run_id)
        assert run is not None
        self._append_activity(updated.run_id, run.conversation_id, "task_completed" if succeeded else "task_failed", state.value, updated.title, {"task_id": updated.task_id, "step_count": updated.step_count})
        return updated

    def _restore_recoverable_tasks(self) -> None:
        """Hydrate unfinished task graphs created before the current process instance."""
        for record in self._store.list_recoverable_conversation_tasks():
            try:
                task = AgentTask(
                    record.task_id,
                    record.run_id,
                    record.parent_task_id,
                    record.title,
                    TaskState(record.state),
                    record.step_count,
                    TaskBudget(record.max_subagents, record.max_steps),
                )
            except (TypeError, ValueError) as exc:
                raise AiraError(ErrorCode.INTERNAL, "Stored task state could not be recovered.", "conversation", False) from exc
            self._tasks[task.task_id] = task

    def _persist_task(self, task: AgentTask) -> None:
        self._store.upsert_conversation_task(
            task.task_id,
            task.run_id,
            task.title,
            task.state.value,
            task.step_count,
            task.budget.max_subagents,
            task.budget.max_steps,
            task.parent_task_id,
        )

    def _replay_completed_run(self, run_id: str, conversation_id: str) -> Iterator[ConversationEvent]:
        for event in self._store.list_activity(run_id):
            event_type = {
                "run_started": ConversationEventType.RUN_STARTED,
                "assistant_delta": ConversationEventType.ASSISTANT_DELTA,
                "run_completed": ConversationEventType.RUN_COMPLETED,
                "run_failed": ConversationEventType.RUN_FAILED,
                "run_cancelled": ConversationEventType.RUN_CANCELLED,
            }.get(event.event_type)
            if event_type is not None:
                delta = event.payload.get("delta") if event_type is ConversationEventType.ASSISTANT_DELTA else None
                yield ConversationEvent(
                    event_type,
                    run_id,
                    conversation_id,
                    event.payload.get("assistant_message_id"),
                    delta if isinstance(delta, str) else None,
                    payload=event.payload,
                )

    def _append_activity(self, run_id: str, conversation_id: str, event_type: str, status: str, summary: str, payload: Mapping[str, Any]) -> None:
        self._store.append_activity(f"event-{uuid4().hex}", run_id, conversation_id, event_type, status, summary, payload)

    def _is_cancelled(self, run_id: str) -> bool:
        run = self._store.get_run(run_id)
        return run is not None and run.status == "cancelled"

    def _assistant_message_id(self, run_id: str) -> str | None:
        for event in self._store.list_activity(run_id):
            identifier = event.payload.get("assistant_message_id")
            if isinstance(identifier, str):
                return identifier
        return None
