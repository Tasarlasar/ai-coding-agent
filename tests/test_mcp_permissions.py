"""msh-006: PermissionGate mcp integration — shown-target, per-server keys, force_ask, last_decision."""
import pytest

from agent import config
from agent.permissions import PermissionGate
from agent.tools import Tool, ToolResult
from agent.workspace import Workspace


def mcp_tool(name, server):
    return Tool(
        name=name, category="mcp",
        schema={"type": "function", "function": {"name": name, "description": "d",
                                                 "parameters": {"type": "object",
                                                                "properties": {},
                                                                "required": []}}},
        run=lambda a, c: ToolResult(True, "ok"),
        server=server,
    )


def gate_for(tmp_path, perms, answers=(), session=None):
    settings = config.load_settings(tmp_path, {"permissions": perms}).settings
    calls = []
    it = iter(answers)

    def confirm(prompt):
        calls.append(prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    gate = PermissionGate(settings, confirm, session if session is not None else set(),
                          Workspace.validate(str(tmp_path)))
    return gate, calls


ADD = mcp_tool("mcp_fetch_add", "fetch")
ECHO = mcp_tool("mcp_fetch_echo", "fetch")
OTHER = mcp_tool("mcp_weather_get", "weather")


def test_mcp_default_is_ask_and_prompts_with_server_target(tmp_path):
    gate, calls = gate_for(tmp_path, {}, ["yes"])
    ok, msg = gate.check(ADD, {"a": 1, "b": 2})
    assert ok and calls, "default mcp mode must prompt"
    assert calls[0].startswith("mcp mcp_fetch_add: fetch:")
    assert "1" not in calls[0]  # only the first string arg is shown


def test_prompt_shows_first_string_argument(tmp_path):
    gate, calls = gate_for(tmp_path, {}, ["yes"])
    gate.check(ECHO, {"message": "say-hello", "x": 1})
    assert "fetch: say-hello" in calls[0]


def test_always_grants_per_server_session_key(tmp_path):
    session = set()
    gate, calls = gate_for(tmp_path, {}, ["always"], session)
    assert gate.check(ADD, {"a": 1, "b": 2}) == (True, "")
    assert session == {"mcp:fetch"}
    # other tools on the same server are silenced for the session
    assert gate.check(ECHO, {"message": "m"}) == (True, "")
    # a different server still prompts (and, with no answer left, declines)
    ok, _ = gate.check(OTHER, {"city": "oslo"})
    assert not ok


def test_per_server_always_does_not_silence_other_server(tmp_path):
    session = set()
    gate, calls = gate_for(tmp_path, {}, ["always", "no"], session)
    assert gate.check(ADD, {"a": 1, "b": 2}) == (True, "")  # fetch granted
    ok, _ = gate.check(OTHER, {"city": "oslo"})              # weather still asks
    assert not ok and "mcp:weather" not in session


def test_mcp_allow_mode_short_circuits(tmp_path):
    gate, calls = gate_for(tmp_path, {"mcp": "allow"})
    assert gate.check(ADD, {"a": 1, "b": 2}) == (True, "")
    assert calls == []


def test_mcp_deny_mode_blocks_without_prompt(tmp_path):
    gate, calls = gate_for(tmp_path, {"mcp": "deny"})
    ok, msg = gate.check(ADD, {"a": 1, "b": 2})
    assert not ok and "denied by permission settings" in msg and calls == []


def test_force_ask_overrides_allow_mode(tmp_path):
    gate, calls = gate_for(tmp_path, {"mcp": "allow"}, ["yes"])
    ok, msg = gate.check(ADD, {"a": 1, "b": 2}, force_ask=True)
    assert ok and calls and "fetch" in calls[0]


def test_force_ask_overrides_session_allow(tmp_path):
    session = {"mcp:fetch"}
    gate, calls = gate_for(tmp_path, {"mcp": "allow"}, ["yes"], session)
    ok, _ = gate.check(ADD, {"a": 1, "b": 2}, force_ask=True)
    assert ok and len(calls) == 1


def test_last_decision_records_each_path(tmp_path):
    gate, _ = gate_for(tmp_path, {"mcp": "deny"})
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision["decision"] == "denied_by_settings"
    assert gate.last_decision["key"] == "mcp"

    gate, _ = gate_for(tmp_path, {"mcp": "allow"})
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision["decision"] == "allow"
    assert gate.last_decision["key"] == "mcp:fetch"
    assert gate.last_decision["server"] == "fetch"
    assert gate.last_decision["tool"] == "mcp_fetch_add"

    gate, _ = gate_for(tmp_path, {}, ["always"])
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision["decision"] == "always"

    gate, _ = gate_for(tmp_path, {}, ["yes"])
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision["decision"] == "allow"

    gate, _ = gate_for(tmp_path, {}, ["no"])
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision["decision"] == "deny"


def test_last_decision_none_on_early_returns_and_reset(tmp_path):
    from agent.tools import build_tools
    tools = build_tools()
    gate, _ = gate_for(tmp_path, {}, ["yes"])
    # path-escape early return: no decision recorded
    ok, msg = gate.check(tools["read_file"], {"path": "../outside"})
    assert not ok and gate.last_decision is None
    # a later successful decision, then reset on the next check's entry
    gate.check(ADD, {"a": 1, "b": 2})
    assert gate.last_decision is not None
    gate.check(tools["read_file"], {"path": "../outside"})
    assert gate.last_decision is None
