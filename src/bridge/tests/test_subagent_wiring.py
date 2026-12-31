"""Workers in the bridge: offered only when there is one behind the tool.

The agent-runtime and agent-loop suites prove the delegation itself. This file
holds the bridge's half: the tool is advertised under the setting that turns it
on, a worker's tool list cannot contain the tool that starts workers, the
budgets read back clamped, and a spawn leaves a task row that carries the
``max_subagents`` value the run was held to.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_DATA_DIR = tempfile.mkdtemp(prefix="aira-subagent-wiring-")
os.environ["AIRA_DATA_DIR"] = _DATA_DIR
os.environ["AIRA_SANDBOX_SOCKET"] = os.path.join(_DATA_DIR, "no-engine.sock")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aira_backend as bridge  # noqa: E402


def _spec(name: str):
    return next(tool for tool in bridge._AGENT_TOOLS if tool.name == name)


def _set(**values) -> None:
    bridge.runtime.settings.save(values)


def test_the_spawn_tool_is_declared_like_every_other_tool() -> None:
    assert bridge.SPAWN_WORKER_TOOL in {tool.name for tool in bridge._AGENT_TOOLS}
    metadata = bridge._AGENT_TOOL_METADATA[bridge.SPAWN_WORKER_TOOL]
    assert metadata.category == "worker"
    assert metadata.needs_machine is False
    assert metadata.mutates is True


def test_the_spawn_tool_is_offered_only_when_workers_are_on() -> None:
    spec = _spec(bridge.SPAWN_WORKER_TOOL)

    _set(**{"agent.subagents_enabled": False})
    assert bridge._tool_may_be_offered(spec, vision_capable=False) is False

    _set(**{"agent.subagents_enabled": True})
    try:
        assert bridge._tool_may_be_offered(spec, vision_capable=False) is True
    finally:
        _set(**{"agent.subagents_enabled": False})


def test_no_coordinator_is_built_when_workers_are_off() -> None:
    _set(**{"agent.subagents_enabled": False})

    class Chat:
        chat_id = "chat-off"

    coordinator = bridge._subagent_coordinator(
        Chat(), block_queue=None, block_loop=None, cancel_event=None, system=None
    )

    assert coordinator is None


def test_a_worker_is_never_given_the_spawn_tool_or_a_tool_that_asks_the_user() -> None:
    names = {tool.name for tool in bridge._worker_tool_specs("chat-tools")}

    assert bridge.SPAWN_WORKER_TOOL not in names
    assert "ask_user" not in names
    for tool in bridge._AGENT_TOOLS:
        metadata = bridge._AGENT_TOOL_METADATA.get(tool.name)
        if metadata is not None and metadata.approval == "ask":
            assert tool.name not in names
    # A tool that needs no sandbox and no approval is still there, so the worker
    # is not left with nothing to work with.
    assert "web_search" in names


def test_worker_budgets_are_read_back_clamped() -> None:
    """The saved settings are validated; a hand-edited store is not.

    The console refuses a value outside the declared bounds, so this writes
    straight to the store to check the second line of defence: the loop is never
    handed a budget outside what it honours.
    """
    bridge.runtime.store.set_setting("agent.max_subagents", 999)
    bridge.runtime.store.set_setting("agent.subagent_max_steps", 0)
    try:
        assert bridge._subagent_limits() == (16, 1)
    finally:
        bridge.runtime.store.set_setting("agent.max_subagents", 4)
        bridge.runtime.store.set_setting("agent.subagent_max_steps", 8)

    assert bridge._subagent_limits() == (4, 8)


def test_the_settings_console_refuses_a_budget_outside_its_bounds() -> None:
    from resilience_kit import AiraError

    for values in (
        {"agent.max_subagents": 999},
        {"agent.subagent_max_steps": 0},
        {"agent.subagents_enabled": "yes"},
        {"memory.semantic_recall_enabled": "yes"},
    ):
        try:
            _set(**values)
        except AiraError:
            continue
        raise AssertionError(f"{values} should have been refused")


def test_a_spawn_leaves_a_task_row_carrying_its_budget() -> None:
    chat_id = f"chat-{uuid4().hex[:8]}"
    run_id = uuid4().hex
    bridge.runtime.store.create_conversation(chat_id, "worker row test")
    bridge.runtime.store.create_or_get_run(run_id, chat_id, f"agent-{run_id}", status="running")
    _set(**{"agent.max_subagents": 3, "agent.subagent_max_steps": 6})

    class Chat:
        pass

    chat = Chat()
    chat.chat_id = chat_id
    chat.run_id = run_id

    bridge._persist_worker_task(
        chat, {"worker_id": "worker-1", "title": "look up the total", "steps": 2}, state="completed"
    )

    row = bridge.runtime.store.get_conversation_task(f"{run_id}-worker-1")
    assert row is not None
    assert row.state == "completed"
    assert row.step_count == 2
    assert row.max_subagents == 3
    assert row.max_steps == 6
    assert row.title == "look up the total"


def test_the_worker_step_count_cannot_exceed_its_own_budget() -> None:
    chat_id = f"chat-{uuid4().hex[:8]}"
    run_id = uuid4().hex
    bridge.runtime.store.create_conversation(chat_id, "worker clamp test")
    bridge.runtime.store.create_or_get_run(run_id, chat_id, f"agent-{run_id}", status="running")
    _set(**{"agent.subagent_max_steps": 5})

    class Chat:
        pass

    chat = Chat()
    chat.chat_id = chat_id
    chat.run_id = run_id

    bridge._persist_worker_task(chat, {"worker_id": "worker-9", "steps": 40}, state="completed")

    row = bridge.runtime.store.get_conversation_task(f"{run_id}-worker-9")
    assert row is not None
    assert row.step_count == 5


def test_a_spawn_frame_reaches_the_window_with_the_worker_identified() -> None:
    """The UI needs to name a worker and say what it is doing; both ride the frame."""
    from datetime import UTC, datetime

    from activity_journal import ActivityKind, ActivityStatus, RunActivityEvent

    event = RunActivityEvent(
        event_id="event-1",
        run_id="run-1",
        chat_id="chat-1",
        sequence=1,
        occurred_at=datetime.now(UTC),
        kind=ActivityKind.SUBAGENT_SPAWNED,
        status=ActivityStatus.RUNNING,
        display_summary="Worker worker-1: look up the total",
        payload={"worker_id": "worker-1", "title": "look up the total", "depth": 2, "max_steps": 8},
    )

    frame = bridge._event_frame(event)

    assert frame["type"] == "subagent_spawned"
    assert frame["worker_id"] == "worker-1"
    assert frame["title"] == "look up the total"
    assert frame["depth"] == 2


def test_semantic_recall_has_no_embedder_until_a_model_is_named() -> None:
    _set(**{"memory.semantic_recall_enabled": False})
    assert bridge.runtime.memory_embedder() is None

    _set(**{"memory.semantic_recall_enabled": True, "memory.embedding_provider_id": "", "memory.embedding_model": ""})
    try:
        assert bridge.runtime.memory_embedder() is None
    finally:
        _set(**{"memory.semantic_recall_enabled": False})


def test_workers_are_on_by_default() -> None:
    """The recorded architecture has workers as the normal case, not an option."""
    from settings_console.service import _DEFINITIONS

    definition = next(item for item in _DEFINITIONS if item.key == "agent.subagents_enabled")
    assert definition.default is True
