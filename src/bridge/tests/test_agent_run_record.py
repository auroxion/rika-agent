"""A chat run cannot be completed before it has been recorded.

An agent run generated a run id, did the work, and only then wrote
``update_run_status(chat.run_id, "completed")``. No run row existed, the store
raised "run does not exist", and the frame carrying the answer was never sent:
the window sat waiting after every agentic turn while the answer was already in
the store. Nothing failed loudly, because the handler for a failed socket
operation was itself broken.

So the rule is checked where it is written. Every function that marks a chat run
complete has to create that run first, in the same function, and this test fails
if a future edit drops the creation step or adds a second completion path
without one.
"""

from __future__ import annotations

import ast
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1] / "aira_backend.py"
COMPLETION = "update_run_status(chat.run_id"
CREATION = "create_or_get_run(chat.run_id"


def _functions_that_complete_a_run() -> list[tuple[str, str]]:
    """Every function in the bridge that marks a chat run complete, with its source."""
    source = BRIDGE.read_text()
    tree = ast.parse(source)
    lines = source.splitlines()
    found: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        segment = "\n".join(lines[node.lineno - 1 : node.end_lineno or node.lineno])
        if COMPLETION in segment:
            found.append((node.name, segment))
    return found


def test_the_bridge_still_completes_a_chat_run_somewhere() -> None:
    # Without this, a rename would make the rule below pass by finding nothing.
    assert _functions_that_complete_a_run(), "no function completes a chat run; the rule below is not being checked"


def test_every_function_that_completes_a_run_creates_it_first() -> None:
    for name, segment in _functions_that_complete_a_run():
        assert CREATION in segment, (
            f"{name} marks the run complete without creating it first. "
            "update_run_status raises 'run does not exist', and the answer never reaches the window."
        )


def test_the_run_is_created_before_the_completion_write() -> None:
    for name, segment in _functions_that_complete_a_run():
        assert segment.index(CREATION) < segment.index(COMPLETION), (
            f"{name} creates the run only after it has already tried to complete it"
        )


def test_a_failed_run_is_marked_failed() -> None:
    for name, segment in _functions_that_complete_a_run():
        assert 'update_run_status(chat.run_id, "failed")' in segment, (
            f"{name} leaves a failed run recorded as running"
        )
