"""Typed Linux computer-session action, observation, and checkpoint contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Any


class ComputerActionKind(StrEnum):
    EXECUTE = "execute"
    PAUSE = "pause"
    RESUME = "resume"
    SHUTDOWN = "shutdown"
    SNAPSHOT = "snapshot"
    RESTORE = "restore"
    OBSERVE_DISPLAY = "observe_display"


class ActionDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ComputerAction:
    action_id: str
    kind: ComputerActionKind
    arguments: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ComputerObservation:
    session_id: str
    kind: str
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ComputerCheckpoint:
    session_id: str
    name: str
    created: bool
