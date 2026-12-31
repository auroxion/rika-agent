"""Bounded agentic tool-execution loop over Aira provider orchestration.

The loop streams one provider round at a time, surfaces text and tool calls as
typed events, executes requested tools through a caller-supplied executor, and
feeds results back until the model stops calling tools, the step budget is
exhausted, or cancellation is requested. It owns no I/O and no secrets.

Loop hardening rules are adapted from the DeepSeek harness and re-specified for
this project's stdlib-first design:

* caller history is validated and tool-call/result pairing is enforced before
  the first request, so the provider never sees an unanswered assistant turn;
* the assistant tool-call arguments echoed back into history are bounded;
* a repeated identical call produces an advisory reminder instead of silently
  burning the step budget;
* tool failures carry a stable code the model can act on;
* oversized output can be spilled by the caller, which receives the full text
  and returns a locator the model can follow;
* a stream attempt that failed before producing any output may be retried with
  bounded backoff.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from provider_orchestrator import Capability, GenerationSettings, ProviderChunk, ProviderRequest, ToolSpec

Executor = Callable[[str, dict[str, Any]], str]
StreamFn = Callable[[ProviderRequest], Iterator[ProviderChunk]]
OnEvent = Callable[[str, Mapping[str, Any]], None]
SpillHandler = Callable[[str, str], str | None]

#: The tool a front agent calls to hand work to a worker. The name is the one the
#: bridge advertises in its tool table, and the loop intercepts it instead of
#: calling the executor, so a worker is never a tool the executor has to fake.
DEFAULT_SUBAGENT_TOOL = "spawn_worker"


@dataclass(frozen=True, slots=True)
class SubagentTask:
    """One worker the model asked for, as the loop hands it to the runner.

    The runner is the caller's, not the loop's: the loop owns no I/O, so it does
    not know how a worker is built, which provider it streams from, or what its
    tool subset is. It passes the cancellation event and the remaining deadline
    down so a worker cannot outlive the run that started it.
    """

    call_id: str
    goal: str
    tools: tuple[str, ...]
    step: int
    conversation_id: str
    emit: OnEvent
    cancel_event: threading.Event
    deadline_seconds: float | None
    #: Where a runner adds what the worker spent, under its own keys. The loop
    #: folds it into the run's usage, so delegation shows up in the same
    #: accounting as the parent's own calls instead of disappearing into it.
    usage: dict[str, int] = field(default_factory=dict)


SubagentRunner = Callable[[SubagentTask], str]

MAX_TOOL_NAME_ARGS_CHARS = 200_000

#: Smallest tool output budget the loop can honour. A caller that offers the
#: budget as a setting has to refuse anything below this, or the value is saved
#: and then every run fails when the loop is built.
MIN_TOOL_OUTPUT_CHARS = 256
_TRUNCATION_MARKER = "\n…[output truncated]"
_MESSAGE_ROLES = frozenset({"user", "assistant", "tool"})
DEFAULT_REPEAT_THRESHOLDS = (3, 5, 8)


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_STEPS = "max_steps"
    MAX_TOKENS = "max_tokens"
    DEADLINE = "deadline"
    CANCELLED = "cancelled"
    STREAM_ERROR = "stream_error"


class ToolErrorCode(StrEnum):
    """Stable failure identity reported to the model on a tool result."""

    INVALID_ARGUMENTS = "invalid_arguments"
    NOT_FOUND = "not_found"
    DENIED = "denied"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class ToolExecutionError(RuntimeError):
    """Executor failure carrying a stable, model-actionable code."""

    def __init__(self, message: str, *, code: ToolErrorCode = ToolErrorCode.INTERNAL) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RepeatGuardPolicy:
    """Advisory detector for consecutive identical tool calls.

    ``thresholds`` are the consecutive-call counts that trigger a reminder and
    must be integers of at least 2 with no duplicates. The guard never vetoes a
    call and never changes the stop reason; it only appends a labelled user-role
    reminder naming the tool, the run length, and a bounded argument preview.
    """

    thresholds: tuple[int, ...] = DEFAULT_REPEAT_THRESHOLDS
    arguments_preview_chars: int = 500

    def __post_init__(self) -> None:
        if not self.thresholds:
            raise ValueError("repeat guard thresholds must not be empty")
        for value in self.thresholds:
            if not isinstance(value, int) or isinstance(value, bool) or value < 2:
                raise ValueError(f"repeat guard threshold must be an integer >= 2, got {value!r}")
        if len(set(self.thresholds)) != len(self.thresholds):
            raise ValueError("repeat guard thresholds must not contain duplicates")
        if not isinstance(self.arguments_preview_chars, int) or self.arguments_preview_chars < 1:
            raise ValueError("repeat guard arguments_preview_chars must be an integer >= 1")
        object.__setattr__(self, "thresholds", tuple(sorted(self.thresholds)))


@dataclass(frozen=True, slots=True)
class StreamRetryPolicy:
    """Bounded retry for a stream attempt that failed before producing output.

    ``max_attempts`` of 1 disables retrying, which is the default and preserves
    the historical behaviour of failing the whole run on the first error. A
    retry only happens when the failed attempt emitted no text and no tool
    calls, so retried text is never duplicated. Delays wait on the run's cancel
    event, so a cancelled run does not sleep through its backoff.
    """

    max_attempts: int = 1
    initial_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    multiplier: float = 2.0

    def __post_init__(self) -> None:
        if not isinstance(self.max_attempts, int) or isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValueError("stream retry max_attempts must be an integer >= 1")
        for name, value in (
            ("initial_delay_seconds", self.initial_delay_seconds),
            ("max_delay_seconds", self.max_delay_seconds),
        ):
            if value < 0:
                raise ValueError(f"stream retry {name} must not be negative")
        if self.max_delay_seconds < self.initial_delay_seconds:
            raise ValueError("stream retry max_delay_seconds must be >= initial_delay_seconds")
        if self.multiplier < 1:
            raise ValueError("stream retry multiplier must be >= 1")

    def delay_for(self, attempt: int) -> float:
        """Return the delay before retry number ``attempt`` (1-based)."""
        delay = self.initial_delay_seconds * (self.multiplier ** max(0, attempt - 1))
        return min(delay, self.max_delay_seconds)


@dataclass(frozen=True, slots=True)
class AgentLoopResult:
    final_text: str
    steps_used: int
    stop_reason: StopReason
    usage: Mapping[str, int] = field(default_factory=dict)


class _RepeatChain:
    """One run's consecutive-repeat chain state."""

    __slots__ = ("count", "key")

    def __init__(self) -> None:
        self.key: str | None = None
        self.count = 0

    def observe(self, key: str) -> int:
        self.count = self.count + 1 if self.key == key else 1
        self.key = key
        return self.count


