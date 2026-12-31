"""Budgets for one agent run and the workers it may spawn.

A budget is the only thing standing between a model that keeps calling tools and
a provider bill, so the limits are values with validation rather than advice:
``max_steps`` is what the loop already enforced, and ``max_subagents`` is the
one the store has carried in ``conversation_tasks`` without a reader.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AgentBudget:
    """How much one run may spend, in steps and in workers."""

    max_steps: int
    max_subagents: int

    def __post_init__(self) -> None:
        if isinstance(self.max_steps, bool) or not isinstance(self.max_steps, int) or self.max_steps < 1:
            raise ValueError("budget limits must be non-negative and include one step")
        if isinstance(self.max_subagents, bool) or not isinstance(self.max_subagents, int) or self.max_subagents < 0:
            raise ValueError("budget limits must be non-negative and include one step")


#: A worker is one level of delegation, never a tree: the loop under a worker is
#: built without a spawner, and this is the number the coordinator checks before
#: it builds one.
MAX_SUBAGENT_DEPTH = 1

#: What a run gets when the caller passes no budget of its own. Small enough
#: that a loop which ignores its stop conditions cannot run all afternoon.
DEFAULT_WORKER_STEPS = 8
DEFAULT_WORKER_DEADLINE_SECONDS = 600.0
