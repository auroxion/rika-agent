"""Run budgets and one level of worker delegation for the Aira agent loop.

``AgentRuntime`` and ``AgentBudget`` were defined here and imported by nothing,
while the store carried a ``max_subagents`` column with no reader. The pieces
now have callers: the agent loop asks a ``SubagentCoordinator`` to run a worker
when the model calls the spawn tool, and the coordinator charges each worker to
the run's budget before it builds one.
"""

from .budget import (
    DEFAULT_WORKER_DEADLINE_SECONDS,
    DEFAULT_WORKER_STEPS,
    MAX_SUBAGENT_DEPTH,
    AgentBudget,
)
from .coordinator import (
    SPAWN_WORKER_TOOL,
    WORKER_FORBIDDEN_TOOLS,
    SubagentCoordinator,
    WorkerOutcome,
    WorkerSpec,
)
from .runtime import (
    AgentRuntime,
    SubagentBudgetError,
    SubagentDepthError,
    SubagentError,
)

__all__ = [
    "DEFAULT_WORKER_DEADLINE_SECONDS",
    "DEFAULT_WORKER_STEPS",
    "MAX_SUBAGENT_DEPTH",
    "SPAWN_WORKER_TOOL",
    "WORKER_FORBIDDEN_TOOLS",
    "AgentBudget",
    "AgentRuntime",
    "SubagentBudgetError",
    "SubagentCoordinator",
    "SubagentDepthError",
    "SubagentError",
    "WorkerOutcome",
    "WorkerSpec",
]
