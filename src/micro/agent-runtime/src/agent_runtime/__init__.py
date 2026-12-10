from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class AgentBudget:
    max_steps: int
    max_subagents: int
    def __post_init__(self) -> None:
        if self.max_steps < 1 or self.max_subagents < 0:
            raise ValueError("budget limits must be non-negative and include one step")

class AgentRuntime:
    def __init__(self, budget: AgentBudget) -> None:
        self.budget = budget
        self.steps = 0
        self.subagents = 0
    def consume_step(self) -> None:
        if self.steps >= self.budget.max_steps:
            raise RuntimeError("task step budget exhausted")
        self.steps += 1
    def spawn_subagent(self) -> int:
        if self.subagents >= self.budget.max_subagents:
            raise RuntimeError("subagent budget exhausted")
        self.subagents += 1
        return self.subagents
