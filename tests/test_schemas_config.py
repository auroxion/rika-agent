import collections
import json

from src.config import Config
from src.tools.schemas import ALL_SCHEMAS, SCHEMA_MAP


def test_tool_schema_names_are_unique():
    counts = collections.Counter(s.name for s in ALL_SCHEMAS)
    assert [n for n, c in counts.items() if c > 1] == []
    assert set(SCHEMA_MAP) == set(counts)


def test_config_template_has_no_unknown_keys():
    with open("config.json.template") as fh:
        data = json.load(fh)
    unknown = [k for k in data if k not in Config.model_fields and not k.startswith("_")]
    assert unknown == []


def test_unknown_config_key_is_logged(tmp_path, monkeypatch):
    seen = {}

    class FakeLogger:
        def warning(self, event, **kw):
            seen[event] = kw

    import src.utils.logger as lg
    monkeypatch.setattr(lg, "logger", FakeLogger())
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"bot_name": "x", "typo_key": 1}))
    monkeypatch.chdir(tmp_path)
    Config.load(str(p))
    assert seen["config_unknown_keys"]["keys"] == ["typo_key"]


def test_agent_name_rendered_into_prompt(tmp_path, monkeypatch):
    from src.config import render_identity, DEFAULT_AGENT_NAME
    assert DEFAULT_AGENT_NAME == "Rika"
    assert render_identity("Your name is {{agent_name}}.", "Aria") == "Your name is Aria."
    assert render_identity("Name: ${AGENT_NAME:-rika}", "Aria") == "Name: Aria"
    assert render_identity("No placeholder here", "Aria").startswith("Your name is Aria.")