class AgentLoop:
    """Run one bounded goal → tools → answer cycle against a streaming provider."""

    def __init__(
        self,
        *,
        stream_fn: StreamFn,
        executor: Executor,
        max_steps: int = 24,
        max_tool_output_chars: int = 100_000,
        request_timeout_guard: Callable[[ProviderRequest], ProviderRequest] | None = None,
        repeat_guard: RepeatGuardPolicy | None = None,
        retry_policy: StreamRetryPolicy | None = None,
        spill_handler: SpillHandler | None = None,
        system: str | None = None,
        max_total_tokens: int | None = None,
        deadline_seconds: float | None = None,
        generation: GenerationSettings | None = None,
        subagent_runner: SubagentRunner | None = None,
        subagent_tool: str = DEFAULT_SUBAGENT_TOOL,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        if max_tool_output_chars < MIN_TOOL_OUTPUT_CHARS:
            raise ValueError(f"max_tool_output_chars must be at least {MIN_TOOL_OUTPUT_CHARS}")
        if system is not None and not system.strip():
            raise ValueError("system instructions must be non-empty when provided")
        if max_total_tokens is not None and (
            isinstance(max_total_tokens, bool) or not isinstance(max_total_tokens, int) or max_total_tokens < 1
        ):
            raise ValueError("max_total_tokens must be a positive whole number when provided")
        if deadline_seconds is not None and (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or deadline_seconds <= 0
        ):
            raise ValueError("deadline_seconds must be positive when provided")
        if not subagent_tool or not all(character.isalnum() or character in "_-" for character in subagent_tool):
            raise ValueError("subagent_tool must be a tool name of letters, digits, underscores or hyphens")
        self._stream_fn = stream_fn
        self._executor = executor
        self._max_steps = max_steps
        self._max_tool_output_chars = max_tool_output_chars
        self._request_guard = request_timeout_guard
        self._repeat_guard = repeat_guard if repeat_guard is not None else RepeatGuardPolicy()
        self._retry_policy = retry_policy if retry_policy is not None else StreamRetryPolicy()
        self._spill_handler = spill_handler
        self._system = system
        self._generation = generation
        self._max_total_tokens = max_total_tokens
        self._deadline_seconds = float(deadline_seconds) if deadline_seconds is not None else None
        self._subagent_runner = subagent_runner
        self._subagent_tool = subagent_tool

    def run(
        self,
        *,
        conversation_id: str,
        goal: str,
        tools: tuple[ToolSpec, ...] = (),
        history: tuple[Mapping[str, Any], ...] = (),
        idempotency_prefix: str = "agent",
        pinned_provider_id: str | None = None,
        pinned_model_id: str | None = None,
        cancel_event: threading.Event | None = None,
        on_event: OnEvent | None = None,
    ) -> AgentLoopResult:
        if not goal.strip():
            raise ValueError("goal must be non-empty")
        emit = on_event or (lambda kind, payload: None)
        cancelled = cancel_event or threading.Event()
        messages = _seed_messages(history, goal, emit)
        chain = _RepeatChain()
        steps = 0
        usage: dict[str, int] = {}

        started = time.monotonic()
        while True:
            if cancelled.is_set():
                emit("finished", {"reason": StopReason.CANCELLED.value, "steps": steps})
                return AgentLoopResult("", steps, StopReason.CANCELLED)
            if self._deadline_seconds is not None and time.monotonic() - started >= self._deadline_seconds:
                emit("finished", {"reason": StopReason.DEADLINE.value, "steps": steps, "usage": dict(usage)})
                return AgentLoopResult("", steps, StopReason.DEADLINE, dict(usage))
            if self._max_total_tokens is not None and sum(usage.values()) >= self._max_total_tokens:
                emit("finished", {"reason": StopReason.MAX_TOKENS.value, "steps": steps, "usage": dict(usage)})
                return AgentLoopResult("", steps, StopReason.MAX_TOKENS, dict(usage))
            if steps >= self._max_steps:
                emit("finished", {"reason": StopReason.MAX_STEPS.value, "steps": steps})
                return AgentLoopResult("", steps, StopReason.MAX_STEPS)

            text_parts, tool_calls, failure = self._attempt_stream(
                conversation_id=conversation_id,
                goal=goal,
                tools=tools,
                messages=messages,
                idempotency_prefix=idempotency_prefix,
                steps=steps,
                pinned_provider_id=pinned_provider_id,
                pinned_model_id=pinned_model_id,
                cancelled=cancelled,
                emit=emit,
                usage=usage,
            )
            if failure is not None:
                emit("finished", {"reason": StopReason.STREAM_ERROR.value, "steps": steps, "error": str(failure)})
                raise failure
            if cancelled.is_set():
                emit("finished", {"reason": StopReason.CANCELLED.value, "steps": steps})
                return AgentLoopResult("", steps, StopReason.CANCELLED)

            assistant_text = "".join(text_parts)
            tool_calls = _dedupe_tool_calls(tool_calls, steps, emit)
            if not tool_calls:
                emit("finished", {"reason": StopReason.COMPLETED.value, "steps": steps + 1})
                return AgentLoopResult(assistant_text, steps + 1, StopReason.COMPLETED, dict(usage))

            steps += 1
            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_text,
                    "tool_calls": [
                        {
                            "call_id": call.call_id,
                            "name": call.name,
                            "arguments": _bounded_text(call.arguments, MAX_TOOL_NAME_ARGS_CHARS),
                        }
                        for call in tool_calls
                    ],
                }
            )
            for call in tool_calls:
                if cancelled.is_set():
                    emit("finished", {"reason": StopReason.CANCELLED.value, "steps": steps})
                    return AgentLoopResult("", steps, StopReason.CANCELLED)
                emit(
                    "tool_call",
                    {"call_id": call.call_id, "name": call.name, "arguments": call.arguments, "step": steps},
                )
                error_code: str | None = None
                try:
                    output = self._dispatch(
                        call,
                        conversation_id=conversation_id,
                        cancelled=cancelled,
                        emit=emit,
                        started=started,
                        step=steps,
                        run_usage=usage,
                    )
                    if not isinstance(output, str):
                        output = str(output)
                except Exception as exc:  # every failure is reported to the model
                    error_code = _error_code_for(exc)
                    output = _tool_error_text(error_code, exc)
                output, truncated, omitted_bytes = self._fit_output(call.name, output, emit)
                emit(
                    "tool_result",
                    {
                        "call_id": call.call_id,
                        "name": call.name,
                        "output": output,
                        "step": steps,
                        "error_code": error_code,
                        "truncated": truncated,
                        "omitted_bytes": omitted_bytes,
                    },
                )
                messages.append({"role": "tool", "tool_call_id": call.call_id, "content": output})
                count = chain.observe(_call_key(call))
                if count in self._repeat_guard.thresholds:
                    reminder = _reminder_text(call.name, count, call.arguments, self._repeat_guard)
                    messages.append({"role": "user", "content": reminder})
                    emit("guard", {"reason": "repeat_tool_call", "name": call.name, "count": count, "step": steps})

    # -- tool dispatch -------------------------------------------------------

    def _dispatch(
        self,
        call: Any,
        *,
        conversation_id: str,
        cancelled: threading.Event,
        emit: OnEvent,
        started: float,
        step: int,
        run_usage: dict[str, int],
    ) -> str:
        """Run one tool call, or hand it to the worker runner when it is the spawn tool.

        The spawn tool is intercepted rather than executed: the runner needs the
        run's cancellation event and its remaining deadline, and neither is
        something a tool executor is given. When no runner is configured the call
        falls through to the executor, so a loop with spawning off behaves exactly
        as it did before this hook existed.
        """
        arguments = call.decoded_arguments()
        if self._subagent_runner is None or call.name != self._subagent_tool:
            return self._executor(call.name, arguments)
        goal = arguments.get("goal")
        if not isinstance(goal, str) or not goal.strip():
            raise ToolExecutionError(
                "spawn_worker needs a non-empty goal describing the work to hand over",
                code=ToolErrorCode.INVALID_ARGUMENTS,
            )
        requested = arguments.get("tools")
        tools = (
            tuple(str(name) for name in requested if isinstance(name, str) and name)
            if isinstance(requested, list)
            else ()
        )
        remaining: float | None = None
        if self._deadline_seconds is not None:
            remaining = max(0.0, self._deadline_seconds - (time.monotonic() - started))
        task = SubagentTask(
            call_id=call.call_id,
            goal=goal.strip(),
            tools=tools,
            step=step,
            conversation_id=conversation_id,
            emit=emit,
            cancel_event=cancelled,
            deadline_seconds=remaining,
        )
        try:
            return self._subagent_runner(task)
        finally:
            # Summed, not adopted: two workers each spent their own tokens, and
            # the parent's usage has to carry both under the runner's keys.
            for key, value in task.usage.items():
                if isinstance(value, int) and not isinstance(value, bool):
                    run_usage[key] = run_usage.get(key, 0) + value

    # -- provider rounds -----------------------------------------------------

    def _attempt_stream(
        self,
        *,
        conversation_id: str,
        goal: str,
        tools: tuple[ToolSpec, ...],
        messages: Sequence[Mapping[str, Any]],
        idempotency_prefix: str,
        steps: int,
        pinned_provider_id: str | None,
        pinned_model_id: str | None,
        cancelled: threading.Event,
        emit: OnEvent,
        usage: dict[str, int],
    ) -> tuple[list[str], list[Any], BaseException | None]:
        """Stream one provider round, retrying only an empty failed attempt.

        Returns the collected text, tool calls, and the failure to re-raise (or
        ``None``). Text already emitted by a failed attempt is never retried,
        because a retry is allowed only when the attempt produced nothing.
        """
        policy = self._retry_policy
        attempt = 1
        while True:
            text_parts: list[str] = []
            tool_calls: list[Any] = []
            request = ProviderRequest(
                conversation_id=conversation_id,
                prompt=goal,
                idempotency_key=(
                    f"{idempotency_prefix}-{steps}" if attempt == 1 else f"{idempotency_prefix}-{steps}-r{attempt}"
                ),
                required_capabilities=frozenset({Capability.CHAT}),
                pinned_provider_id=pinned_provider_id,
                pinned_model_id=pinned_model_id,
                tools=tools,
                history=tuple(messages),
                system=self._system,
                generation=self._generation,
            )
            if self._request_guard is not None:
                request = self._request_guard(request)
            failure: BaseException | None = None
            try:
                for chunk in self._stream_fn(request):
                    if cancelled.is_set():
                        break
                    if chunk.content:
                        text_parts.append(chunk.content)
                        emit("text", {"text": chunk.content, "step": steps})
                    if chunk.tool_calls:
                        tool_calls.extend(chunk.tool_calls)
                    if chunk.usage:
                        _merge_usage(usage, chunk.usage)
                    if chunk.finished:
                        break
            except Exception as exc:  # retried below or propagated by run()
                failure = exc
            if failure is None:
                return text_parts, tool_calls, None
            if cancelled.is_set() or text_parts or tool_calls or attempt >= policy.max_attempts:
                return text_parts, tool_calls, failure
            delay = policy.delay_for(attempt)
            emit(
                "guard",
                {
                    "reason": "stream_retry",
                    "attempt": attempt,
                    "delay_seconds": delay,
                    "step": steps,
                    "error": f"{type(failure).__name__}: {failure}",
                },
            )
            if delay > 0:
                cancelled.wait(delay)
            if cancelled.is_set():
                return [], [], None
            attempt += 1

    # -- output budget -------------------------------------------------------

    def _fit_output(self, name: str, output: str, emit: OnEvent) -> tuple[str, bool, int]:
        """Bound one tool output, spilling it through the caller when provided."""
        budget = self._max_tool_output_chars
        if len(output) <= budget:
            return output, False, 0
        omitted_bytes = len(output[budget:].encode("utf-8", errors="replace"))
        if self._spill_handler is None:
            return output[:budget] + _TRUNCATION_MARKER, True, omitted_bytes
        try:
            replacement = self._spill_handler(name, output)
        except Exception as exc:  # a failed spill must not fail the run
            emit("guard", {"reason": "spill_failed", "name": name, "error": f"{type(exc).__name__}: {exc}"})
            replacement = None
        if isinstance(replacement, str) and replacement:
            return replacement, True, omitted_bytes
        preview, omitted_bytes = retained_preview(output, budget)
        return preview, True, omitted_bytes


