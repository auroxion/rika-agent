"""Typed MCP runtime contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping


class ServerState(StrEnum):
    REGISTERED = "registered"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


@dataclass(frozen=True, slots=True)
class McpServer:
    server_id: str
    display_name: str
    transport: str
    endpoint: str
    state: ServerState


@dataclass(frozen=True, slots=True)
class McpTool:
    server_id: str
    name: str
    description: str
    input_schema: Mapping[str, Any]
    destructive: bool = False


@dataclass(frozen=True, slots=True)
class McpAuditEvent:
    server_id: str
    tool_name: str
    decision: PolicyDecision
    outcome: str
    payload: Mapping[str, Any]
