import asyncio

from src.core.tools import ToolExecutor
from src.tools.schemas import SCHEMA_MAP


def test_schema_matches_executor_arguments():
    props = SCHEMA_MAP["watch_task_logs"].parameters["properties"]
    assert set(props) == {"file_path", "timeout"}


async def test_watch_is_not_cut_off_by_the_short_global_timeout():
    seen = {}

    async def fake_watch(path, timeout):
        seen["timeout"] = timeout
        await asyncio.sleep(0.2)
        return {"log_content": "ok"}

    ex = ToolExecutor()
    ex.registry = {"watch_task_logs": fake_watch}
    ex.tool_timeout = 0.05
    out = await ex.execute("watch_task_logs", {"file_path": "/x", "timeout": 20}, user_id=1)
    assert "timed out" not in out
    assert seen["timeout"] == "20"
