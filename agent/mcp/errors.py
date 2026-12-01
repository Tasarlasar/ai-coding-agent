"""MCP error hierarchy: every failure mode of the client surfaces as one of these."""
from __future__ import annotations


class MCPError(Exception):
    """Base error for all MCP client/registry failures (connect, transport, config)."""


class MCPToolError(MCPError):
    """A tool call failed on the server side or was rejected by the client."""


class MCPBackendUnavailable(MCPError):
    """The MCP SDK backend cannot be imported or initialized in this environment."""
