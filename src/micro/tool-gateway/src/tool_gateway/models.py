"""Typed host-gateway contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class GatewayDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_CONSENT = "require_consent"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class HostToolPolicy:
    """What the host backend may ever do, regardless of consent state.

    ``allowed_paths`` bound read/write targets and a command's working
    directory. ``allowed_commands`` is an exact-exe allowlist: a bare name
    (``git``) permits that PATH lookup, and an absolute path permits only that
    executable. A path-qualified argument never satisfies a bare entry by
    basename, so a look-alike binary cannot borrow someone else's grant.
    Consent can broaden nothing outside this policy.
    """

    allowed_paths: tuple[str, ...] = ()
    allowed_commands: tuple[str, ...] = ()
    denied_command_names: tuple[str, ...] = ("rm", "rmdir", "mkfs", "dd", "shred", "chmod", "chown", "sudo")
    allow_shell: bool = False
    max_output_bytes: int = 65_536
    max_write_bytes: int = 1_048_576
    timeout_seconds: float = 20.0
    require_session_consent: bool = True
    require_per_action_consent: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolRequest:
    """One host-side tool invocation attempt from the agent."""

    action: str
    arguments: dict[str, Any] = field(default_factory=dict)
    session_consent: bool = False
    action_consent: bool = False
