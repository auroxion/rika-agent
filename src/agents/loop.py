"""The one tool-calling loop. Front-agent workers and sub-agents both run it.

It knows nothing about Telegram. The caller supplies:
  * execute(name, args) -> str      runs one tool
  * on_status(phase, detail)        optional, for live status
  * on_provider_failure(n, error)   optional, return True to retry the turn
Cancellation is plain asyncio cancellation: cancel the task that runs the loop.

Two ways to finish:
  * mode="end_thinking": the model must call end_thinking(message=...). Plain text
    is bounced back with a correction (used by workers).
  * mode="text": a reply with no tool call is the final answer (used by sub-agents).
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from src.utils.logger import logger

END_MARKER = "__END_THINKING__:"

CORRECTION_WARNING = (
    "[SYSTEM - DO NOT REPEAT THIS TO THE USER]\n"
    "You produced text output without a tool call. This is not allowed.\n"
    "You MUST respond with a tool call. Either:\n"
    '  1. end_thinking(message="...") to deliver your final answer\n'
    "  2. Any other tool to continue processing\n\n"
    "Your unsent text (copy into end_thinking if it is your final answer):\n"
)


def is_fatal_provider_error(err: str) -> bool:
    """Errors that should skip to the next provider at once instead of retrying."""
    e = (err or "").lower()
    return any(s in e for s in (
        "429", "quota", "exhausted", "rate limit", "401", "unauthorized",
        "invalid api key", "tool_use_failed",
    ))


def build_turn_messages(turn_calls: list) -> list:
    """One assistant message with all tool calls, then one tool message per call."""
    if not turn_calls:
        return []
    assistant = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": tc.call_id, "type": "function",
             "function": {"name": tc.name, "arguments": json.dumps(args)}}
            for tc, args, _ in turn_calls
        ],
    }
    tools = [{"role": "tool", "content": result, "tool_call_id": tc.call_id}
             for tc, _, result in turn_calls]
    return [assistant, *tools]


@dataclass
class LoopConfig:
    priorities: List[str]
    model_for: Callable[[str], str]
    max_turns: int = 20
    provider_timeout: float = 60.0
    max_retries: int = 2
    retry_delay: float = 2.0
    mode: str = "end_thinking"
    max_no_tool_corrections: int = 3
    max_same_turn_failures: int = 3


@dataclass
class LoopResult:
    text: str
    ended: str                      # end_thinking | text | max_turns | provider_failure
    turns: int = 0
    last_error: Optional[str] = None
    tool_log: List[Dict[str, Any]] = field(default_factory=list)


Execute = Callable[[str, Dict[str, Any]], Awaitable[str]]
Status = Callable[[str, str], None]
OnFailure = Callable[[int, Optional[str]], Awaitable[bool]]


async def _ask_providers(pool, user_id, history, schemas, cfg: LoopConfig):
    """Try each provider in order with retries. Returns (response|None, last_error)."""
    last_error = None
    for p_name in cfg.priorities:
        payload = {"model": cfg.model_for(p_name), "messages": history}
        for attempt in range(cfg.max_retries + 1):
            try:
                resp = await asyncio.wait_for(
                    pool.request_with_key_structured(user_id, p_name, payload, schemas),
                    timeout=cfg.provider_timeout,
                )
                if resp.has_tool_calls or resp.content:
                    return resp, None
                last_error = f"{p_name} returned an empty response"
                break
            except asyncio.TimeoutError:
                last_error = f"Provider {p_name} timed out"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_error = str(exc)
                if is_fatal_provider_error(last_error):
                    logger.warning("loop_provider_failed", provider=p_name, error=last_error)
                    break
            if attempt < cfg.max_retries:
                await asyncio.sleep(cfg.retry_delay * (2 ** attempt))
    return None, last_error


async def run_loop(
    history: List[Dict[str, Any]],
    *,
    user_id: int,
    pool,
    schemas: list,
    execute: Execute,
    cfg: LoopConfig,
    on_status: Optional[Status] = None,
    on_provider_failure: Optional[OnFailure] = None,
    text_tool_parser: Optional[Callable[[str], tuple]] = None,
) -> LoopResult:
    status = on_status or (lambda phase, detail: None)
    log: List[Dict[str, Any]] = []
    turn = 0
    no_tool = 0
    same_turn_failures = 0
    pending: Optional[str] = None
    last_resp = None

    while turn < cfg.max_turns:
        status("Thinking", f"turn {turn + 1}")
        resp, last_error = await _ask_providers(pool, user_id, history, schemas, cfg)

        if resp is None:
            same_turn_failures += 1
            if same_turn_failures >= cfg.max_same_turn_failures:
                return LoopResult(pending or "", "provider_failure", turn, last_error, log)
            retry = await on_provider_failure(same_turn_failures, last_error) if on_provider_failure else False
            if not retry:
                return LoopResult(pending or "", "provider_failure", turn, last_error, log)
            continue
        last_resp = resp

        if resp.has_tool_calls:
            calls: list = []
            final: Optional[str] = None
            for tc in resp.tool_calls:
                status("Tool", f"running {tc.name}")
                result = await execute(tc.name, tc.arguments)
                if result.startswith(END_MARKER):
                    final = result[len(END_MARKER):]
                    calls.append((tc, tc.arguments, "[end_thinking acknowledged]"))
                    break
                calls.append((tc, tc.arguments, result))
                log.append({"turn": turn, "tool": tc.name, "output": result})
            history.extend(build_turn_messages(calls))
            if final is not None:
                return LoopResult(final, "end_thinking", turn + 1, None, log)
            turn += 1
            same_turn_failures = 0
            pending = None
            continue

        content = (resp.content or "").strip()

        if text_tool_parser and schemas:
            t_name, t_args = text_tool_parser(content)
            if t_name:
                status("Tool", f"using {t_name}")
                result = await execute(t_name, t_args or {})
                log.append({"turn": turn, "tool": t_name, "output": result})
                history.append({"role": "assistant", "content": content})
                history.append({"role": "user", "content": f"Result:\n{result}\n\nContinue."})
                turn += 1
                continue

        if cfg.mode == "text":
            return LoopResult(content, "text", turn + 1, None, log)

        # end_thinking mode: plain text is not allowed. Bounce it back.
        no_tool += 1
        if no_tool > cfg.max_no_tool_corrections:
            return LoopResult(content or "Task complete.", "text", turn, None, log)
        pending = content or pending
        history.append({"role": "user", "content": CORRECTION_WARNING + (resp.content or "")})
        same_turn_failures = 0

    text = (last_resp.content or "").strip() if last_resp else ""
    return LoopResult(text or "Task complete.", "max_turns", turn, None, log)
