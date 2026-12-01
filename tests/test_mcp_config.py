"""msh-001: raw mcp_servers loading, value rule, writer, and confirmed-state helpers."""
import json
import logging

import pytest

from agent import config
from agent.mcp import (
    MCPServerConfig,
    load_mcp_configs,
    load_mcp_confirmed,
    record_mcp_confirmed,
    save_mcp_server,
)
from agent.mcp.config import resolve_env_value
from agent.tools import Tool


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


def write_global(data):
    d = config.global_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.json").write_text(data if isinstance(data, str) else json.dumps(data))


def write_ws(ws, data):
    (ws / ".agent").mkdir(exist_ok=True)
    (ws / ".agent" / "config.json").write_text(data if isinstance(data, str) else json.dumps(data))


def npx_entry():
    """The design's own example entry, verbatim."""
    return {
        "transport": "stdio",
        "command": ["npx", "-y", "@modelcontextprotocol/server-fetch"],
        "env": {"NODE_ENV": "${NODE_ENV}"},
        "cwd": None,
        "url": None,
        "headers": {},
        "enabled": True,
        "connect_timeout_s": 30,
        "call_timeout_s": 30,
        "max_calls_per_minute": 60,
        "tool_allow": [],
        "tool_deny": [],
    }


def test_design_npx_entry_loads(ws, caplog):
    write_global({"mcp_servers": {"fetch": npx_entry()}})
    with caplog.at_level(logging.WARNING):
        servers = load_mcp_configs(ws, env={"NODE_ENV": "development"})
    assert len(servers) == 1
    s = servers[0]
    assert isinstance(s, MCPServerConfig)
    assert s.name == "fetch" and s.transport == "stdio" and s.enabled is True
    assert s.command == ("npx", "-y", "@modelcontextprotocol/server-fetch")
    assert s.env == {"NODE_ENV": "${NODE_ENV}"}
    assert s.connect_timeout_s == 30 and s.call_timeout_s == 30
    assert s.max_calls_per_minute == 60
    assert s.tool_allow == frozenset() and s.tool_deny == frozenset()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_workspace_entry_overrides_global_entirely(ws):
    write_global({"mcp_servers": {"fetch": npx_entry()}})
    http_entry = {"transport": "http", "url": "http://127.0.0.1:8000/mcp"}
    write_ws(ws, {"mcp_servers": {"fetch": http_entry}})
    servers = load_mcp_configs(ws, env={})
    assert len(servers) == 1
    s = servers[0]
    assert s.transport == "http" and s.url == "http://127.0.0.1:8000/mcp"
    assert s.env == {}  # the global entry's env did not survive the override


def test_global_only_server_is_loaded(ws):
    write_global({"mcp_servers": {"fetch": npx_entry()}})
    write_ws(ws, {"max_steps": 10})
    servers = load_mcp_configs(ws, env={})
    assert [s.name for s in servers] == ["fetch"]


def test_env_var_reference_and_missing_var_warning(ws, caplog):
    entry = dict(npx_entry(), headers={})
    entry["env"] = {"TOKEN": "${MY_MCP_TOKEN}"}
    write_ws(ws, {"mcp_servers": {"s": entry}})
    with caplog.at_level(logging.WARNING):
        servers = load_mcp_configs(ws, env={})
    assert len(servers) == 1  # load still succeeds; connect-time skip is documented
    assert any("MY_MCP_TOKEN" in r.message for r in caplog.records)
    assert load_mcp_configs(ws, env={"MY_MCP_TOKEN": "x"})


def test_long_literal_in_env_rejected(ws):
    entry = dict(npx_entry(), env={"TOKEN": "a" * 40})
    write_ws(ws, {"mcp_servers": {"s": entry}})
    assert load_mcp_configs(ws, env={}) == []


def test_credential_token_in_command_rejected(ws):
    entry = dict(npx_entry(), command=["npx", "AKIAIOSFODNN7EXAMPLEAKIAIOSFODNN7EXAMPLE"])
    write_ws(ws, {"mcp_servers": {"s": entry}})
    assert load_mcp_configs(ws, env={}) == []


def test_credential_token_in_cwd_rejected(ws):
    entry = dict(npx_entry(), cwd="ZmFrZWNyZWRlbnRpYWx0b2tlbmJhc2U2NA==")
    write_ws(ws, {"mcp_servers": {"s": entry}})
    assert load_mcp_configs(ws, env={}) == []


def test_long_url_is_accepted(ws):
    long_path = "/a" * 40
    entry = {"transport": "http", "url": f"https://example.com{long_path}",
             "headers": {"Authorization": "${MY_MCP_TOKEN}"}}
    write_ws(ws, {"mcp_servers": {"s": entry}})
    servers = load_mcp_configs(ws, env={"MY_MCP_TOKEN": "x"})
    assert len(servers) == 1 and servers[0].url.startswith("https://example.com")


