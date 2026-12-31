"""One level of delegation: a run can start workers, a worker cannot.

The loop under this module is the same bounded loop the front agent runs, with
its own step budget, its own tool subset and no spawner of its own. That is the
whole design: a worker is not a second agent framework, it is the existing loop
called from inside a tool call.

What this module refuses, because each one is a way the feature turns into a
provider bill rather than a feature:

* a worker starting a worker (``SubagentDepthError``);
* more workers than the budget allows (``SubagentBudgetError``);
* a worker that outlives the run that started it (the parent's cancel event is
  handed down, and the deadline is the smaller of the parent's remainder and
  the worker's own ceiling);
* a worker holding the tool that starts workers, or any tool that blocks on a
  person's answer (``allowed_tools`` is an allowlist, not a denylist).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .budget import DEFAULT_WORKER_DEADLINE_SECONDS, AgentBudget
from .runtime import AgentRuntime, SubagentError

#: The tool a front agent calls to hand work to a worker. The bridge advertises
#: this name and the loop intercepts it, so the two cannot drift apart.
SPAWN_WORKER_TOOL = "spawn_worker"

#: Tool names a worker may never be given, whatever the caller's allowlist says.
WORKER_FORBIDDEN_TOOLS = frozenset({SPAWN_WORKER_TOOL})


class WorkerLoop(Protocol):
    """The part of ``AgentLoop`` a worker uses."""

    def run(
        self,
        *,
        conversation_id: str,
        goal: str,
        tools: Sequence[Any] = ...,
        history: Sequence[Mapping[str, Any]] = ...,
        idempotency_prefix: str = ...,
        cancel_event: threading.Event | None = ...,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = ...,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class WorkerSpec:
    """What the coordinator hands the loop factory for one worker."""

    worker_id: str
    goal: str
    tools: tuple[str, ...]
    conversation_id: str
    cancel_event: threading.Event
    deadline_seconds: float | None
    max_steps: int


@dataclass(frozen=True, slots=True)
class WorkerOutcome:
    """How one worker ended, in the terms a person reads in the activity list."""

    worker_id: str
    ok: bool
    text: str
    stop_reason: str
    steps: int
    error: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


LoopFactory = Callable[[WorkerSpec], WorkerLoop]
EmitFn = Callable[[str, Mapping[str, Any]], None]

#: How much of a worker's answer the parent's tool result carries. The rest is
#: trimmed with a marker rather than silently dropped.
WORKER_RESULT_CHARS = 8_000


@dataclass
class SubagentCoordinator:
    """Starts workers for one run and reports what they are doing."""

    loop_factory: LoopFactory
    allowed_tools: frozenset[str] | None = None
    max_subagents: int = 4
    worker_max_steps: int = 8
    worker_deadline_seconds: float = DEFAULT_WORKER_DEADLINE_SECONDS
    runtime: AgentRuntime | None = None
    _workers: dict[str, WorkerOutcome] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        if self.max_subagents < 0:
            raise ValueError("max_subagents must not be negative")
        if self.worker_max_steps < 1:
            raise ValueError("worker_max_steps must be at least 1")
        if self.worker_deadline_seconds <= 0:
            raise ValueError("worker_deadline_seconds must be positive")
        if self.runtime is None:
            self.runtime = AgentRuntime(AgentBudget(max_steps=self.worker_max_steps, max_subagents=self.max_subagents))

    # -- the hook the loop calls ---------------------------------------------

    def spawn(self, task: Any) -> str:
        """Run one worker for ``task`` and return what the parent's tool result says.

        ``task`` is the loop's ``SubagentTask``; the fields are read by name so
        the two packages stay independent of each other's imports.
        """
        assert self.runtime is not None
        ordinal = self.runtime.spawn_subagent()
        worker_id = f"worker-{ordinal}"
        goal = str(getattr(task, "goal", "") or "").strip()
        if not goal:
            raise SubagentError("a worker needs a goal")
        emit: EmitFn = getattr(task, "emit", None) or (lambda kind, payload: None)
        parent_cancel = getattr(task, "cancel_event", None)
        cancel_event = parent_cancel if isinstance(parent_cancel, threading.Event) else self.runtime.cancel_event
        tools = self._tools_for(task)
        deadline = self._deadline_for(task)
        spec = WorkerSpec(
            worker_id=worker_id,
            goal=goal,
            tools=tools,
            conversation_id=str(getattr(task, "conversation_id", "") or ""),
            cancel_event=cancel_event,
            deadline_seconds=deadline,
            max_steps=self.worker_max_steps,
        )
        emit(
            "subagent_spawned",
            {
                "worker_id": worker_id,
                "title": _title(goal),
                "goal": goal[:2_000],
                "depth": self.runtime.depth + 1,
                "max_steps": self.worker_max_steps,
                "tools": list(tools),
                "call_id": str(getattr(task, "call_id", "") or ""),
            },
        )
        started = time.monotonic()
        steps = 0
        try:
            loop = self.loop_factory(spec)
            result = loop.run(
                conversation_id=spec.conversation_id,
                goal=goal,
                tools=(),
                history=(),
                idempotency_prefix=f"{worker_id}-{uuid.uuid4().hex[:8]}",
                cancel_event=cancel_event,
                on_event=lambda kind, payload: self._forward(emit, worker_id, kind, payload),
            )
        except BaseException as error:  # a worker fault is a result, not a crash
            outcome = WorkerOutcome(
                worker_id=worker_id,
                ok=False,
                text="",
                stop_reason="failed",
                steps=steps,
                error=f"{type(error).__name__}: {error}",
            )
            self._workers[worker_id] = outcome
            emit(
                "subagent_failed",
                {
                    "worker_id": worker_id,
                    "state": "failed",
                    "error": outcome.error,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                },
            )
            raise SubagentError(f"{worker_id} failed: {outcome.error}") from error
        steps = int(getattr(result, "steps_used", 0) or 0)
        text = str(getattr(result, "final_text", "") or "")
        stop_reason = str(getattr(getattr(result, "stop_reason", ""), "value", "") or "")
        usage = _worker_usage(result)
        outcome = WorkerOutcome(
            worker_id=worker_id, ok=True, text=text, stop_reason=stop_reason, steps=steps, usage=usage
        )
        self._workers[worker_id] = outcome
        self._charge(task, usage)
        emit(
            "subagent_finished",
            {
                "worker_id": worker_id,
                "state": "completed",
                "stop_reason": stop_reason,
                "steps": steps,
                "summary": _title(text) if text else "",
                "usage": dict(usage),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
        )
        return _result_text(outcome)

    # -- worker plumbing ------------------------------------------------------

    def outcome(self, worker_id: str) -> WorkerOutcome | None:
        """How one worker ended, for a caller that wants the full text."""
        return self._workers.get(worker_id)

    @staticmethod
    def _charge(task: Any, usage: Mapping[str, int]) -> None:
        """Add the worker's spend to the run's usage under ``subagent_`` keys.

        The parent run's token accounting then shows what delegation cost, as its
        own line rather than folded invisibly into the parent's calls.
        """
        target = getattr(task, "usage", None)
        if not isinstance(target, dict):
            return
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool):
                target[f"subagent_{key}"] = target.get(f"subagent_{key}", 0) + value

    def _tools_for(self, task: Any) -> tuple[str, ...]:
        """The tool names this worker may use: allowlisted and never the spawner."""
        requested = getattr(task, "tools", ())
        names = tuple(str(name) for name in requested if isinstance(name, str) and name)
        if self.allowed_tools is not None:
            permitted = self.allowed_tools
            names = tuple(name for name in names if name in permitted) or tuple(
                sorted(permitted - WORKER_FORBIDDEN_TOOLS)
            )
        return tuple(name for name in dict.fromkeys(names) if name not in WORKER_FORBIDDEN_TOOLS)

    def _deadline_for(self, task: Any) -> float:
        """The worker's ceiling, never more than the parent has left."""
        remaining = getattr(task, "deadline_seconds", None)
        if isinstance(remaining, (int, float)) and not isinstance(remaining, bool) and remaining > 0:
            return min(float(remaining), self.worker_deadline_seconds)
        return self.worker_deadline_seconds

    @staticmethod
    def _forward(emit: EmitFn, worker_id: str, kind: str, payload: Mapping[str, Any]) -> None:
        """Turn a worker's own loop events into one progress event per step.

        Text deltas are deliberately not forwarded: a worker's answer belongs in
        the parent's tool result, not in the chat surface, which is showing the
        front agent's reply.
        """
        if kind == "tool_call":
            emit(
                "subagent_progress",
                {
                    "worker_id": worker_id,
                    "phase": "tool",
                    "tool": str(payload.get("name", "")),
                    "step": int(payload.get("step", 0) or 0),
                },
            )
        elif kind == "guard":
            emit(
                "subagent_progress",
                {
                    "worker_id": worker_id,
                    "phase": "guard",
                    "reason": str(payload.get("reason", "")),
                    "step": int(payload.get("step", 0) or 0),
                },
            )


def _worker_usage(result: Any) -> dict[str, int]:
    """The token counts a worker's own loop reported, if it reported any."""
    raw = getattr(result, "usage", None)
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): int(value)
        for key, value in raw.items()
        if isinstance(value, int) and not isinstance(value, bool)
    }


def _title(text: str, limit: int = 80) -> str:
    single_line = " ".join(text.split())
    return single_line if len(single_line) <= limit else single_line[: limit - 1] + "…"


def _result_text(outcome: WorkerOutcome) -> str:
    header = f"[{outcome.worker_id} {outcome.stop_reason or 'finished'} after {outcome.steps} steps]"
    body = outcome.text.strip()
    if len(body) > WORKER_RESULT_CHARS:
        body = body[:WORKER_RESULT_CHARS] + f"…[worker answer trimmed at {WORKER_RESULT_CHARS} characters]"
    return f"{header}\n{body}" if body else header
