"""MCP client subsystem: config, client bridge, and registry.

Exports grow slice by slice; MCPRegistry and MCPClient arrive with their
slices (see the msh design). Today: config loading and workspace state.
"""
from agent.mcp.config import (
    MCPServerConfig,
    load_mcp_configs,
    load_mcp_confirmed,
    record_mcp_confirmed,
    resolve_env_value,
    save_mcp_server,
)
from agent.mcp.errors import MCPBackendUnavailable, MCPError, MCPToolError

__all__ = [
    "MCPServerConfig",
    "MCPError",
    "MCPToolError",
    "MCPBackendUnavailable",
    "load_mcp_configs",
    "load_mcp_confirmed",
    "record_mcp_confirmed",
    "resolve_env_value",
    "save_mcp_server",
]
