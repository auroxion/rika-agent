"""Deterministic, budgeted system-prompt assembly with explicit provenance."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from .models import PromptProfile, PromptSection, RenderedSection, SystemPrompt

#: `{name}` placeholders resolved immediately before a request is sent.
_VARIABLE_PATTERN = re.compile(r"\{([a-z][a-z0-9_]{0,31})\}")
DEFAULT_BUDGET_CHARS = 24_000
MIN_BUDGET_CHARS = 256
#: A truncated section shorter than this is not worth including at all.
MIN_SECTION_CHARS = 64
_TRUNCATION_MARKER = "\n\n[... section truncated: {omitted} characters omitted ...]"

#: The variable set Aira resolves today. Unknown placeholders are left verbatim
#: and reported, so a typo in a user profile is visible rather than silent.
KNOWN_VARIABLES = frozenset(
    {
        "date",
        "time",
        "workspace",
        "vm_state",
        "model_id",
        "memory_excerpt",
        "skill_catalog",
        "goal",
    }
)


def resolve_variables(template: str, values: Mapping[str, str]) -> tuple[str, tuple[str, ...]]:
    """Substitute `{name}` placeholders; report unknown names instead of guessing."""
    unknown: list[str] = []

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in values:
            return str(values[name])
        if name not in unknown:
            unknown.append(name)
        return match.group(0)

    return _VARIABLE_PATTERN.sub(replace, template), tuple(unknown)


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    """Cut `text` to at most `limit` characters, appending an explicit marker."""
    if len(text) <= limit:
        return text, False
    if limit <= len(_TRUNCATION_MARKER) + 16:
        return text[:limit], True
    omitted = len(text) - limit + len(_TRUNCATION_MARKER)
    marker = _TRUNCATION_MARKER.format(omitted=omitted)
    keep = max(1, limit - len(marker))
    return text[:keep] + marker, True


def assemble_system_prompt(
    profile: PromptProfile,
    sections: Sequence[PromptSection] = (),
    *,
    budget_chars: int = DEFAULT_BUDGET_CHARS,
    variables: Mapping[str, str] | None = None,
) -> SystemPrompt:
    """Render the profile plus dynamic sections into one budgeted system prompt.

    Deterministic order (priority, then insertion order), per-section budgets,
    one total budget, and a provenance record for every section. Structural
    mistakes fail loud: duplicate section names, a bad profile, or an
    impossible budget all raise rather than silently dropping content.
    """
    if isinstance(budget_chars, bool) or not isinstance(budget_chars, int) or budget_chars < MIN_BUDGET_CHARS:
        raise ValueError(f"budget_chars must be a whole number >= {MIN_BUDGET_CHARS}")
    merged: list[PromptSection] = [*profile.blocks(), *sections]
    seen: set[str] = set()
    for section in merged:
        if section.name in seen:
            raise ValueError(f"duplicate prompt section name: {section.name}")
        seen.add(section.name)
    resolved_values: dict[str, str] = dict(profile.variables)
    if variables:
        resolved_values.update(variables)
    indexed = list(enumerate(merged))
    indexed.sort(key=lambda item: (item[1].priority, item[0]))

    unknown: list[str] = []
    rendered: list[RenderedSection] = []
    omitted: list[str] = []
    texts: list[str] = []
    used = 0
    for _, section in indexed:
        if not section.text.strip():
            continue
        text, found = resolve_variables(section.text, resolved_values)
        for name in found:
            if name not in unknown:
                unknown.append(name)
        original = len(text)
        truncated = False
        if section.budget_chars is not None:
            text, truncated = _truncate(text, section.budget_chars)
        separator = 2 if texts else 0
        remaining = budget_chars - used - separator
        if remaining < MIN_SECTION_CHARS:
            omitted.append(section.name)
            continue
        text, budget_truncated = _truncate(text, remaining)
        truncated = truncated or budget_truncated
        used += len(text) + separator
        texts.append(text)
        rendered.append(RenderedSection(section.name, len(text), original, truncated))
    return SystemPrompt(
        text="\n\n".join(texts),
        sections=tuple(rendered),
        omitted=tuple(omitted),
        budget_chars=budget_chars,
        unknown_variables=tuple(unknown),
    )


def default_profile(**overrides: str) -> PromptProfile:
    """The built-in profile, with optional straight-forward overrides."""
    return PromptProfile(**overrides)


def static_variables(values: Mapping[str, str]) -> Mapping[str, str]:
    """Freeze a variable map so callers cannot mutate a shared prompt input."""
    return MappingProxyType({str(key): str(value) for key, value in values.items()})