# ---------------------------------------------------------------------------
# History seeding: validation and tool-call/result pairing
# ---------------------------------------------------------------------------


def _seed_messages(history: Sequence[Mapping[str, Any]], goal: str, emit: OnEvent) -> list[dict[str, Any]]:
    """Return provider-ready history followed by the goal.

    Unpaired tool state is removed rather than forwarded: an assistant message
    whose ``tool_calls`` lack results (or a result whose call never appeared)
    makes the request malformed. Only the trailing unanswered turn can normally
    occur, so the repair is bounded and reported once as a ``guard`` event.
    """
    if not history:
        return [{"role": "user", "content": goal}]
    out: list[dict[str, Any]] = []
    open_ids: dict[str, int] = {}
    dropped = 0
    for raw in history:
        if not isinstance(raw, Mapping):
            dropped += 1
            continue
        role = raw.get("role")
        if role == "tool":
            call_id = raw.get("tool_call_id")
            if not isinstance(call_id, str) or call_id not in open_ids:
                dropped += 1
                continue
            out.append({"role": "tool", "tool_call_id": call_id, "content": _text_of(raw.get("content"))})
            del open_ids[call_id]
            continue
        if role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": _text_of(raw.get("content"))}
            calls = _history_tool_calls(raw.get("tool_calls"))
            if calls:
                entry["tool_calls"] = calls
                open_ids = {call["call_id"]: len(out) for call in calls}
            out.append(entry)
            continue
        if role == "user":
            if open_ids:
                dropped += _drop_open_turn(out, open_ids)
                open_ids = {}
            out.append({"role": "user", "content": _text_of(raw.get("content"))})
            continue
        dropped += 1
    if open_ids:
        dropped += _drop_open_turn(out, open_ids)
    if dropped:
        emit("guard", {"reason": "history_repaired", "dropped_messages": dropped, "step": 0})
    out.append({"role": "user", "content": goal})
    return out


