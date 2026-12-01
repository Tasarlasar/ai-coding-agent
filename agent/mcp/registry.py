"""MCP registry module.

msh-002 ships only the `MCPToolInfo` dataclass (the normalized tool
description the client produces and the schema converter consumes).
`MCPRegistry` itself arrives with slice msh-005 per the msh design.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class MCPToolInfo:
    """One tool discovered from an MCP server, normalized away from SDK types.

    `input_schema` is the server's JSON Schema for the tool's arguments
    (the JSON wire field `inputSchema`, exposed by the SDK as
    `mcp.types.Tool.input_schema`).
    """
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_sdk_tool(cls, tool: Any) -> "MCPToolInfo":
        """Build from an `mcp.types.Tool` instance (never exposes SDK types)."""
        return cls(
            name=tool.name,
            description=getattr(tool, "description", "") or "",
            input_schema=dict(getattr(tool, "input_schema", None) or {}),
        )
