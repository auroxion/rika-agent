#!/usr/bin/env python3
"""Live proof that an MCP server can be added, trusted, narrowed and removed.

The MCP panel is the only way a person adds a tool server, and every action it
offers is a store change plus a real child process. So this suite registers a
real stdio server (a small stub that speaks the protocol), proves the handshake
discovered its tools, narrows one tool away, records an approval decision, and
removes the server again.

    python3 src/bridge/tests/live_mcp.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_process import Checks, boot, skip  # noqa: E402

#: A minimal stdio MCP server: enough of the protocol for a real client.
STUB = '''
import json
import sys


def send(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        message = json.loads(line)
    except ValueError:
        continue
    method = message.get("method")
    identifier = message.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": identifier, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stub", "version": "1.0"},
        }})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": identifier, "result": {"tools": [
            {"name": "echo", "description": "Echo one word back.",
             "inputSchema": {"type": "object", "properties": {"word": {"type": "string"}}}},
            {"name": "wipe", "description": "Remove everything.",
             "inputSchema": {"type": "object"}, "annotations": {"destructiveHint": True}},
        ]}})
    elif method == "tools/call":
        name = (message.get("params") or {}).get("name")
        send({"jsonrpc": "2.0", "id": identifier, "result": {
            "content": [{"type": "text", "text": "stub answered " + str(name)}],
            "isError": False,
        }})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": identifier, "result": {}})
    elif identifier is not None:
        send({"jsonrpc": "2.0", "id": identifier, "error": {"code": -32601, "message": "unknown method"}})
'''


def main() -> int:
    check = Checks()
    workdir = Path(tempfile.mkdtemp(prefix="aira-live-mcp-"))
    stub = workdir / "stub_mcp_server.py"
    stub.write_text(STUB)
    try:
        with boot(prefix="aira-live-mcp-") as bridge:
            status, payload = bridge.get("/api/mcp/servers")
            check(
                "no servers are registered to begin with",
                status == 200 and payload.get("servers") == [],
                f"{status} {payload}"[:300],
            )

            status, payload = bridge.post(
                "/api/mcp/servers",
                {"server_id": "stub", "display_name": "Stub server", "argv": [sys.executable, str(stub)]},
            )
            check("a stdio MCP server can be added", status == 200 and payload.get("server_id") == "stub", f"{status} {payload}"[:400])

            status, payload = bridge.get("/api/mcp/servers")
            servers = payload.get("servers", []) if isinstance(payload, dict) else []
            server = next((item for item in servers if item.get("server_id") == "stub"), {})
            tools = {str(tool.get("name")): tool for tool in server.get("tools", [])}
            check("the server is listed", bool(server), str(servers)[:300])
            check(
                "the handshake discovered the server's tools",
                set(tools) == {"echo", "wipe"},
                str(sorted(tools)),
            )
            check(
                "a destructive tool is marked as one",
                tools.get("wipe", {}).get("destructive") is True and tools.get("echo", {}).get("destructive") is False,
                str(tools)[:300],
            )
            check(
                "the server is recorded as managed by this app",
                server.get("managed") is True and server.get("argv") == [sys.executable, str(stub)],
                str(server.get("argv"))[:200],
            )

            status, payload = bridge.post(
                "/api/mcp/servers",
                {"server_id": "stub", "display_name": "Again", "argv": [sys.executable, str(stub)]},
            )
            check("the same server id cannot be added twice", status == 409, f"{status} {payload}"[:200])
            status, payload = bridge.post("/api/mcp/servers", {"server_id": "broken", "argv": []})
            check("an empty command is refused", status == 400, f"{status} {payload}"[:200])

            status, payload = bridge.put("/api/mcp/servers/stub", {"disabled_tools": ["wipe"]})
            check("a tool can be switched off", status == 200, f"{status} {payload}"[:300])
            status, payload = bridge.get("/api/mcp/servers")
            servers = payload.get("servers", []) if isinstance(payload, dict) else []
            server = next((item for item in servers if item.get("server_id") == "stub"), {})
            tools = {str(tool.get("name")): tool for tool in server.get("tools", [])}
            check(
                "the switched-off tool is reported as disabled and the other stays on",
                tools.get("wipe", {}).get("enabled") is False and tools.get("echo", {}).get("enabled") is True,
                str(tools)[:300],
            )

            status, payload = bridge.post("/api/conversations", {"title": "New chat"})
            chat_id = str(((payload.get("conversation") or {}) if isinstance(payload, dict) else {}).get("id") or "")
            check("a conversation exists to approve inside", bool(chat_id), f"{status} {payload}"[:200])

            status, payload = bridge.post(
                "/api/mcp/approvals",
                {"chat_id": chat_id, "server_id": "stub", "tool": "wipe", "decision": "allow"},
            )
            approval = payload.get("approval", {}) if isinstance(payload, dict) else {}
            check(
                "an approval decision is recorded",
                status == 200 and bool(approval.get("approval_id")) and approval.get("decision") == "allow",
                f"{status} {payload}"[:400],
            )
            status, payload = bridge.post(
                "/api/mcp/approvals",
                {"chat_id": chat_id, "server_id": "stub", "tool": "wipe", "decision": "maybe"},
            )
            check("an unknown decision is refused", status == 400, f"{status} {payload}"[:200])
            status, payload = bridge.post(
                "/api/mcp/approvals",
                {"chat_id": chat_id, "server_id": "not-a-server", "tool": "wipe", "decision": "allow"},
            )
            check("an approval for an unknown server is a 404", status == 404, f"{status} {payload}"[:200])

            status, payload = bridge.delete("/api/mcp/servers/stub")
            check("a server can be removed", status == 200 and payload.get("deleted") is True, f"{status} {payload}"[:200])
            status, payload = bridge.get("/api/mcp/servers")
            check(
                "the removed server is gone from the panel",
                status == 200 and payload.get("servers") == [],
                f"{status} {payload}"[:300],
            )
            status, payload = bridge.delete("/api/mcp/servers/stub")
            check("removing it again is a 404", status == 404, f"{status} {payload}"[:200])
    except RuntimeError as error:
        return skip(str(error))
    finally:
        import shutil

        shutil.rmtree(workdir, ignore_errors=True)
    return check.finish()


if __name__ == "__main__":
    raise SystemExit(main())
