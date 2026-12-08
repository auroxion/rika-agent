"""ConcreteAgent — function-calling ReAct loop with token-efficient context.

Token efficiency changes:
- Memories: pinned (always) + semantic retrieval (top-4 relevant) only.
  No more full JSON dump of all memories on every call.
- Skills: lazy-loaded via use_skill tool. Never injected into system prompt.
  Saves 100-400 tokens per call when skills exist.
- Runtime system message is built once per run, not per turn.
- Skill names listed in use_skill tool description so agent knows what exists.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional

from src.agents.agent_models import AgentSpec
from src.agents.base_agent import BaseAgent
from src.config import Config
from src.providers.base_provider import StructuredResponse, ToolCall
from src.providers.provider_pool import get_pool
from src.utils.logger import logger

MAX_TOOL_TURNS = 8
MAX_AGENT_DEPTH = 2


# ---------------------------------------------------------------------------
# Context builder — token-efficient
# ---------------------------------------------------------------------------

async def build_system_context(
    user_id: int,
    base_system_prompt: str,
    current_message: str,
    dep_outputs: Optional[Dict[str, str]] = None,
) -> str:
    """Build a token-efficient system message.

    Injects:
    - base_system_prompt (soul + tools + mandates)
    - pinned memories (max 5, always relevant)
    - semantically relevant memories (top 4 for this specific message)
    - skill names only (not skill content — lazy-loaded via use_skill tool)
    - dependency outputs from teammate agents (if any)

    Does NOT inject:
    - all memories as a JSON dump
    - all skills as a JSON dump
    - action logs (those belong in the watcher context, not here)
    """
    from src.db.chat_store import (
        get_pinned_memories,
        get_relevant_memories,
        list_skill_names,
    )

    parts = [base_system_prompt]

    # Pinned memories — always injected, zero retrieval cost
    pinned = await get_pinned_memories(user_id)
    if pinned:
        pinned_lines = "\n".join(f"  {k}: {v}" for k, v in pinned.items())
        parts.append(f"[PINNED CONTEXT]\n{pinned_lines}")

    # Semantically relevant memories — retrieved for this specific message
    if current_message:
        relevant = await get_relevant_memories(user_id, current_message, limit=4)
        # Remove any that were already in pinned
        relevant = {k: v for k, v in relevant.items() if k not in pinned}
        if relevant:
            rel_lines = "\n".join(f"  {k}: {v}" for k, v in relevant.items())
            parts.append(f"[RELEVANT MEMORY]\n{rel_lines}")

    # Skill names only — agent calls use_skill to load content
    skill_names = await list_skill_names(user_id)
    if skill_names:
        parts.append(
            f"[AVAILABLE SKILLS] (call use_skill to load any of these):\n"
            + ", ".join(skill_names)
        )

    # Teammate context (multi-agent runs)
    if dep_outputs:
        non_empty = {k: v for k, v in dep_outputs.items() if v and v != "N/A"}
        if non_empty:
            parts.append("[TEAMMATE CONTEXT]\n" + json.dumps(non_empty, indent=2))

    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Tool executor — delegates to src.core.tools.ToolExecutor
# ---------------------------------------------------------------------------

async def execute_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    user_id: int,
    depth: int = 0,
    system_prompt: str = "",
    bubble=None,
) -> str:
    """Thin shim — delegates to ToolExecutor in src.core.tools.

    Depth tracking for delegate_task recursion prevention is handled here
    by temporarily patching the max depth check before delegating.
    """
    from src.core.tools import ToolExecutor
    executor = ToolExecutor()
    executor._current_depth = depth          # used by delegate_task guard
    executor._current_system_prompt = system_prompt
    executor._bubble = bubble
    return await executor.execute(
        tool_name=tool_name,
        arguments=arguments,
        user_id=user_id,
        system_prompt=system_prompt,
        bubble=bubble,
    )


# ---------------------------------------------------------------------------
# Text-protocol fallback
# ---------------------------------------------------------------------------

def _parse_text_tool_call(text: str):
    match = re.search(
        r"TOOL:\s*([\w_]+)\s*\|?\s*QUERY:\s*(.*)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        return match.group(1).strip(), {"query": match.group(2).strip()}
    return None, None


# ---------------------------------------------------------------------------
# ConcreteAgent
# ---------------------------------------------------------------------------

class ConcreteAgent(BaseAgent):
    def __init__(self, spec: AgentSpec, bubble=None, depth: int = 0) -> None:
        self.spec = spec
        self.bubble = bubble
        self.depth = depth

    async def _get_tool_schemas(self, user_id: int):
        from src.db.chat_store import list_skill_names
        from src.tools.schemas import get_schemas_for_tools, SCHEMA_MAP

        if not self.spec.tools:
            return []
        # Core tools from spec
        base = list(self.spec.tools)
        # Always add memory tools + use_skill
        extras = ["save_memory", "get_memories", "save_skill", "use_skill"]
        # Only top-level agents may delegate; sub-agents cannot spawn more.
        if self.depth < MAX_AGENT_DEPTH - 1:
            extras.append("delegate_task")
        else:
            base = [t for t in base if t != "delegate_task"]
        all_tools = base + [e for e in extras if e not in base]

        schemas = get_schemas_for_tools(all_tools)

        # Inject skill names into use_skill description dynamically
        skill_names = await list_skill_names(user_id)
        for s in schemas:
            if s.name == "use_skill" and skill_names:
                s.description = s.description + f" Available: {', '.join(skill_names[:20])}"
        return schemas

    async def run(self, context: Dict[str, Any]) -> Dict[str, Any]:
        from src.agents.loop import LoopConfig, run_loop

        cfg = Config.get()
        user_id = int(context.get("user_id", 0))
        message = context.get("message", "")
        full_context = context.get("full_context", message)
        dep_outputs = {
            dep: context.get("results", {}).get(dep, {}).get("output", "N/A")
            for dep in self.spec.depends_on
        }

        # Build token-efficient system message ONCE per run
        base_prompt = self.spec.system_prompt or cfg.system_prompt
        sys_msg = await build_system_context(
            user_id=user_id,
            base_system_prompt=base_prompt,
            current_message=message,
            dep_outputs=dep_outputs if dep_outputs else None,
        )

        schemas = await self._get_tool_schemas(user_id) if self.spec.tools else []
        messages = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": f"Context: {full_context}\n\nTask: {message}"},
        ]
        send_files: List[Dict] = []

        async def execute(name: str, args: Dict[str, Any]) -> str:
            if self.bubble:
                self.bubble.update(self.spec.id, f"calling {name}...")
            result = await execute_tool(
                name, args, user_id,
                depth=self.depth, system_prompt=sys_msg, bubble=self.bubble,
            )
            if result.startswith("__SEND_FILE__:"):
                parts = result[len("__SEND_FILE__:"):].split(":", 1)
                send_files.append({"path": parts[0], "caption": parts[1] if len(parts) > 1 else ""})
                result = f"File queued: {parts[0]}"
            return result

        loop_cfg = LoopConfig(
            priorities=cfg.default_provider_priority or ["gemini", "groq", "openrouter"],
            model_for=lambda _name: cfg.default_model,
            max_turns=MAX_TOOL_TURNS,
            provider_timeout=30.0,
            max_retries=0,
            mode="text",
        )
        res = await run_loop(
            messages, user_id=user_id, pool=get_pool(), schemas=schemas,
            execute=execute, cfg=loop_cfg, text_tool_parser=_parse_text_tool_call,
        )
        if res.ended == "provider_failure":
            return {"id": self.spec.id, "output": f"Error: All providers failed. {res.last_error or ''}".strip(),
                    "send_files": send_files}
        tool_used = res.tool_log[-1]["tool"] if res.tool_log else None
        return {"id": self.spec.id, "output": res.text, "tool_used": tool_used, "send_files": send_files}


class AgentFactory:
    @staticmethod
    def create(spec: AgentSpec, bubble=None, depth: int = 0) -> BaseAgent:
        return ConcreteAgent(spec, bubble=bubble, depth=depth)
