"""msh-002: MCP tool schema conversion (absolute emitted-types rule)."""
from agent.mcp import (
    MCPServerConfig,
    MCPToolInfo,
    convert_input_schema,
    mcp_tool_to_agent_tool,
    namespaced_tool_name,
    sanitize_name_part,
    unique_tool_name,
)
from agent.tools import Tool, ToolContext, ToolResult, _TYPES


def cfg(name="test"):
    return MCPServerConfig(
        name=name, transport="stdio", command=("true",), env={}, cwd=None, url=None,
        headers={}, enabled=True, connect_timeout_s=30.0, call_timeout_s=30.0,
        max_calls_per_minute=60, tool_allow=frozenset(), tool_deny=frozenset(),
    )


def info(name="add", props=None, required=None, description="Adds numbers."):
    return MCPToolInfo(name=name, description=description, input_schema={
        "type": "object",
        "properties": props if props is not None else {
            "a": {"type": "integer", "description": "first"},
            "b": {"type": "integer", "description": "second"},
        },
        "required": required if required is not None else ["a", "b"],
    })


def tool_for(t=None, run=None):
    return mcp_tool_to_agent_tool("test", t or info(), cfg(), run)


def test_simple_types_pass_through():
    t = tool_for()
    assert isinstance(t, Tool)
    assert t.name == "mcp_test_add" and t.category == "mcp" and t.server == "test"
    props = t.schema["function"]["parameters"]["properties"]
    assert props["a"] == {"type": "integer", "description": "first"}
    assert t.schema["function"]["parameters"]["required"] == ["a", "b"]
    assert t.schema["function"]["description"] == "Adds numbers."


def test_string_and_boolean_and_number():
    t = tool_for(info(props={"s": {"type": "string"}, "n": {"type": "number"},
                           "f": {"type": "boolean"}}, required=[]))
    props = t.schema["function"]["parameters"]["properties"]
    assert props["s"]["type"] == "string"
    assert props["n"]["type"] == "number"
    assert props["f"]["type"] == "boolean"


def test_emitted_types_subset_of_validator_types():
    """The invariant: every emitted property type must be a key of _TYPES."""
    schemas = [
        {"a": {"type": "array", "items": {"type": "string"}}},
        {"o": {"type": "object", "properties": {"x": {"type": "string"}}}},
        {"u": {"oneOf": [{"type": "string"}, {"type": "integer"}]}},
        {"m": {}},
        {"z": {"type": "null"}},
        {"e": {"anyOf": [{"type": "number"}]}},
        {"r": {"$ref": "#/x"}},
        {"s": {"type": "string"}},
        {"i": {"type": "integer"}},
        {"en": {"type": "string", "enum": ["a", "b"]}},
        {"nested": {"type": "object", "properties": {"deep": {"type": "object"}}}},
    ]
    t = mcp_tool_to_agent_tool("test", info(name="wide", props=schemas, required=[]), cfg())
    params = t.schema["function"]["parameters"]
    for name, prop in params["properties"].items():
        assert prop["type"] in _TYPES, f"property {name} emitted {prop['type']!r}"


def test_complex_types_become_json_string_fallback():
    t = tool_for(info(props={
        "a": {"type": "array", "items": {"type": "string"}, "description": "list"},
        "o": {"type": "object"},
        "u": {"oneOf": [{"type": "string"}]},
        "m": {},
    }, required=["a", "o", "u", "m"]))
    params = t.schema["function"]["parameters"]
    for name in ("a", "o", "u", "m"):
        assert params["properties"][name]["type"] == "string"
    # fallback properties are always optional
    assert params["required"] == []
    assert "(complex type; pass as JSON string)" in params["properties"]["a"]["description"]


def test_enum_degrades_to_description_note():
    t = tool_for(info(props={"c": {"type": "string", "enum": ["red", "green", "blue"]}},
                      required=[]))
    desc = t.schema["function"]["parameters"]["properties"]["c"]["description"]
    assert "one of: red, green, blue" in desc
    assert "enum" not in t.schema["function"]["parameters"]["properties"]["c"]


def test_pattern_and_format_dropped_noted():
    t = tool_for(info(props={
        "p": {"type": "string", "pattern": "^[a-z]+$"},
        "f": {"type": "string", "format": "date-time"},
    }, required=[]))
    props = t.schema["function"]["parameters"]["properties"]
    assert "pattern" not in props["p"] and "format" not in props["f"]
    assert "pattern constraint not enforced" in props["p"]["description"]
    assert "format date-time not enforced" in props["f"]["description"]


def test_property_cap_truncates_with_note():
    props = {f"p{i}": {"type": "string"} for i in range(55)}
    t = tool_for(info(name="wide", props=props, required=[]))
    params = t.schema["function"]["parameters"]
    assert len(params["properties"]) == 50
    assert "truncated" in params.get("description", "")


def test_name_sanitization():
    assert sanitize_name_part("My-Server!") == "my_server_"
    assert sanitize_name_part("Read File") == "read_file"
    assert namespaced_tool_name("My Server", "read file") == "mcp_my_server_read_file"
    assert sanitize_name_part("x" * 80) == "x" * 50
    assert sanitize_name_part("!!!") == "___"


def test_collision_suffix():
    assert unique_tool_name("mcp_a_b", {"mcp_x_y"}) == "mcp_a_b"
    assert unique_tool_name("mcp_a_b", {"mcp_a_b"}) == "mcp_a_b_2"
    assert unique_tool_name("mcp_a_b", {"mcp_a_b", "mcp_a_b_2"}) == "mcp_a_b_3"


def test_missing_description_uses_fallback():
    t = mcp_tool_to_agent_tool("test", MCPToolInfo(name="echo", input_schema={}), cfg())
    assert "echo" in t.schema["function"]["description"]


def test_run_dispatch_is_used():
    seen = {}

    def run(args, ctx):
        seen.update(args)
        return ToolResult(True, "ok")

    t = tool_for(run=run)
    res = t.run({"a": 1, "b": 2}, ToolContext(workspace=None))
    assert res.ok and res.content == "ok" and seen == {"a": 1, "b": 2}


def test_no_dispatcher_returns_error_not_crash():
    t = tool_for()
    res = t.run({"a": 1, "b": 2}, ToolContext(workspace=None))
    assert not res.ok and "no dispatcher" in res.content


def test_convert_input_schema_direct():
    params = convert_input_schema({"properties": {"q": {"type": "string"}}, "required": ["q"]}, "t")
    assert params["properties"]["q"]["type"] == "string"
    assert params["required"] == ["q"]
    assert convert_input_schema({}, "t") == {"type": "object", "properties": {}, "required": []}
