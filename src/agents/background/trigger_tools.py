"""Agent-managed triggers: create_trigger, list_triggers, remove_trigger.

These replace the /watch, /watchers, /stopwatch and /autowatch commands. The
agent decides what to watch and calls these tools; the user just says what they
want. Triggers are persisted by the BackgroundAgentManager as before.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from src.agents.agent_models import BackgroundAgentConfig

KINDS = ("system", "process", "url", "port", "log", "cron", "script")
MAX_TRIGGERS_PER_USER = 20


def parse_interval(value: Any, default: int = 60) -> int:
    """Accept 30, "30", "30s", "5m", "1h". Returns seconds with a floor per unit."""
    if value is None or value == "":
        return default
    s = str(value).strip().lower()
    try:
        if s.endswith("s"):
            return max(10, int(s[:-1]))
        if s.endswith("m"):
            return max(60, int(s[:-1]) * 60)
        if s.endswith("h"):
            return max(300, int(s[:-1]) * 3600)
        return max(10, int(s))
    except ValueError:
        raise ValueError(f"bad interval: {value!r} (use 30s, 5m or 1h)")


def _inside(path: str, workspace: Optional[str]) -> bool:
    if not workspace:
        return False
    try:
        Path(path).expanduser().resolve().relative_to(Path(workspace).expanduser().resolve())
        return True
    except ValueError:
        return False


def build_config(args: Dict[str, Any], user_id: int, chat_id: int,
                 workspace: Optional[str] = None) -> BackgroundAgentConfig:
    """Turn tool arguments into a BackgroundAgentConfig. Raises ValueError on bad input."""
    kind = str(args.get("kind", "")).lower().strip()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
    target = str(args.get("target", "") or "").strip()
    uid = uuid.uuid4().hex[:8]
    common = dict(user_id=user_id, chat_id=chat_id, watcher_type=kind)
    interval = args.get("interval")

    if kind == "system":
        cfg: Dict[str, Any] = {}
        for k in ("cpu", "mem", "disk"):
            if args.get(f"{k}_threshold") not in (None, ""):
                cfg[f"{k}_threshold"] = float(args[f"{k}_threshold"])
        return BackgroundAgentConfig(
            id=f"sys_{uid}", name="System Monitor",
            description="Monitor system health: CPU load, memory usage, and disk space.",
            config=cfg, interval_seconds=parse_interval(interval, 120), **common)

    if kind == "process":
        if not target:
            raise ValueError("process trigger needs target = process name")
        return BackgroundAgentConfig(
            id=f"proc_{uid}", name=f"Process: {target}",
            description=f"Alert me if the '{target}' process stops running.",
            config={"process_name": target}, interval_seconds=parse_interval(interval, 30), **common)

    if kind == "url":
        if not target.startswith(("http://", "https://")):
            raise ValueError("url trigger needs target = full http(s) URL")
        expected = int(args.get("expect_status") or 200)
        return BackgroundAgentConfig(
            id=f"url_{uid}", name=f"URL: {target[:40]}",
            description=f"Alert me when {target} becomes unreachable (expected HTTP {expected}).",
            config={"url": target, "expected_status": expected},
            interval_seconds=parse_interval(interval, 60), **common)

    if kind == "port":
        try:
            port = int(target)
        except ValueError:
            raise ValueError("port trigger needs target = port number")
        if not 1 <= port <= 65535:
            raise ValueError("port out of range")
        host = str(args.get("host") or "localhost")
        return BackgroundAgentConfig(
            id=f"port_{uid}", name=f"Port {port} on {host}",
            description=f"Alert me if port {port} on {host} closes.",
            config={"host": host, "port": port}, interval_seconds=parse_interval(interval, 60), **common)

    if kind == "log":
        pattern = str(args.get("pattern") or "").strip()
        if not target or not pattern:
            raise ValueError("log trigger needs target = file path and pattern = regex")
        return BackgroundAgentConfig(
            id=f"log_{uid}", name=f"Log: {os.path.basename(target)}",
            description=f"Alert me when pattern '{pattern}' appears in {target}.",
            config={"file_path": target, "pattern": pattern},
            interval_seconds=parse_interval(interval, 30), **common)

    if kind == "cron":
        task = str(args.get("task") or "").strip()
        if not task:
            raise ValueError("cron trigger needs task = what to do each time")
        return BackgroundAgentConfig(
            id=f"cron_{uid}", name=f"Cron: {task[:30]}", description=task,
            config={"task_description": task},
            interval_seconds=parse_interval(interval, 3600), **common)

    # script: the agent may only point at a script it can see in the workspace.
    if not target:
        raise ValueError("script trigger needs target = script path inside the workspace")
    if not _inside(target, workspace):
        raise ValueError("script must be inside the workspace")
    return BackgroundAgentConfig(
        id=f"scr_{uid}", name=f"Script: {os.path.basename(target)}",
        description=f"Run {target} and alert on non-zero exit or ALERT: output.",
        config={"script_path": target, "cooldown_seconds": int(args.get("cooldown_seconds") or 120)},
        interval_seconds=parse_interval(interval, 60), **common)


def _manager():
    from src.agents.background.manager import BackgroundAgentManager
    return BackgroundAgentManager.get()


def describe(c: BackgroundAgentConfig) -> str:
    return f"[{c.id}] {c.watcher_type}: {c.name} (every {c.interval_seconds}s, {'on' if c.enabled else 'off'})"


async def create_trigger(args: Dict[str, Any], user_id: int, chat_id: int,
                         workspace: Optional[str] = None) -> str:
    mgr = _manager()
    if mgr is None:
        return "Error: the trigger manager is not running."
    if not chat_id:
        return "Error: no chat to notify for this request."
    existing = [a for a in await mgr.list_for_user(user_id) if a.enabled]
    if len(existing) >= MAX_TRIGGERS_PER_USER:
        return f"Error: {MAX_TRIGGERS_PER_USER} triggers are already active. Remove one first."
    try:
        cfg = build_config(args, user_id, chat_id, workspace)
    except (ValueError, TypeError) as exc:
        return f"Error: {exc}"
    await mgr.register(cfg)
    return f"Trigger created: {describe(cfg)}. Tell the user what it watches and how to remove it (ask you)."


async def list_triggers(user_id: int) -> str:
    mgr = _manager()
    if mgr is None:
        return "Error: the trigger manager is not running."
    items = await mgr.list_for_user(user_id)
    return "\n".join(describe(c) for c in items) if items else "No triggers."


async def remove_trigger(trigger_id: str, user_id: int) -> str:
    mgr = _manager()
    if mgr is None:
        return "Error: the trigger manager is not running."
    mine = {c.id for c in await mgr.list_for_user(user_id)}
    if trigger_id not in mine:
        return f"Error: no trigger {trigger_id!r} for this user."
    return "Removed." if await mgr.stop_agent(trigger_id) else "Trigger was not running (already off)."
