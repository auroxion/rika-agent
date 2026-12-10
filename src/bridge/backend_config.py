"""Small, dependency-free backend feature configuration.

Config path: ``$AIRA_CONFIG_FILE`` or ``~/.config/aira/backend.toml``.
Unknown keys are ignored so newer configs remain compatible with older builds.
"""
from __future__ import annotations

import logging
import os
import tomllib
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)
_DEFAULTS: dict[str, bool] = {
    "mcp": True,
    "scheduler": True,
    "memory": True,
    "host_tools": True,
    "computer_use": True,
    "background_workers": True,
    "telegram": False,
}


def config_path() -> Path:
    override = os.environ.get("AIRA_CONFIG_FILE", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".config" / "aira" / "backend.toml"


def load_backend_config(path: Path | None = None) -> dict[str, Any]:
    """Load config, applying safe defaults and validating known module switches."""
    result: dict[str, Any] = {"modules": dict(_DEFAULTS), "settings": {}}
    target = path or config_path()
    try:
        raw = tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return result
    except (OSError, tomllib.TOMLDecodeError) as exc:
        _LOG.warning("backend_config_unreadable path=%s error=%s; defaults used", target, exc)
        return result
    modules = raw.get("modules", {})
    if isinstance(modules, dict):
        for name, default in _DEFAULTS.items():
            value = modules.get(name, default)
            if isinstance(value, bool):
                result["modules"][name] = value
            else:
                _LOG.warning("backend_config_invalid_module name=%s; default used", name)
    settings = raw.get("settings", {})
    if isinstance(settings, dict):
        result["settings"] = settings
    return result


def module_enabled(name: str, config: dict[str, Any] | None = None) -> bool:
    config = config if config is not None else load_backend_config()
    modules = config.get("modules", {})
    return bool(modules.get(name, _DEFAULTS.get(name, True)))
