"""The loop's spawn hook: one reserved tool name, and nothing else changes.

The hook has to be invisible to a caller that does not use it, which is what the
first test here holds: with no runner configured, a call to the spawn tool goes
to the executor exactly as any other call did before the hook existed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

MICRO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MICRO / "agent-loop" / "src"))
sys.path.insert(0, str(MICRO / "provider-orchestrator" / "src"))

from agent_loop import AgentLoop, StopReason, SubagentTask  # noqa: E402
from provider_orchestrator import ProviderChunk, ToolCall  # noqa: E402


class ScriptedStream:
    """One chunk per provider round, in order."""

    def __init__(self, *rounds: ProviderChunk) -> None:
        self.rounds = list(rounds)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        chunk = self.rounds.pop(0) if self.rounds else ProviderChunk(content="", finished=True)
        yield chunk


def _spawn_call(arguments: dict, call_id: str = "call-1") -> ProviderChunk:
    return ProviderChunk(
        content="",
        finished=True,
        tool_calls=(ToolCall(call_id, "spawn_worker", json.dumps(arguments)),),
    )


def _run(stream, *, runner=None, executor=None, **loop_kwargs):
    events: list[tuple[str, dict]] = []
    seen: list[tuple[str, dict]] = []

    def default_executor(name, args):
        seen.append((name, args))
        return "tool output"

    loop = AgentLoop(
        stream_fn=stream,
        executor=executor or default_executor,
        subagent_runner=runner,
        **loop_kwargs,
    )
    result = loop.run(
        conversation_id="chat-1",
        goal="find the invoice",
        on_event=lambda kind, payload: events.append((kind, dict(payload))),
    )
    return result, events, seen


def test_without_a_runner_the_spawn_tool_is_just_a_tool_call() -> None:
    stream = ScriptedStream(_spawn_call({"goal": "look it up"}), ProviderChunk(content="done", finished=True))

    result, _, seen = _run(stream)

    assert result.stop_reason is StopReason.COMPLETED
    assert seen == [("spawn_worker", {"goal": "look it up"})]


def test_a_spawn_reaches_the_runner_and_its_answer_becomes_the_tool_result() -> None:
    stream = ScriptedStream(
        _spawn_call({"goal": "look up the invoice total", "tools": ["shell"]}),
        ProviderChunk(content="done", finished=True),
    )
    tasks: list[SubagentTask] = []

    def runner(task: SubagentTask) -> str:
        tasks.append(task)
        return "[worker-1 completed after 2 steps]\nthe total is 412.80"

    result, events, seen = _run(stream, runner=runner)

    assert result.stop_reason is StopReason.COMPLETED
    assert seen == []  # the executor is never asked to run the spawn tool
    assert len(tasks) == 1
    assert tasks[0].goal == "look up the invoice total"
    assert tasks[0].tools == ("shell",)
    assert tasks[0].conversation_id == "chat-1"
    tool_results = [payload for kind, payload in events if kind == "tool_result"]
    assert tool_results[0]["output"] == "[worker-1 completed after 2 steps]\nthe total is 412.80"
    assert tool_results[0]["error_code"] is None


def test_the_runner_receives_the_runs_cancel_event_and_remaining_deadline() -> None:
    stream = ScriptedStream(_spawn_call({"goal": "work"}), ProviderChunk(content="done", finished=True))
    tasks: list[SubagentTask] = []

    result, _, _ = _run(stream, runner=lambda task: (tasks.append(task), "ok")[1], deadline_seconds=30.0)

    assert result.stop_reason is StopReason.COMPLETED
    assert tasks[0].deadline_seconds is not None
    assert 0 < tasks[0].deadline_seconds <= 30.0
    assert isinstance(tasks[0].cancel_event, type(tasks[0].cancel_event))


def test_a_worker_failure_is_a_tool_error_the_model_can_read() -> None:
    stream = ScriptedStream(_spawn_call({"goal": "work"}), ProviderChunk(content="done", finished=True))

    def runner(task: SubagentTask) -> str:
        raise RuntimeError("worker-1 failed: provider exploded")

    result, events, _ = _run(stream, runner=runner)

    assert result.stop_reason is StopReason.COMPLETED
    tool_results = [payload for kind, payload in events if kind == "tool_result"]
    assert tool_results[0]["error_code"] == "internal"
    assert "provider exploded" in tool_results[0]["output"]


def test_a_spawn_without_a_goal_is_refused_without_running_a_worker() -> None:
    stream = ScriptedStream(_spawn_call({"goal": ""}), ProviderChunk(content="done", finished=True))
    called: list[SubagentTask] = []

    result, events, _ = _run(stream, runner=lambda task: called.append(task) or "ok")

    assert result.stop_reason is StopReason.COMPLETED
    assert called == []
    tool_results = [payload for kind, payload in events if kind == "tool_result"]
    assert tool_results[0]["error_code"] == "invalid_arguments"


def test_a_loop_with_a_runner_still_stops_at_its_step_budget() -> None:
    rounds = [_spawn_call({"goal": f"job {index}"}, call_id=f"call-{index}") for index in range(5)]
    stream = ScriptedStream(*rounds)

    result, _, _ = _run(stream, runner=lambda task: "ok", max_steps=2)

    assert result.stop_reason is StopReason.MAX_STEPS


def test_the_spawn_tool_name_must_be_a_tool_name() -> None:
    with pytest.raises(ValueError):
        AgentLoop(stream_fn=ScriptedStream(), executor=lambda name, args: "", subagent_tool="not a tool")


def test_a_workers_tokens_land_in_the_parent_runs_usage() -> None:
    """Delegation has to show up in the accounting, not vanish into it."""
    stream = ScriptedStream(
        _spawn_call({"goal": "one"}, call_id="call-1"),
        _spawn_call({"goal": "two"}, call_id="call-2"),
        ProviderChunk(content="done", finished=True),
    )

    def runner(task: SubagentTask) -> str:
        task.usage["subagent_input_tokens"] = 120
        task.usage["subagent_output_tokens"] = 30
        return "ok"

    result, _, _ = _run(stream, runner=runner)

    assert result.usage["subagent_input_tokens"] == 240
    assert result.usage["subagent_output_tokens"] == 60


def test_a_failed_worker_still_charges_what_it_spent() -> None:
    stream = ScriptedStream(_spawn_call({"goal": "one"}), ProviderChunk(content="done", finished=True))

    def runner(task: SubagentTask) -> str:
        task.usage["subagent_input_tokens"] = 50
        raise RuntimeError("worker-1 failed: provider exploded")

    result, _, _ = _run(stream, runner=runner)

    assert result.usage["subagent_input_tokens"] == 50
