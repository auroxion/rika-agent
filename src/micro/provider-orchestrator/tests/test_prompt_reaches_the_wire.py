"""The current user message has to reach the wire, on every protocol.

The OpenAI-compatible and Anthropic builders used to append the current prompt
only when the request carried no history, so from the second message of a
conversation onward the model was sent the earlier turns and never the new
question. Nothing failed loudly: the run completed, the answer was just to the
wrong message. These tests pin the prompt into the wire for each protocol, and
keep the tool loop from getting a duplicate copy of it.
"""

from __future__ import annotations

import pytest

from provider_orchestrator.adapters import (
    _anthropic_tools_and_messages,
    _bedrock_history,
    _gemini_history,
    _openai_history,
    _openai_messages,
)
from provider_orchestrator.models import Capability, ProviderRequest

HISTORY = (
    {"role": "user", "content": "first question"},
    {"role": "assistant", "content": "first answer"},
)
PROMPT = "second question"


def _request(history=HISTORY, prompt: str = PROMPT) -> ProviderRequest:
    return ProviderRequest(
        "conversation-1",
        prompt,
        "idempotency-1",
        (Capability.CHAT,),
        None,
        None,
        {},
        history=history,
        system="You are Aira.",
    )


def _last_text(messages) -> str:
    """The text of the last wire message, in any of the three wire shapes."""
    message = messages[-1]
    if "parts" in message:  # Gemini contents
        return " ".join(part.get("text", "") for part in message["parts"] if isinstance(part, dict))
    content = message.get("content")
    if isinstance(content, str):
        return content
    return " ".join(block.get("text", "") for block in content or () if isinstance(block, dict))


@pytest.mark.parametrize(
    "builder",
    [_openai_messages, _openai_history, _gemini_history, _bedrock_history],
    ids=["openai-compatible", "openai-responses", "gemini", "bedrock"],
)
def test_the_new_message_reaches_the_wire_after_history(builder):
    messages = builder(_request())
    assert _last_text(messages).endswith(PROMPT), messages
    # History turns plus the new message, and a system message where the wire
    # carries one inline.
    assert len(messages) == 3 + (1 if messages[0]["role"] == "system" else 0), messages


def test_anthropic_carries_the_new_message_after_history():
    _tools, messages = _anthropic_tools_and_messages(_request())
    assert _last_text(messages) == PROMPT, messages
    assert len(messages) == 3, messages


def test_openai_does_not_repeat_the_prompt_mid_tool_loop():
    history = HISTORY + (
        {"role": "user", "content": PROMPT},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"call_id": "call_1", "name": "search", "arguments": "{}"}],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "result"},
    )
    messages = _openai_messages(_request(history=history))
    assert [message["role"] for message in messages][-2:] == ["tool", "user"] or messages[-1]["role"] == "tool"
    assert messages[-1]["role"] == "tool", messages
    assert sum(1 for message in messages if message.get("content") == PROMPT) == 1, messages


def test_anthropic_does_not_repeat_the_prompt_mid_tool_loop():
    history = HISTORY + (
        {"role": "user", "content": PROMPT},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"call_id": "call_1", "name": "search", "arguments": "{}"}],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "result"},
    )
    _tools, messages = _anthropic_tools_and_messages(_request(history=history))
    assert messages[-1]["role"] == "user", messages
    blocks = messages[-1]["content"]
    assert [block["type"] for block in blocks] == ["tool_result"], messages


def test_a_prompt_already_in_history_is_not_repeated():
    messages = _openai_messages(_request(history=HISTORY + ({"role": "user", "content": PROMPT},)))
    assert sum(1 for message in messages if message.get("content") == PROMPT) == 1, messages


def test_a_first_message_still_reaches_the_wire():
    for builder in (_openai_messages, _openai_history, _gemini_history, _bedrock_history):
        messages = builder(_request(history=()))
        assert _last_text(messages).endswith(PROMPT), messages
