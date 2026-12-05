import json

from src.bot.app import build_turn_messages
from src.providers.base_provider import ToolCall


def test_single_assistant_message_with_all_calls():
    calls = [
        (ToolCall(name="a", arguments={"x": 1}, call_id="c1"), {"x": 1}, "r1"),
        (ToolCall(name="b", arguments={}, call_id="c2"), {}, "r2"),
    ]
    msgs = build_turn_messages(calls)
    assert [m["role"] for m in msgs] == ["assistant", "tool", "tool"]
    ids = [c["id"] for c in msgs[0]["tool_calls"]]
    assert ids == ["c1", "c2"]
    assert [m["tool_call_id"] for m in msgs[1:]] == ids
    assert json.loads(msgs[0]["tool_calls"][0]["function"]["arguments"]) == {"x": 1}


def test_empty_turn_adds_nothing():
    assert build_turn_messages([]) == []
