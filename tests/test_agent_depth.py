from unittest.mock import AsyncMock, patch

from src.agents.agent_factory import MAX_AGENT_DEPTH, ConcreteAgent
from src.agents.agent_models import AgentSpec
from src.core.tools import ToolExecutor


async def test_delegate_refused_inside_sub_agent():
    ex = ToolExecutor()
    ex._current_depth = MAX_AGENT_DEPTH - 1
    out = await ex.execute("delegate_task", {"query": "x"}, user_id=1)
    assert out.startswith("Error: delegate_task is not available")


async def _names(depth):
    spec = AgentSpec(id="a", name="A", role="r", tools=["web_search", "delegate_task"])
    agent = ConcreteAgent(spec, depth=depth)
    with patch("src.db.chat_store.list_skill_names", AsyncMock(return_value=[])):
        schemas = await agent._get_tool_schemas(1)
    return {s.name for s in schemas}


async def test_top_level_agent_can_delegate():
    assert "delegate_task" in await _names(0)


async def test_sub_agent_cannot_delegate():
    assert "delegate_task" not in await _names(MAX_AGENT_DEPTH - 1)
