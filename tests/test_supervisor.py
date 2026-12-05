import asyncio

import pytest

from src.db import connection
from src.front.front_agent import FrontAgent
from src.front.outcomes import OutcomeStore
from src.front.supervisor import LimitError, Supervisor


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DB_PATH", str(tmp_path / "t.db"))
    return OutcomeStore()


async def test_worker_completes_and_notifies(store):
    seen = []

    async def notify(o):
        seen.append((o.status, o.result))

    sup = Supervisor(store=store, notifier=notify)

    async def run(ctx):
        return "42"

    o = await sup.submit(1, 10, "compute", run)
    await sup.wait(o.id)
    assert seen == [("done", "42")]
    assert (await store.get(o.id)).status == "done"


async def test_failure_is_recorded_not_raised(store):
    sup = Supervisor(store=store)

    async def run(ctx):
        raise RuntimeError("boom")

    o = await sup.submit(1, 10, "x", run)
    await sup.wait(o.id)
    got = await store.get(o.id)
    assert got.status == "failed" and "boom" in got.error


async def test_second_task_queues_behind_first(store):
    sup = Supervisor(store=store, max_concurrent_per_user=1)
    gate = asyncio.Event()
    order = []

    async def first(ctx):
        order.append("a-start")
        await gate.wait()
        order.append("a-end")

    async def second(ctx):
        order.append("b")

    a = await sup.submit(1, 10, "a", first)
    await asyncio.sleep(0.05)
    b = await sup.submit(1, 10, "b", second)
    await asyncio.sleep(0.05)
    assert sup.queued_ahead(1) == 1 and order == ["a-start"]
    gate.set()
    await sup.wait(a.id)
    await sup.wait(b.id)
    assert order == ["a-start", "a-end", "b"]


async def test_depth_and_fanout_limits(store):
    sup = Supervisor(store=store, max_depth=2, max_children=2)
    results = {}
    hold = asyncio.Event()

    async def grandchild(ctx):
        await hold.wait()

    async def child(ctx):
        try:
            await ctx.spawn("gc", grandchild)
        except LimitError as e:
            results["depth"] = str(e)
        await hold.wait()

    async def root(ctx):
        await ctx.spawn("c1", child)
        await ctx.spawn("c2", child)
        try:
            await ctx.spawn("c3", child)
        except LimitError as e:
            results["fanout"] = str(e)
        await hold.wait()

    r = await sup.submit(1, 10, "root", root)
    await asyncio.sleep(0.1)
    assert "depth" in results["depth"] and "children" in results["fanout"]
    hold.set()
    await sup.wait(r.id)


async def test_cancel_kills_the_whole_tree(store):
    sup = Supervisor(store=store)
    cancelled = []

    async def child(ctx):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append("child")
            raise

    async def root(ctx):
        await ctx.spawn("c", child)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append("root")
            raise

    r = await sup.submit(1, 10, "root", root)
    await asyncio.sleep(0.1)
    assert sup.cancel(r.id) == 2
    await sup.wait(r.id)
    await asyncio.sleep(0.05)
    assert set(cancelled) == {"root", "child"}
    assert (await store.get(r.id)).status == "cancelled"


async def test_stall_detection(store):
    sup = Supervisor(store=store, stall_seconds=0.05)
    gate = asyncio.Event()

    async def run(ctx):
        await gate.wait()

    o = await sup.submit(1, 10, "slow", run)
    await asyncio.sleep(0.15)
    assert [x.id for x in sup.stalled()] == [o.id]
    gate.set()
    await sup.wait(o.id)


async def test_restart_marks_open_work_interrupted_and_reports(store):
    o = await store.create(1, 10, "check my disk")
    await store.set_status(o.id, "running")
    sent = []

    async def send(chat, text):
        sent.append((chat, text))

    fa = FrontAgent(Supervisor(store=store), send, lambda u, t: asyncio.sleep(0, False))
    assert await fa.report_interrupted() == 1
    assert (await store.get(o.id)).status == "interrupted"
    assert "interrupted" in sent[0][1] and sent[0][0] == 10


async def test_front_agent_routing(store):
    sent, direct = [], []

    async def send(chat, text):
        sent.append(text)

    async def complex_(uid, t):
        return "disk" in t

    sup = Supervisor(store=store, notifier=None)
    fa = FrontAgent(sup, send, complex_)

    async def direct_reply():
        direct.append(1)

    def make_runner():
        async def run(ctx):
            return "disk is fine"
        return run

    assert await fa.handle(1, 10, "hello there", direct_reply, make_runner) == "direct"
    assert direct == [1] and sent == []
    assert await fa.handle(1, 10, "check my disk", direct_reply, make_runner) == "worker"
    assert sent[-1].startswith("On it")
    assert await fa.handle(1, 10, "status", direct_reply, make_runner) == "status"
    await asyncio.sleep(0.1)
    assert await fa.handle(1, 10, "stop", direct_reply, make_runner) == "stop"


async def test_two_workers_run_in_parallel_when_allowed(store):
    sup = Supervisor(store=store, max_concurrent_per_user=2)
    started = []
    gate = asyncio.Event()

    async def run(ctx):
        started.append(ctx.outcome.goal)
        await gate.wait()

    a = await sup.submit(1, 10, "a", run)
    b = await sup.submit(1, 10, "b", run)
    await asyncio.sleep(0.1)
    assert sorted(started) == ["a", "b"]
    gate.set()
    await sup.wait(a.id)
    await sup.wait(b.id)


async def test_finished_worker_result_arrives_as_a_new_message(store):
    sent = []

    async def send(chat, text):
        sent.append((chat, text))

    sup = Supervisor(store=store)
    fa = FrontAgent(sup, send, lambda u, t: asyncio.sleep(0, True))
    sup.notifier = fa.deliver

    async def run(ctx):
        return "line one\n" + "x" * 50

    o = await sup.submit(1, 10, "go", run)
    await sup.wait(o.id)
    assert sent == [(10, "line one\n" + "x" * 50)]


async def test_failed_and_cancelled_workers_are_reported(store):
    sent = []

    async def send(chat, text):
        sent.append(text)

    sup = Supervisor(store=store)
    fa = FrontAgent(sup, send, lambda u, t: asyncio.sleep(0, True))
    sup.notifier = fa.deliver

    async def bad(ctx):
        raise RuntimeError("disk on fire")

    async def slow(ctx):
        await asyncio.sleep(30)

    b = await sup.submit(1, 10, "bad", bad)
    await sup.wait(b.id)
    s_ = await sup.submit(1, 10, "slow", slow)
    await asyncio.sleep(0.05)
    sup.cancel(s_.id)
    await sup.wait(s_.id)
    assert "failed: disk on fire" in sent[0]
    assert "cancelled" in sent[1]
