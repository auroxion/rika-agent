"""Typed, non-secret settings contracts for Aira Desktop."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping


class SettingsSection(StrEnum):
    GENERAL = "general"
    APPEARANCE = "appearance"
    WORKSPACE = "workspace"
    PROVIDERS = "providers"
    ROUTING = "routing"
    MEMORY = "memory"
    PERMISSIONS = "permissions"
    MCP_SKILLS = "mcp_skills"
    COMPUTER_TERMINAL = "computer_terminal"
    PRIVACY_DIAGNOSTICS = "privacy_diagnostics"
    GENERATION = "generation"
    RESILIENCE = "resilience"
    AGENT = "agent"
    NETWORK = "network"


@dataclass(frozen=True, slots=True)
class SettingDefinition:
    """One declared runtime setting and everything a client needs to present it.

    ``kind`` drives the editor (switch, picker, spin box, single- or multi-line
    text). ``label`` and ``description`` are the only user-facing strings for a
    setting, so a frontend never has to invent a title from the key. ``choices``
    pairs each stored value with its human label and may include ``None`` for an
    "unlimited" option. ``nullable`` means ``None`` is a legal stored value.
    """

    key: str
    section: SettingsSection
    default: Any
    applies: str
    kind: str = "text"
    label: str = ""
    description: str = ""
    choices: tuple[tuple[Any, str], ...] = ()
    nullable: bool = False
    minimum: float | None = None
    maximum: float | None = None


@dataclass(frozen=True, slots=True)
class SettingSnapshot:
    key: str
    value: Any
    revision: int
    applies: str


@dataclass(frozen=True, slots=True)
class SettingsExport:
    schema_version: int
    settings: Mapping[str, Any]