def _drop_open_turn(out: list[dict[str, Any]], open_ids: Mapping[str, int]) -> int:
    """Remove the assistant message holding unanswered calls and their results."""
    cut = min(open_ids.values())
    kept_tail = [
        message
        for message in out[cut + 1 :]
        if not (message["role"] == "tool" and message.get("tool_call_id") in open_ids)
    ]
    removed = 1 + (len(out) - cut - 1 - len(kept_tail))
    del out[cut:]
    out.extend(kept_tail)
    return removed


def _history_tool_calls(value: Any) -> list[dict[str, Any]]:
    """Validate replayed assistant tool calls, keeping only bounded entries."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    calls: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        call_id, name = item.get("call_id"), item.get("name")
        if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
            continue
        calls.append(
            {
                "call_id": call_id,
                "name": name,
                "arguments": _bounded_text(_text_of(item.get("arguments")), MAX_TOOL_NAME_ARGS_CHARS),
            }
        )
    return calls


def _text_of(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _bounded_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…[truncated {len(text) - limit} chars]"


# ---------------------------------------------------------------------------
# Tool-call helpers
# ---------------------------------------------------------------------------


def _dedupe_tool_calls(tool_calls: Sequence[Any], steps: int, emit: OnEvent) -> list[Any]:
    """Keep the first call per ``call_id``; the model cannot pair duplicates."""
    seen: set[str] = set()
    kept: list[Any] = []
    for call in tool_calls:
        call_id = str(getattr(call, "call_id", "") or "")
        if not call_id:
            emit("guard", {"reason": "tool_call_without_id", "name": str(getattr(call, "name", "")), "step": steps})
            continue
        if call_id in seen:
            name = str(getattr(call, "name", ""))
            emit("guard", {"reason": "duplicate_tool_call", "call_id": call_id, "name": name, "step": steps})
            continue
        seen.add(call_id)
        kept.append(call)
    return kept


def _call_key(call: Any) -> str:
    """Canonical identity of a call: deep-sorted argument JSON, not raw text."""
    try:
        arguments = call.decoded_arguments()
    except Exception:  # undecodable arguments still need an identity
        arguments = {"__raw__": getattr(call, "arguments", "")}
    canonical = json.dumps(_sorted_json(arguments), sort_keys=False, ensure_ascii=False)
    return json.dumps([str(getattr(call, "name", "")), canonical])


def _sorted_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _sorted_json(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_sorted_json(item) for item in value]
    return value


def _reminder_text(name: str, count: int, arguments: str, policy: RepeatGuardPolicy) -> str:
    if count == policy.thresholds[0]:
        return (
            "[repeat-guard] You are repeating the exact same tool call with identical arguments. "
            "Read the previous result before calling again: try different arguments or a different approach, "
            "and finish if enough evidence has been gathered."
        )
    preview = _bounded_text(arguments or "{}", policy.arguments_preview_chars)
    return (
        "[repeat-guard] Repeated tool call detected:\n"
        f"- tool: {name}\n"
        f"- consecutive_calls: {count}\n"
        f"- arguments: {preview}\n"
        "These repeated calls are not making progress. Do not call this tool with these exact arguments again; "
        "choose a different action, different arguments, or finish the task."
    )


def _error_code_for(exc: BaseException) -> str:
    if isinstance(exc, ToolExecutionError):
        return exc.code.value
    for error_type, code in (
        (TimeoutError, ToolErrorCode.TIMEOUT),
        (PermissionError, ToolErrorCode.DENIED),
        (FileNotFoundError, ToolErrorCode.NOT_FOUND),
        (ValueError, ToolErrorCode.INVALID_ARGUMENTS),
    ):
        if isinstance(exc, error_type):
            return code.value
    return ToolErrorCode.INTERNAL.value


def _tool_error_text(code: str, exc: BaseException) -> str:
    message = str(exc) or type(exc).__name__
    return f"tool error [{code}]: {type(exc).__name__}: {message}"


def _merge_usage(total: dict[str, int], chunk_usage: Mapping[str, int]) -> None:
    """Adopt the newest value per token key; adapters report complete per-attempt usage."""
    for key, value in chunk_usage.items():
        if isinstance(value, int) and not isinstance(value, bool):
            total[str(key)] = value


def retained_preview(text: str, budget: int) -> tuple[str, int]:
    """Keep contiguous head and tail halves of the budget, plus an omission notice.

    The retained ends preserve the start and end of a log-like result, which is
    where the actionable evidence usually is; only the middle is dropped. The
    return value is ``(preview, omitted_bytes)``.
    """
    head_budget = budget // 2
    tail_budget = budget - head_budget
    omitted_bytes = len(text[head_budget : len(text) - tail_budget].encode("utf-8", errors="replace"))
    notice = f"\n…[{omitted_bytes} bytes omitted; the full output could not be stored]…\n"
    if len(text) <= budget:
        return text, 0
    return text[:head_budget] + notice + text[len(text) - tail_budget :], omitted_bytes
