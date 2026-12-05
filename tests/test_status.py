import asyncio

from src.agents.loop import LoopConfig, run_loop
from src.front import status
from src.front.outcomes import Outcome, summarize
from src.providers.base_provider import StructuredResponse, ToolCall


def test_status_tracks_phase_tool_and_subagents():
    st = status.WorkerStatus("w1")
    st.update("Thinking", "turn 3")
    st.update("Tool", "running web_search")
    st.update("sub1", "calling curl...")
    line = status.detail_for("w1")
    assert "turn 3" in line and "running web_search" in line and "1 sub-agent" in line
    assert status.all_lines()[0].startswith("[w1]")
    st.close()
    assert status.detail_for("w1") == ""


def test_summarize_adds_live_detail_for_open_work_only():
    st = status.WorkerStatus("w2")
    st.update("Tool", "running run_shell_command")
    open_o = Outcome(id="w2", user_id=1, chat_id=1, goal="check disk", status="running")
    done_o = Outcome(id="w3", user_id=1, chat_id=1, goal="old", status="done")
    out = summarize([open_o, done_o], status.detail_for)
    lines = out.splitlines()
    assert "running run_shell_command" in lines[0] and "|" not in lines[1]
    st.close()


async def test_loop_feeds_status():
    class Pool:
        n = 0

        async def request_with_key_structured(self, *a):
            self.n += 1
            if self.n == 1:
                return StructuredResponse(tool_calls=[ToolCall("echo", {}, "c1")])
            return StructuredResponse(content="done")

    st = status.WorkerStatus("w4")
    seen = []

    async def execute(name, args):
        seen.append(status.detail_for("w4"))
        return "r"

    cfg = LoopConfig(priorities=["p"], model_for=lambda n: "m", mode="text", max_retries=0)
    await run_loop([], user_id=1, pool=Pool(), schemas=[], execute=execute, cfg=cfg, on_status=st.update)
    assert "running echo" in seen[0] and "turn 1" in seen[0]
    st.close()
