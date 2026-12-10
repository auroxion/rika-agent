"""Typed mcp-bridge errors."""

from __future__ import annotations


class JsonRpcError(RuntimeError):
    """One JSON-RPC error response from the MCP server (or a transport fault)."""

    def __init__(self, code: int, message: str, data: object = None) -> None:
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"JSON-RPC {code}: {message}")
