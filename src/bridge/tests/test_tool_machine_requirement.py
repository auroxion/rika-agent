"""A tool that declares no machine requirement must run without one.

The agent executor used to demand a sandbox for every tool, so memory_save and
the host file tools could not run on a machine where a container engine would not
start, even though neither touches the sandbox. These tests pin the declaration
and both halves of the behaviour: a local tool runs with no engine at all, and a
tool that needs a machine still refuses without one.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest
from uuid import uuid4

# The bridge is a module in src/bridge, not an installed package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The bridge opens its store at import time, and the sandbox socket must point at
# something that does not exist: this file is about running with no engine.
_DATA_DIR = tempfile.mkdtemp(prefix="aira-tool-req-")
os.environ["AIRA_DATA_DIR"] = _DATA_DIR
os.environ["AIRA_SANDBOX_SOCKET"] = os.path.join(_DATA_DIR, "no-engine.sock")

import aira_backend as bridge  # noqa: E402


def _executor(chat_id: str):
    return bridge._lazy_agent_tool_executor(
        chat_id=chat_id,
        block_queue=None,
        block_loop=None,
        cancel_event=None,
    )


def test_every_tool_resolves_a_machine_requirement():
    for tool in bridge._AGENT_TOOLS:
        assert isinstance(bridge._tool_needs_machine(tool.name), bool)


def test_local_tools_declare_no_machine():
    for name in (
        "memory_save",
        "memory_search",
        "host_read_file",
        "host_write_file",
        "host_list_dir",
        "host_run_command",
        "fetch_url",
        "web_search",
        "mcp_tool_execute",
        "skill_list",
        "skill_read",
        "search_docs",
    ):
        assert bridge._tool_needs_machine(name) is False, name


def test_machine_tools_still_declare_one():
    for name in ("shell", "read_file", "write_file", "gui_click", "gui_key", "gui_observe",
                 "browser", "run_dev_server"):
        assert bridge._tool_needs_machine(name) is True, name


def test_an_unknown_tool_needs_a_machine():
    # The safe direction: a tool nobody declared does not get to skip isolation.
    assert bridge._tool_needs_machine("a-tool-that-does-not-exist") is True


def test_a_local_tool_runs_with_no_engine():
    conversation = bridge.runtime.store.create_conversation(f"chat-{uuid4().hex}", "Tool requirement")
    run = _executor(conversation.conversation_id)
    result = run("memory_search", {"query": "anything at all"})
    assert isinstance(result, str)
    assert "sandbox" not in result.lower()


def test_a_tool_that_needs_a_machine_refuses_without_one():
    conversation = bridge.runtime.store.create_conversation(f"chat-{uuid4().hex}", "Tool requirement")
    run = _executor(conversation.conversation_id)
    with pytest.raises(bridge.ToolExecutionError) as failure:
        run("shell", {"command": "echo hello"})
    assert "sandbox" in str(failure.value).lower()

def test_every_tool_error_code_the_bridge_uses_exists() -> None:
    """A misspelled member is an AttributeError inside the error path itself.

    The bridge raised ``ToolErrorCode.EXECUTION_FAILED``, which the enum does not
    have, so a tool that failed was reported to the model as
    "AttributeError: type object 'ToolErrorCode' has no attribute ..." instead of
    the real reason. Reading the members from the enum catches a rename too.
    """
    import re

    from agent_loop import ToolErrorCode

    source = (Path(__file__).resolve().parents[1] / "aira_backend.py").read_text()
    referenced = set(re.findall(r"ToolErrorCode\.([A-Z_]+)", source))
    assert referenced, "no ToolErrorCode member is referenced; this check would pass for nothing"
    missing = sorted(name for name in referenced if not hasattr(ToolErrorCode, name))
    assert not missing, f"the bridge uses ToolErrorCode members that do not exist: {missing}"
