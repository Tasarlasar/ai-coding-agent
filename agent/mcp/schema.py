"""MCP tool schema -> agent `Tool` conversion.

Absolute rule (design review finding 3): the converter may only ever emit
property `type` values in ``{"string", "integer", "number", "boolean"}`` —
exactly the keys of ``agent.tools._TYPES``. Everything else (array, null,
object, nested properties, oneOf/anyOf/allOf, $ref, item schemas, missing
type) unconditionally degrades to the JSON-string fallback so
``validate_args`` can never hit a `KeyError` on an unexpected type.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable, Iterable

from agent.tools import Tool, ToolContext, ToolResult
from agent.mcp.config import MCPServerConfig
from agent.mcp.toolinfo import MCPToolInfo

log = logging.getLogger(__name__)

MAX_PROPERTIES = 50
EMITTED_TYPES = ("string", "integer", "number", "boolean")
_COMPLEX_KEYS = ("oneOf", "anyOf", "allOf", "$ref", "properties", "items")

_NAME_PART_RE = re.compile(r"[^a-z0-9]")


def sanitize_name_part(part: str) -> str:
    """Sanitize one name part: lowercase, non-[a-z0-9] -> '_', max 50 chars."""
    cleaned = _NAME_PART_RE.sub("_", part.lower())[:50]
    return cleaned or "_"


def namespaced_tool_name(server_name: str, tool_name: str) -> str:
    """Build ``mcp_<server>_<tool>`` from sanitized parts."""
    return f"mcp_{sanitize_name_part(server_name)}_{sanitize_name_part(tool_name)}"


def unique_tool_name(base: str, taken: Iterable[str]) -> str:
    """Return `base` or `base_2`, `base_3`, ... so it does not collide with `taken`."""
    taken = set(taken)
    if base not in taken:
        return base
    n = 2
    while f"{base}_{n}" in taken:
        n += 1
    return f"{base}_{n}"


def _notes_for(prop: dict[str, Any]) -> list[str]:
    """Collect the degrade notes for one property (enum/pattern/format/complex)."""
    notes: list[str] = []
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        notes.append("one of: " + ", ".join(str(v) for v in enum[:20]))
    if "pattern" in prop:
        notes.append("pattern constraint not enforced")
    if "format" in prop:
        notes.append(f"format {prop['format']} not enforced")
    return notes


def _is_simple(prop: Any) -> bool:
    """True when the property can be emitted as one of EMITTED_TYPES directly."""
    if not isinstance(prop, dict):
        return False
    if prop.get("type") not in EMITTED_TYPES:
        return False
    return not any(k in prop for k in _COMPLEX_KEYS)


def _fallback_prop(name: str, prop: dict[str, Any]) -> dict[str, str]:
    desc_parts = [str(prop.get("description", "") or "").strip()]
    desc_parts.append(f"{name} (complex type; pass as JSON string)")
    desc_parts.extend(_notes_for(prop))
    desc = "; ".join(p for p in desc_parts if p)
    return {"type": "string", "description": desc}


def convert_input_schema(input_schema: dict[str, Any], tool_name: str) -> dict[str, Any]:
    """Convert one MCP inputSchema into an agent `parameters` dict.

    Simple-typed properties keep their type (and `required` membership);
    every other property degrades to an optional JSON-string fallback.
    """
    raw_props = {}
    if isinstance(input_schema, dict):
        maybe = input_schema.get("properties")
        if isinstance(maybe, dict):
            raw_props = maybe
    required_raw = input_schema.get("required", []) if isinstance(input_schema, dict) else []
    required = [r for r in required_raw if isinstance(r, str)]

    props: dict[str, dict[str, str]] = {}
    required_out: list[str] = []
    truncated = False
    for name, prop in raw_props.items():
        if len(props) >= MAX_PROPERTIES:
            truncated = True
            break
        if _is_simple(prop):
            out: dict[str, Any] = {"type": prop["type"]}
            desc = str(prop.get("description", "") or "").strip()
            notes = _notes_for(prop)
            if notes:
                desc = (desc + "; " if desc else "") + "; ".join(notes)
            if desc:
                out["description"] = desc
            props[name] = out
            if name in required:
                required_out.append(name)
        else:
            # fallback properties are always optional
            props[name] = _fallback_prop(name, prop if isinstance(prop, dict) else {})

    params: dict[str, Any] = {"type": "object", "properties": props, "required": required_out}
    if truncated:
        omitted = len(raw_props) - MAX_PROPERTIES
        params["description"] = (
            f"{tool_name} arguments (schema truncated: {omitted} properties omitted past the "
            f"cap of {MAX_PROPERTIES})"
        )
    return params


def _no_dispatch(name: str) -> Callable[[dict, ToolContext], ToolResult]:
    def run(_args: dict, _ctx: ToolContext) -> ToolResult:
        return ToolResult(False, f"ERROR: MCP tool '{name}' has no dispatcher attached")
    return run


def mcp_tool_to_agent_tool(
    server_name: str,
    tool: MCPToolInfo,
    cfg: MCPServerConfig,  # noqa: ARG001 — kept per the design signature; used by the registry
    run: Callable[[dict, ToolContext], ToolResult] | None = None,
) -> Tool:
    """Convert one discovered MCP tool into an agent `Tool`.

    The `run` callable is the registry's wrapper (extract -> scrub -> secrets
    -> truncate, plus the client dispatch); when it is absent the tool
    returns an explicit error, never a crash. `category` is hardcoded
    ``"mcp"`` so no config can remap it onto an allow-by-default category.
    """
    name = namespaced_tool_name(server_name, tool.name)
    dispatch = run if run is not None else _no_dispatch(name)
    description = (tool.description or f"MCP tool {tool.name} on server {server_name}").strip()
    schema = {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": convert_input_schema(tool.input_schema, tool.name),
    }}
    return Tool(name=name, category="mcp", schema=schema, run=dispatch, server=server_name)
