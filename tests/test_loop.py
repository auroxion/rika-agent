import asyncio

import pytest

from src.agents.loop import END_MARKER, LoopConfig, run_loop
from src.providers.base_provider import StructuredResponse, ToolCall


class FakePool:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    async def request_with_key_structured(self, user_id, provider, payload, schemas):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def cfg(**kw):
    base = dict(priorities=["p1"], model_for=lambda n: "m", max_retries=0, retry_delay=0)
    base.update(kw)
    return LoopConfig(**base)


def tool(name, args=None, cid="c1"):
    return StructuredResponse(tool_calls=[ToolCall(name=name, arguments=args or {}, call_id=cid)])


async def test_tool_then_end_thinking():
    pool = FakePool([tool("echo", {"x": 1}), tool("end_thinking", {"message": "hi"}, "c2")])
    ran = []

    async def execute(name, args):
        ran.append(name)
        return "r" if name == "echo" else END_MARKER + args["message"]

    h = [{"role": "user", "content": "go"}]
    res = await run_loop(h, user_id=1, pool=pool, schemas=[], execute=execute, cfg=cfg())
    assert res.ended == "end_thinking" and res.text == "hi" and ran == ["echo", "end_thinking"]
    assert [m["role"] for m in h] == ["user", "assistant", "tool", "assistant", "tool"]
    assert res.tool_log == [{"turn": 0, "tool": "echo", "output": "r"}]


async def test_plain_text_is_corrected_in_end_thinking_mode():
    pool = FakePool([StructuredResponse(content="oops"), tool("end_thinking", {"message": "ok"})])

    async def execute(name, args):
        return END_MARKER + args["message"]

    h = [{"role": "user", "content": "go"}]
    res = await run_loop(h, user_id=1, pool=pool, schemas=[], execute=execute, cfg=cfg())
    assert res.text == "ok"
    assert any("without a tool call" in m["content"] for m in h if m["role"] == "user")


async def test_text_mode_returns_plain_answer():
    pool = FakePool([StructuredResponse(content=" done ")])
    res = await run_loop([], user_id=1, pool=pool, schemas=[], execute=None, cfg=cfg(mode="text"))
    assert res.text == "done" and res.ended == "text"


async def test_falls_through_to_second_provider():
    class P(FakePool):
        async def request_with_key_structured(self, user_id, provider, payload, schemas):
            if provider == "p1":
                raise RuntimeError("429 quota")
            return StructuredResponse(content="from p2")

    res = await run_loop([], user_id=1, pool=P([]), schemas=[], execute=None,
                         cfg=cfg(priorities=["p1", "p2"], mode="text"))
    assert res.text == "from p2"


async def test_provider_failure_asks_caller_then_gives_up():
    pool = FakePool([RuntimeError("401 unauthorized")] * 5)
    asked = []

    async def on_fail(n, err):
        asked.append(n)
        return True

    res = await run_loop([], user_id=1, pool=pool, schemas=[], execute=None, cfg=cfg(mode="text"),
                         on_provider_failure=on_fail)
    assert res.ended == "provider_failure" and asked == [1, 2]


async def test_no_retry_callback_means_fail_fast():
    pool = FakePool([RuntimeError("boom")])
    res = await run_loop([], user_id=1, pool=pool, schemas=[], execute=None, cfg=cfg(mode="text"))
    assert res.ended == "provider_failure" and pool.calls == 1


async def test_max_turns_stops_a_runaway_loop():
    pool = FakePool([tool("echo", cid=f"c{i}") for i in range(10)])

    async def execute(name, args):
        return "r"

    res = await run_loop([], user_id=1, pool=pool, schemas=[], execute=execute, cfg=cfg(max_turns=3))
    assert res.ended == "max_turns" and pool.calls == 3


async def test_cancellation_propagates():
    class Slow(FakePool):
        async def request_with_key_structured(self, *a):
            await asyncio.sleep(30)

    t = asyncio.create_task(run_loop([], user_id=1, pool=Slow([]), schemas=[], execute=None, cfg=cfg()))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
