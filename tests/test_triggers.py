import pytest

from src.agents.background import trigger_tools as tt
from src.agents.background.manager import BackgroundAgentManager
from src.core.request_context import current_chat_id
from src.core.tools import ToolExecutor


class FakeManager:
    def __init__(self):
        self.items = []
        self.stopped = []

    async def register(self, cfg):
        self.items.append(cfg)

    async def list_for_user(self, user_id):
        return [c for c in self.items if c.user_id == user_id]

    async def stop_agent(self, agent_id):
        self.stopped.append(agent_id)
        for c in self.items:
            if c.id == agent_id:
                c.enabled = False
        return True


@pytest.fixture
def mgr(monkeypatch):
    m = FakeManager()
    monkeypatch.setattr(BackgroundAgentManager, "get", classmethod(lambda cls: m))
    return m


def test_parse_interval():
    assert tt.parse_interval("30s") == 30
    assert tt.parse_interval("5m") == 300
    assert tt.parse_interval("1h") == 3600
    assert tt.parse_interval(None, 99) == 99
    assert tt.parse_interval("1s") == 10   # floor
    with pytest.raises(ValueError):
        tt.parse_interval("soon")


@pytest.mark.parametrize("args,wtype,key", [
    ({"kind": "system", "disk_threshold": 85}, "system", "disk_threshold"),
    ({"kind": "process", "target": "nginx"}, "process", "process_name"),
    ({"kind": "url", "target": "https://example.com"}, "url", "url"),
    ({"kind": "port", "target": "8080"}, "port", "port"),
    ({"kind": "log", "target": "/var/log/x.log", "pattern": "ERROR"}, "log", "pattern"),
    ({"kind": "cron", "task": "check disk", "interval": "1h"}, "cron", "task_description"),
])
def test_build_config_each_kind(args, wtype, key):
    c = tt.build_config(args, user_id=1, chat_id=5)
    assert c.watcher_type == wtype and key in c.config and c.chat_id == 5 and c.user_id == 1


@pytest.mark.parametrize("args", [
    {"kind": "nope"},
    {"kind": "process"},
    {"kind": "url", "target": "ftp://x"},
    {"kind": "port", "target": "99999"},
    {"kind": "log", "target": "/x"},
    {"kind": "cron"},
    {"kind": "script", "target": "/etc/passwd"},
])
def test_bad_input_is_rejected(args):
    with pytest.raises(ValueError):
        tt.build_config(args, user_id=1, chat_id=5, workspace="/tmp/ws")


def test_script_must_live_in_workspace(tmp_path):
    ok = tmp_path / "check.sh"
    ok.write_text("echo hi")
    c = tt.build_config({"kind": "script", "target": str(ok)}, 1, 5, workspace=str(tmp_path))
    assert c.watcher_type == "script"
    with pytest.raises(ValueError):
        tt.build_config({"kind": "script", "target": str(tmp_path / ".." / "x.sh")}, 1, 5, workspace=str(tmp_path))


async def test_create_list_remove_through_the_executor(mgr):
    current_chat_id.set(77)
    ex = ToolExecutor()
    out = await ex.execute("create_trigger", {"kind": "port", "target": "22"}, user_id=1)
    assert out.startswith("Trigger created")
    assert mgr.items[0].chat_id == 77
    assert "port" in await ex.execute("list_triggers", {}, user_id=1)
    tid = mgr.items[0].id
    assert await ex.execute("remove_trigger", {"trigger_id": tid}, user_id=1) == "Removed."
    assert mgr.stopped == [tid]


async def test_cannot_remove_another_users_trigger(mgr):
    current_chat_id.set(1)
    ex = ToolExecutor()
    await ex.execute("create_trigger", {"kind": "port", "target": "22"}, user_id=1)
    out = await ex.execute("remove_trigger", {"trigger_id": mgr.items[0].id}, user_id=2)
    assert out.startswith("Error") and mgr.stopped == []


async def test_no_chat_means_no_trigger(mgr):
    current_chat_id.set(0)
    out = await ToolExecutor().execute("create_trigger", {"kind": "port", "target": "22"}, user_id=1)
    assert out.startswith("Error") and not mgr.items


async def test_trigger_cap(mgr):
    current_chat_id.set(1)
    for i in range(tt.MAX_TRIGGERS_PER_USER):
        await tt.create_trigger({"kind": "port", "target": str(1000 + i)}, 1, 1)
    out = await tt.create_trigger({"kind": "port", "target": "2000"}, 1, 1)
    assert out.startswith("Error") and len(mgr.items) == tt.MAX_TRIGGERS_PER_USER


def test_watch_commands_are_gone():
    import pathlib
    src = pathlib.Path("src/bot/app.py").read_text()
    for name in ("watch", "watchers", "stopwatch", "autowatch", "wakelog"):
        assert f'CommandHandler("{name}"' not in src
