"""Declarative JSON and TOML configuration loading for virtual machines."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .models import MachineSpec

SUPPORTED_CONFIG_SUFFIXES = {".json", ".toml"}


def load_machine_spec(path: Path) -> MachineSpec:
    """Load a :class:`MachineSpec` from a JSON or TOML configuration file.

    The file may contain the machine keys at the root or beneath a top-level
    ``machine`` key. Configuration files deliberately describe paths and key
    files rather than embedding credentials.
    """
    path = Path(path).expanduser()
    if path.suffix.lower() not in SUPPORTED_CONFIG_SUFFIXES:
        raise ConfigurationError("Configuration files must use .json or .toml.")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigurationError(f"Could not read configuration file {path}: {exc}") from exc
    try:
        data: Any
        if path.suffix.lower() == ".toml":
            data = tomllib.loads(raw.decode("utf-8"))
        else:
            data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"Invalid configuration file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError("Configuration root must be an object/table.")
    machine = data.get("machine", data)
    if not isinstance(machine, dict):
        raise ConfigurationError(
            "The optional [machine] configuration section must be a table/object."
        )
    normalized = _resolve_relative_paths(dict(machine), path.parent)
    return MachineSpec.from_dict(normalized)


def save_machine_spec(spec: MachineSpec, path: Path) -> Path:
    """Save a portable JSON representation of a machine specification.

    TOML writing is intentionally not implemented with hand-rolled escaping;
    JSON is used for a reliable standard-library-only export path.
    """
    path = Path(path).expanduser()
    if path.suffix.lower() != ".json":
        raise ConfigurationError("save_machine_spec currently writes JSON; use a .json filename.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"machine": spec.to_dict()}, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)
    return path


def _resolve_relative_paths(data: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    """Resolve only documented filesystem fields relative to their config file."""
    for key in ("disk_image", "work_dir", "boot_iso"):
        value = data.get(key)
        if isinstance(value, str) and value:
            data[key] = str(_relative_to_base(value, base_dir))
    ssh = data.get("ssh")
    if isinstance(ssh, dict):
        for key in ("private_key_path", "known_hosts_path"):
            value = ssh.get(key)
            if isinstance(value, str) and value:
                ssh[key] = str(_relative_to_base(value, base_dir))
    guest_agent = data.get("guest_agent")
    if isinstance(guest_agent, dict):
        value = guest_agent.get("socket_path")
        if isinstance(value, str) and value:
            guest_agent["socket_path"] = str(_relative_to_base(value, base_dir))
    guest_utils = data.get("guest_utils")
    if isinstance(guest_utils, dict):
        value = guest_utils.get("socket_path")
        if isinstance(value, str) and value:
            guest_utils["socket_path"] = str(_relative_to_base(value, base_dir))
    return data


def _relative_to_base(value: str, base_dir: Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base_dir / path).resolve()
