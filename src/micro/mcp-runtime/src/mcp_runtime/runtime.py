"""Policy-gated MCP server lifecycle, discovery, invocation, and audit."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from desktop_store import DesktopStore
from resilience_kit import AiraError, ErrorCode, redact

from .models import McpAuditEvent, McpServer, McpTool, PolicyDecision, ServerState

_LOG = logging.getLogger(__name__)


class McpClient(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def discover_tools(self) -> tuple[McpTool, ...]: ...
    def invoke(self, tool_name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]: ...


Policy = Callable[[McpServer, McpTool, Mapping[str, Any]], PolicyDecision]
AuditSink = Callable[[McpAuditEvent], None]


def conservative_policy(server: McpServer, tool: McpTool, arguments: Mapping[str, Any]) -> PolicyDecision:
    return PolicyDecision.REQUIRE_APPROVAL if tool.destructive else PolicyDecision.ALLOW


class McpRuntime:
    def __init__(self, store: DesktopStore, policy: Policy = conservative_policy, audit_sink: AuditSink | None = None) -> None:
        self._store = store
        self._policy = policy
        self._audit_sink = audit_sink
        self._servers: dict[str, McpServer] = {}
        self._clients: dict[str, McpClient] = {}
        self._tools: dict[tuple[str, str], McpTool] = {}

    def register(self, server_id: str, display_name: str, transport: str, endpoint: str, client: McpClient) -> McpServer:
        if transport not in {"stdio", "http", "sse"}:
            raise AiraError(ErrorCode.VALIDATION, "MCP transport must be stdio, http, or sse.", "mcp", False)
        if not endpoint or "token=" in endpoint.lower() or "api_key=" in endpoint.lower():
            raise AiraError(ErrorCode.VALIDATION, "MCP endpoint must not contain a raw credential.", "mcp", False)
        server = McpServer(server_id, display_name, transport, endpoint, ServerState.REGISTERED)
        self._servers[server_id] = server
        self._clients[server_id] = client
        self._store.set_setting(f"mcp.server.{server_id}", {"display_name": display_name, "transport": transport, "endpoint": endpoint})
        return server

    def start(self, server_id: str) -> McpServer:
        server, client = self._server_client(server_id)
        try:
            client.start()
            discovered = client.discover_tools()
            tools: list[McpTool] = []
            for item in discovered:
                if isinstance(item, McpTool):
                    tool = item
                elif isinstance(item, Mapping):
                    name = item.get("name")
                    schema = item.get("input_schema", item.get("inputSchema"))
                    annotations = item.get("annotations") if isinstance(item.get("annotations"), Mapping) else {}
                    if not isinstance(name, str) or not name.strip():
                        raise ValueError("MCP tool descriptor has no valid name")
                    tool = McpTool(
                        server_id=server_id,
                        name=name,
                        description=str(item.get("description") or ""),
                        input_schema=schema if isinstance(schema, Mapping) else {"type": "object"},
                        destructive=bool(item.get("destructive") is True or annotations.get("destructiveHint") is True),
                    )
                else:
                    raise ValueError("MCP client returned an unsupported tool descriptor")
                if tool.server_id != server_id:
                    raise ValueError("MCP client returned a tool for another server")
                tools.append(tool)
        except Exception as exc:
            try:
                client.stop()
            except Exception:
                pass
            failed = McpServer(server.server_id, server.display_name, server.transport, server.endpoint, ServerState.FAILED)
            self._servers[server_id] = failed
            raise AiraError(ErrorCode.NETWORK_UNAVAILABLE, "MCP server could not be started or its tools were invalid.", "mcp", True) from exc
        for tool in tools:
            self._tools[(server_id, tool.name)] = tool
        running = McpServer(server.server_id, server.display_name, server.transport, server.endpoint, ServerState.RUNNING)
        self._servers[server_id] = running
        return running

    def stop(self, server_id: str) -> McpServer:
        server, client = self._server_client(server_id)
        client.stop()
        stopped = McpServer(server.server_id, server.display_name, server.transport, server.endpoint, ServerState.STOPPED)
        self._servers[server_id] = stopped
        return stopped

    def unregister(self, server_id: str) -> bool:
        """Stop and forget one server, its tools, and its saved definition (C25).

        Returns ``False`` when the server was not registered, so deletion by an
        already-removed id is idempotent. Clients are stopped defensively:
        removal must succeed even when the subprocess died earlier.
        """
        exists = server_id in self._servers or server_id in self._clients
        client = self._clients.pop(server_id, None)
        self._servers.pop(server_id, None)
        for key in [key for key in self._tools if key[0] == server_id]:
            self._tools.pop(key, None)
        if client is not None:
            try:
                client.stop()
            except Exception as error:
                _LOG.debug("MCP client stop failed for %s: %s", server_id, error)
        self._store.delete_setting(f"mcp.server.{server_id}")
        return exists

    def tools(self, server_id: str) -> tuple[McpTool, ...]:
        return tuple(tool for (owner, _), tool in self._tools.items() if owner == server_id)

    def invoke(self, server_id: str, tool_name: str, arguments: Mapping[str, Any], *, approved: bool = False) -> Mapping[str, Any]:
        server, client = self._server_client(server_id)
        tool = self._tools.get((server_id, tool_name))
        if server.state is not ServerState.RUNNING or tool is None:
            raise AiraError(ErrorCode.VALIDATION, "MCP tool is not available from a running server.", "mcp", False)
        decision = self._policy(server, tool, arguments)
        if decision is PolicyDecision.DENY or (decision is PolicyDecision.REQUIRE_APPROVAL and not approved):
            self._audit(server, tool, decision, "denied", {"arguments": redact(dict(arguments))})
            raise AiraError(ErrorCode.POLICY_DENIED, "MCP tool invocation requires approval or is denied by policy.", "mcp", False)
        try:
            result = client.invoke(tool_name, arguments)
        except AiraError as error:
            self._audit(server, tool, decision, "failed", {"error": error.public_payload()})
            raise
        except Exception as exc:
            error = AiraError(ErrorCode.INTERNAL, "MCP tool invocation failed unexpectedly.", "mcp", False)
            self._audit(server, tool, decision, "failed", {"error": error.public_payload()})
            raise error from exc
        safe_result = redact(dict(result))
        self._audit(server, tool, decision, "succeeded", {"result": safe_result})
        return safe_result

    def _server_client(self, server_id: str) -> tuple[McpServer, McpClient]:
        server = self._servers.get(server_id)
        client = self._clients.get(server_id)
        if server is None or client is None:
            raise AiraError(ErrorCode.VALIDATION, "MCP server is not registered.", "mcp", False)
        return server, client

    def _audit(self, server: McpServer, tool: McpTool, decision: PolicyDecision, outcome: str, payload: Mapping[str, Any]) -> None:
        if self._audit_sink is not None:
            self._audit_sink(McpAuditEvent(server.server_id, tool.name, decision, outcome, payload))
