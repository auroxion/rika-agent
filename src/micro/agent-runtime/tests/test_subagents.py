"""A worker is the same loop one level down, and the budget is what stops it.

These tests hold the three limits that make delegation safe to turn on: depth is
one, the number of workers is the budget's, and a stopped run stops its workers.
They also hold the two things the UI needs from a spawn, which are a worker it
can name and progress it can show.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

MICRO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MICRO / "agent-runtime" / "src"))

from agent_runtime import (  # noqa: E402
    AgentBudget,
    AgentRuntime,
    SubagentBudgetError,
    SubagentCoordinator,
    SubagentDepthError,
    SubagentError,
)


class FakeLoop:
    """The worker's loop, scripted: it reports one tool call and returns text."""

    def __init__(self, spec, *, fail: Exception | None = None) -> None:
        self.spec = spec
        self.fail = fail

    def run(self, *, conversation_id, goal, tools=(), history=(), idempotency_prefix="", cancel_event=None, on_event=None):
        if on_event is not None:
            on_event("tool_call", {"name": "shell", "step": 1})
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(
            final_text=f"did: {goal}",
            steps_used=2,
            stop_reason=SimpleNamespace(value="completed"),
        )


def _task(goal: str = "find the invoice total", **overrides):
    fields = {
        "call_id": "call-1",
        "goal": goal,
        "tools": (),
        "step": 1,
        "conversation_id": "chat-1",
        "emit": lambda kind, payload: None,
        "cancel_event": threading.Event(),
        "deadline_seconds": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _coordinator(events: list, *, max_subagents: int = 2, allowed_tools=None, fail=None):
    return SubagentCoordinator(
        loop_factory=lambda spec: FakeLoop(spec, fail=fail),
        allowed_tools=allowed_tools,
        max_subagents=max_subagents,
        worker_max_steps=8,
        worker_deadline_seconds=600.0,
    )


def test_a_budget_refuses_a_step_count_that_cannot_run() -> None:
    with pytest.raises(ValueError):
        AgentBudget(max_steps=0, max_subagents=1)
    with pytest.raises(ValueError):
        AgentBudget(max_steps=True, max_subagents=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        AgentBudget(max_steps=4, max_subagents=-1)


def test_the_worker_budget_is_a_ceiling_not_a_suggestion() -> None:
    runtime = AgentRuntime(AgentBudget(max_steps=8, max_subagents=2))

    assert [runtime.spawn_subagent() for _ in range(2)] == [1, 2]
    with pytest.raises(SubagentBudgetError):
        runtime.spawn_subagent()


def test_a_worker_cannot_spawn_a_worker() -> None:
    runtime = AgentRuntime(AgentBudget(max_steps=8, max_subagents=4))
    worker = runtime.child()

    assert worker.depth == 2
    with pytest.raises(SubagentDepthError):
        worker.spawn_subagent()
    with pytest.raises(SubagentDepthError):
        worker.child()


def test_a_child_shares_the_parents_cancel_event() -> None:
    runtime = AgentRuntime(AgentBudget(max_steps=8, max_subagents=1))

    assert runtime.child().cancel_event is runtime.cancel_event


def test_a_spawn_emits_the_frames_a_worker_surface_needs() -> None:
    events: list[tuple[str, dict]] = []
    coordinator = _coordinator(events)

    result = coordinator.spawn(_task(emit=lambda kind, payload: events.append((kind, dict(payload)))))

    assert [kind for kind, _ in events] == ["subagent_spawned", "subagent_progress", "subagent_finished"]
    spawned = events[0][1]
    assert spawned["worker_id"] == "worker-1"
    assert spawned["title"] == "find the invoice total"
    assert spawned["depth"] == 2
    assert events[1][1] == {"worker_id": "worker-1", "phase": "tool", "tool": "shell", "step": 1}
    assert events[2][1]["state"] == "completed"
    assert events[2][1]["steps"] == 2
    assert result.startswith("[worker-1 completed after 2 steps]")
    assert "did: find the invoice total" in result


def test_a_worker_failure_is_reported_and_raises_to_the_parent() -> None:
    events: list[tuple[str, dict]] = []
    coordinator = _coordinator(events, fail=RuntimeError("provider exploded"))

    with pytest.raises(SubagentError):
        coordinator.spawn(_task(emit=lambda kind, payload: events.append((kind, dict(payload)))))

    assert [kind for kind, _ in events] == ["subagent_spawned", "subagent_progress", "subagent_failed"]
    assert "provider exploded" in events[-1][1]["error"]


def test_the_spawn_count_is_the_budget() -> None:
    coordinator = _coordinator([], max_subagents=1)

    coordinator.spawn(_task())

    with pytest.raises(SubagentBudgetError):
        coordinator.spawn(_task("second job"))


def test_a_worker_never_receives_the_spawn_tool() -> None:
    seen: list[tuple[str, ...]] = []
    coordinator = SubagentCoordinator(
        loop_factory=lambda spec: (seen.append(spec.tools), FakeLoop(spec))[1],
        allowed_tools=frozenset({"shell", "spawn_worker", "web_search"}),
        max_subagents=1,
    )

    coordinator.spawn(_task(tools=("shell", "spawn_worker")))

    assert seen == [("shell",)]


def test_a_worker_cannot_be_given_a_tool_outside_the_allowlist() -> None:
    seen: list[tuple[str, ...]] = []
    coordinator = SubagentCoordinator(
        loop_factory=lambda spec: (seen.append(spec.tools), FakeLoop(spec))[1],
        allowed_tools=frozenset({"web_search"}),
        max_subagents=1,
    )

    coordinator.spawn(_task(tools=("host_run_command",)))

    # A request for a tool the worker may not hold falls back to the allowlist
    # rather than leaving the worker with no tools at all.
    assert seen == [("web_search",)]


def test_a_worker_deadline_is_never_more_than_the_parent_has_left() -> None:
    seen: list[float] = []
    coordinator = SubagentCoordinator(
        loop_factory=lambda spec: (seen.append(spec.deadline_seconds), FakeLoop(spec))[1],
        max_subagents=2,
        worker_deadline_seconds=600.0,
    )

    coordinator.spawn(_task(deadline_seconds=5.0))
    coordinator.spawn(_task(deadline_seconds=10_000.0))

    assert seen == [5.0, 600.0]


def test_a_cancelled_parent_hands_its_event_to_the_worker() -> None:
    cancel = threading.Event()
    seen: list[threading.Event] = []
    coordinator = SubagentCoordinator(
        loop_factory=lambda spec: (seen.append(spec.cancel_event), FakeLoop(spec))[1],
        max_subagents=1,
    )

    cancel.set()
    coordinator.spawn(_task(cancel_event=cancel))

    assert seen[0] is cancel
    assert seen[0].is_set()


def test_a_spawn_without_a_goal_is_refused_before_a_worker_starts() -> None:
    coordinator = _coordinator([])

    with pytest.raises(SubagentError):
        coordinator.spawn(_task(goal="   "))


def test_the_coordinator_keeps_the_workers_full_answer() -> None:
    coordinator = _coordinator([])

    coordinator.spawn(_task())

    outcome = coordinator.outcome("worker-1")
    assert outcome is not None
    assert outcome.ok is True
    assert outcome.text == "did: find the invoice total"


def test_progress_carries_no_worker_text() -> None:
    """A worker's streamed answer must not leak into the chat surface."""
    events: list[tuple[str, dict]] = []

    class Talkative(FakeLoop):
        def run(self, **kwargs):
            kwargs["on_event"]("text", {"text": "secret partial answer", "step": 1})
            return super().run(**kwargs)

    coordinator = SubagentCoordinator(loop_factory=Talkative, max_subagents=1)
    coordinator.spawn(_task(emit=lambda kind, payload: events.append((kind, dict(payload)))))

    assert all("secret partial answer" not in str(payload) for _, payload in events)


def test_a_worker_reports_what_it_spent_to_the_run_that_started_it() -> None:
    task = _task()
    task.usage = {}

    class Spending(FakeLoop):
        def run(self, **kwargs):
            result = super().run(**kwargs)
            result.usage = {"input_tokens": 100, "output_tokens": 20}
            return result

    coordinator = SubagentCoordinator(loop_factory=Spending, max_subagents=2)
    coordinator.spawn(task)
    coordinator.spawn(task)

    assert task.usage == {"subagent_input_tokens": 200, "subagent_output_tokens": 40}
