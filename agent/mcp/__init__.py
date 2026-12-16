"""MCP client subsystem: config, schema conversion, security, registry, client bridge.

Exports grow slice by slice; MCPClient and MCPRegistry arrive with their
slices (see the msh design).
"""
from agent.mcp.client import MCPClient, MCPResult
from agent.mcp.config import (
    MCPServerConfig,
    load_mcp_configs,
    load_mcp_confirmed,
    record_mcp_confirmed,
    resolve_env_value,
    save_mcp_server,
)
from agent.mcp.errors import MCPBackendUnavailable, MCPError, MCPToolError
from agent.mcp.registry import MCPRegistry, MCPToolInfo
from agent.mcp.schema import (
    convert_input_schema,
    mcp_tool_to_agent_tool,
    namespaced_tool_name,
    sanitize_name_part,
    unique_tool_name,
)
from agent.mcp.security import scrub_mcp_result

__all__ = [
    "MCPBackendUnavailable",
    "MCPClient",
    "MCPError",
    "MCPRegistry",
    "MCPResult",
    "MCPServerConfig",
    "MCPToolError",
    "MCPToolInfo",
    "convert_input_schema",
    "load_mcp_configs",
    "load_mcp_confirmed",
    "mcp_tool_to_agent_tool",
    "namespaced_tool_name",
    "record_mcp_confirmed",
    "resolve_env_value",
    "sanitize_name_part",
    "save_mcp_server",
    "scrub_mcp_result",
    "unique_tool_name",
]