def test_bad_url_scheme_rejected(ws):
    write_ws(ws, {"mcp_servers": {"s": {"transport": "http", "url": "ftp://example.com/x"}}})
    assert load_mcp_configs(ws, env={}) == []


def test_invalid_server_name_skipped(ws, caplog):
    write_ws(ws, {"mcp_servers": {"Bad Name!": npx_entry()}})
    with caplog.at_level(logging.WARNING):
        assert load_mcp_configs(ws, env={}) == []
    assert any("invalid (must match [a-z0-9_-]" in r.message for r in caplog.records)


def test_permission_category_key_rejected(ws, caplog):
    entry = dict(npx_entry(), permission_category="read")
    write_ws(ws, {"mcp_servers": {"s": entry}})
    with caplog.at_level(logging.WARNING):
        assert load_mcp_configs(ws, env={}) == []
    assert any("permission_category" in r.message for r in caplog.records)


def test_unknown_transport_skipped(ws):
    write_ws(ws, {"mcp_servers": {"s": dict(npx_entry(), transport="sse")}})
    assert load_mcp_configs(ws, env={}) == []


def test_unresolvable_command_marks_server_disabled(ws):
    entry = dict(npx_entry(), command=["no-such-bin-xyz"])
    write_ws(ws, {"mcp_servers": {"s": entry}})
    servers = load_mcp_configs(ws, env={})
    assert len(servers) == 1 and servers[0].enabled is False


def test_max_servers_cap(ws, caplog):
    write_global({"mcp_max_servers": 1})
    write_ws(ws, {
        "mcp_max_servers": 1,
        "mcp_servers": {f"s{i}": dict(npx_entry(), command=["npx", "-y", f"pkg-{i}"]) for i in range(3)},
    })
    with caplog.at_level(logging.WARNING):
        servers = load_mcp_configs(ws, env={})
    assert len(servers) == 1
    assert any("mcp_max_servers" in r.message for r in caplog.records)


def test_tool_allow_deny_parsed(ws):
    entry = dict(npx_entry(), tool_allow=["add", "echo"], tool_deny=["bad_output", "x" * 120])
    write_ws(ws, {"mcp_servers": {"s": entry}})
    servers = load_mcp_configs(ws, env={})
    assert servers[0].tool_allow == frozenset({"add", "echo"})
    assert servers[0].tool_deny == frozenset({"bad_output"})


def test_save_mcp_server_round_trip(ws):
    save_mcp_server(ws, "fetch", npx_entry())
    servers = load_mcp_configs(ws, env={})
    assert [s.name for s in servers] == ["fetch"]
    save_mcp_server(ws, "fetch", None)
    assert load_mcp_configs(ws, env={}) == []
    # a non-mcp setting in the same file survives the write
    (ws / ".agent" / "config.json").write_text(json.dumps({"max_steps": 10}))
    save_mcp_server(ws, "s", {"transport": "http", "url": "http://127.0.0.1:9/mcp"})
    data = json.loads((ws / ".agent" / "config.json").read_text())
    assert data["max_steps"] == 10 and "s" in data["mcp_servers"]


def test_save_mcp_server_refuses_corrupt_file(ws):
    write_ws(ws, "{not json")
    with pytest.raises(config.ConfigError):
        save_mcp_server(ws, "s", npx_entry())
    assert (ws / ".agent" / "config.json").read_text() == "{not json"


def test_confirmed_state_round_trip(ws):
    assert load_mcp_confirmed(ws) == []
    record_mcp_confirmed(ws, "fetch")
    record_mcp_confirmed(ws, "fetch")  # idempotent
    record_mcp_confirmed(ws, "other")
    assert load_mcp_confirmed(ws) == ["fetch", "other"]


def test_confirmed_state_corrupt_treated_empty_and_rewritten(ws):
    (ws / ".agent").mkdir(exist_ok=True)
    (ws / ".agent" / "state.json").write_text("{not json")
    assert load_mcp_confirmed(ws) == []
    record_mcp_confirmed(ws, "fetch")
    assert load_mcp_confirmed(ws) == ["fetch"]


def test_resolve_env_value():
    assert resolve_env_value("${MY_TOKEN}", {"MY_TOKEN": "t"}) == "t"
    assert resolve_env_value("${MY_TOKEN}", {}) is None
    assert resolve_env_value("literal", {}) == "literal"


def test_settings_gain_mcp_and_skill_keys(ws):
    s = config.load_settings(ws).settings
    assert s.mcp_max_servers == 20 and s.skill_body_max_chars == 4000
    assert "mcp" in config.CATEGORIES
    assert s.permissions["mcp"] == "ask"
    assert "mcp_max_servers" in config.WORKSPACE_KEYS
    assert "skill_body_max_chars" in config.WORKSPACE_KEYS


def test_tool_has_defaulted_server_field():
    t = Tool(name="x", category="mcp", schema={}, run=lambda a, c: None)
    assert t.server is None
    t2 = Tool(name="x", category="mcp", schema={}, run=lambda a, c: None, server="fetch")
    assert t2.server == "fetch"
