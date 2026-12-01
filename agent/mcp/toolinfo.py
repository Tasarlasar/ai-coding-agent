"""MCPToolInfo: the normalized tool description, in its own module so
`client`, `schema`, and `registry` can all import it without cycles."""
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
