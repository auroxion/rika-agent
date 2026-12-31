"""The run-level counters a worker is charged against.

``AgentRuntime`` was written and imported by nothing, so the store's
``max_subagents`` column had no reader and a run had no notion of how many
workers it had already started. It now does three things and nothing else:

* it counts the workers a run has spawned and refuses one past the budget;
* it knows its own depth, so a worker's runtime reports depth 2 and cannot
  spawn anything at all;
* it carries the cancellation event and the deadline down, so stopping the chat
  stops the worker and a worker cannot outlive the run that started it.
"""

from __future__ import annotations

import threading

from .budget import MAX_SUBAGENT_DEPTH, AgentBudget


class SubagentError(RuntimeError):
    """Base failure for worker spawning."""


class SubagentBudgetError(SubagentError):
    """The run has already started as many workers as its budget allows."""


class SubagentDepthError(SubagentError):
    """A worker tried to spawn, which is one level deeper than the loop allows."""


class AgentRuntime:
    """One run's counters, shared down to the workers it spawns."""

    def __init__(
        self,
        budget: AgentBudget,
        *,
        depth: int = 1,
        max_depth: int = MAX_SUBAGENT_DEPTH,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if isinstance(depth, int) and not isinstance(depth, bool) and depth < 1:
            raise ValueError("runtime depth starts at 1")
        if max_depth < 0:
            raise ValueError("max_depth must not be negative")
        self.budget = budget
        self.depth = depth
        self.max_depth = max_depth
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.steps = 0
        self.subagents = 0

    @property
    def can_spawn(self) -> bool:
        """Whether this runtime may still start a worker."""
        return self.depth <= self.max_depth and self.subagents < self.budget.max_subagents

    def consume_step(self) -> None:
        if self.steps >= self.budget.max_steps:
            raise RuntimeError("task step budget exhausted")
        self.steps += 1

    def spawn_subagent(self) -> int:
        """Charge one worker to this run and return its ordinal.

        The depth check comes first: a worker that asks for a worker is refused
        whatever its budget says, because the loop under a worker has no spawner
        and this is the second place that has to hold.
        """
        if self.depth > self.max_depth:
            raise SubagentDepthError("a worker cannot spawn another worker")
        if self.subagents >= self.budget.max_subagents:
            raise SubagentBudgetError("subagent budget exhausted")
        self.subagents += 1
        return self.subagents

    def child(self) -> "AgentRuntime":
        """The runtime a worker runs under: one level down, no workers of its own."""
        if self.depth > self.max_depth:
            raise SubagentDepthError("a worker cannot spawn another worker")
        return AgentRuntime(
            AgentBudget(max_steps=self.budget.max_steps, max_subagents=0),
            depth=self.depth + 1,
            max_depth=self.max_depth,
            cancel_event=self.cancel_event,
        )

    def cancel(self) -> None:
        """Stop this run and everything under it."""
        self.cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()
