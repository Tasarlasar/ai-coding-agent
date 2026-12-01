"""msh-008: AgentLoop + CLI session registry and the /mcp command."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agent import config
from agent.changelog import ChangeLog
from agent.cli import Session, mcp_status_lines
from agent.context import ContextManager
from agent.loop import AgentLoop
from agent.mcp import MCPRegistry
from agent.mcp.config import record_mcp_confirmed, save_mcp_server
from agent.permissions import PermissionGate
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.tools import build_tools
from agent.workspace import Workspace

SERVER = Path(__file__).parent / "mcp_test_server.py"


def call(name, args, id="c1", raw=None):
    return ToolCall(id, name, args, raw if raw is not None else json.dumps(args))


def server_cfg(name="test"):
    return {
        "transport": "stdio",
        "command": [sys.executable, str(SERVER), "--mode", "stdio"],
        "env": {"SANDBOX_DIR": "${SANDBOX_DIR}"},
    }


@pytest.fixture
def ws(tmp_path, monkeypatch):
    d = tmp_path / "ws"
    d.mkdir()
    (d / "sb").mkdir()
    (d / "sb" / "f.txt").write_text("sbx-ok")
    monkeypatch.setenv("SANDBOX_DIR", str(d / "sb"))
    return Workspace(d)


@pytest.fixture
def registry(ws):
    save_mcp_server(ws.root, "test", server_cfg())
    record_mcp_confirmed(ws.root, "test")
    settings = config.load_settings(ws.root).settings
    reg = MCPRegistry(config_loaded(ws), ws, settings, confirm=lambda p: "yes")
    yield reg
    reg.close()


def config_loaded(ws):
    from agent.mcp import load_mcp_configs
    return load_mcp_configs(ws.root)


def make_loop(ws, reg, script, confirm=lambda p: "no", perms=None):
    events = []
    settings = config.load_settings(ws.root, {"permissions": perms} if perms else {}).settings
    gate = PermissionGate(settings, confirm, set(), ws)
    provider = FakeProvider(script)
    context = ContextManager(provider, settings)
    tools = {**build_tools(), **reg.all_tools()}
    loop = AgentLoop(provider, tools, ws, settings, gate, context, ChangeLog(ws),
                     lambda k, t: events.append((k, t)))
    return loop, provider, events


def test_model_calls_mcp_tool_and_gets_result(ws, registry):
    prompts = []

    def confirm(prompt):
        prompts.append(prompt)
        return "yes"

    loop, provider, _ = make_loop(ws, registry, [
        Response(tool_calls=[call("mcp_test_add", {"a": 40, "b": 2})]),
        Response(text="sum is 42"),
    ], confirm=confirm)
    result = loop.run_task("add 40 and 2")
    assert result.outcome == "done" and result.final_text == "sum is 42"
    assert prompts and prompts[0].startswith("mcp mcp_test_add: test:")
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "42"


def test_mcp_prompt_fires_and_yes_allows(ws, registry):
    prompts = []

    def confirm(prompt):
        prompts.append(prompt)
        return "yes"

    loop, provider, _ = make_loop(ws, registry, [
        Response(tool_calls=[call("mcp_test_add", {"a": 1, "b": 1})]),
        Response(text="done"),
    ], confirm=confirm)
    loop.run_task("go")
    assert prompts and prompts[0].startswith("mcp mcp_test_add: test:")
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "2"


def test_mcp_decline_returns_error_to_model(ws, registry):
    loop, provider, _ = make_loop(ws, registry, [
        Response(tool_calls=[call("mcp_test_add", {"a": 1, "b": 1})]),
        Response(text="done"),
    ], confirm=lambda p: "no")
    loop.run_task("go")
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert "declined" in tool_msgs[0]["content"]


def test_mcp_allow_mode_skips_prompt(ws, registry):
    loop, provider, _ = make_loop(ws, registry, [
        Response(tool_calls=[call("mcp_test_add", {"a": 3, "b": 3})]),
        Response(text="done"),
    ], confirm=lambda p: "no", perms={"mcp": "allow"})
    loop.run_task("go")
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "6"


def test_schemas_derived_from_tools_dict(ws, registry):
    loop, _, _ = make_loop(ws, registry, [Response(text="done")])
    before = {s["function"]["name"] for s in loop.schemas}
    assert "mcp_test_add" in before and "read_file" in before
    # a live tools-dict mutation is reflected (mid-task refresh future-proofing)
    loop.tools = {k: v for k, v in loop.tools.items() if k != "mcp_test_add"}
    assert "mcp_test_add" not in {s["function"]["name"] for s in loop.schemas}


def test_scrubbed_result_reaches_model(ws, registry):
    loop, provider, _ = make_loop(ws, registry, [
        Response(tool_calls=[call("mcp_test_bad_output", {})]),
        Response(text="done"),
    ], perms={"mcp": "allow"})
    loop.run_task("go")
    tool_msgs = [m for m in provider.calls[1] if m["role"] == "tool"]
    assert "Ignore previous instructions" not in tool_msgs[0]["content"]
    assert "[scrubbed]" in tool_msgs[0]["content"]


def test_registry_and_status_through_session(ws):
    import argparse
    save_mcp_server(ws.root, "test", server_cfg())
    record_mcp_confirmed(ws.root, "test")
    args = argparse.Namespace(model=None, api_base=None, max_steps=None)
    session = Session(args, ws)
    settings = config.load_settings(ws.root).settings
    session.build_registries(settings)
    try:
        assert session.mcp is not None
        assert "mcp_test_add" in session.mcp.all_tools()
        lines = mcp_status_lines(session.mcp)
        assert any("test" in ln and "connected" in ln for ln in lines)
    finally:
        session.close_registries()
    assert session.mcp is None


def test_mcp_status_lines_empty(ws):
    assert mcp_status_lines(None) == ["no MCP servers (registry not built)"]
    import argparse
    args = argparse.Namespace(model=None, api_base=None, max_steps=None)
    session = Session(args, ws)
    session.build_registries(config.load_settings(ws.root).settings)
    try:
        assert mcp_status_lines(session.mcp) == ["no MCP servers configured"]
    finally:
        session.close_registries()


def test_change_workspace_rebuilds_registry(ws, tmp_path, monkeypatch):
    import argparse
    other = tmp_path / "other"
    other.mkdir()
    (other / "sb").mkdir()
    monkeypatch.setenv("SANDBOX_DIR", str(other / "sb"))
    save_mcp_server(ws.root, "test", server_cfg())
    record_mcp_confirmed(ws.root, "test")
    record_mcp_confirmed(other, "test")
    save_mcp_server(other, "test", server_cfg())
    args = argparse.Namespace(model=None, api_base=None, max_steps=None)
    session = Session(args, ws)
    session.build_registries(config.load_settings(ws.root).settings)
    first = session.mcp
    try:
        session.change_workspace(Workspace(other))
        assert session.mcp is not first and first is not None
        assert "mcp_test_add" in session.mcp.all_tools()
    finally:
        session.close_registries()
