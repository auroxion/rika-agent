import os
import subprocess
import sys

import pytest

from src.db.vector_store import stable_point_id
from src.tools import shell_tool
from src.tools.command_security import check_command


def test_point_id_is_stable_across_processes():
    here = stable_point_id("hello world")
    code = "from src.db.vector_store import stable_point_id;print(stable_point_id('hello world'))"
    env = dict(os.environ, PYTHONHASHSEED="123")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env).stdout
    assert int(out.strip()) == here
    assert 0 <= here < 2 ** 63
    assert stable_point_id("a") != stable_point_id("b")


def test_command_security_blocks_destructive_root_delete(tmp_path):
    res = check_command("rm -rf /", workspace_path=str(tmp_path), security_level="strict")
    assert not res.allowed


def test_command_security_allows_plain_listing(tmp_path):
    res = check_command("ls -la", workspace_path=str(tmp_path), security_level="strict")
    assert res.allowed


async def test_shell_runs_and_returns_output(tmp_path, monkeypatch):
    monkeypatch.setattr(shell_tool, "_is_security_enabled", lambda: False)
    out = await shell_tool.run_shell_command("echo hi", workspace=str(tmp_path))
    assert out["stdout"].strip() == "hi"
    assert out["exit_code"] == 0


async def test_shell_timeout_kills_children(tmp_path, monkeypatch):
    monkeypatch.setattr(shell_tool, "_is_security_enabled", lambda: False)
    monkeypatch.setattr(shell_tool, "SHELL_TIMEOUT_SECONDS", 1)
    marker = tmp_path / "alive"
    cmd = f"(sleep 2; touch {marker}) & sleep 30"
    out = await shell_tool.run_shell_command(cmd, workspace=str(tmp_path))
    assert "timed out" in out["error"]
    import asyncio
    await asyncio.sleep(2.5)
    assert not marker.exists()
