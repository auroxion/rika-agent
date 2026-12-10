"""Typed non-secret models for local Markdown skills."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Mapping


class SkillScope(StrEnum):
    BUILTIN = "builtin"
    USER = "user"
    WORKSPACE = "workspace"


@dataclass(frozen=True, slots=True)
class SkillMetadata:
    skill_id: str
    name: str
    description: str
    path: Path
    scope: SkillScope
    digest: str
    license: str | None = None
    compatibility: str | None = None
    metadata: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class ActivatedSkill:
    conversation_id: str
    skill_id: str
    digest: str
    scope: SkillScope


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    metadata: SkillMetadata
    body: str
    resources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SkillCatalogEntry:
    """One model-visible catalog row: identity, one-line description, scope."""

    skill_id: str
    name: str
    scope: SkillScope
    description: str
    digest: str


@dataclass(frozen=True, slots=True)
class ShadowedSkill:
    """A skill id that a higher-precedence source replaced (finding K4)."""

    skill_id: str
    shadowed_scope: SkillScope
    kept_scope: SkillScope


@dataclass(frozen=True, slots=True)
class SkillCatalog:
    """Bounded, deterministic skill catalog plus what it had to leave out."""

    entries: tuple[SkillCatalogEntry, ...] = ()
    shadowed: tuple[ShadowedSkill, ...] = ()
    omitted: int = 0
