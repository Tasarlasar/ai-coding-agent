"""msh-009: factory role MCP tools (namespaced grants, raw allow/deny, role-agent call)."""
from __future__ import annotations

import json
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from agent import config
from agent.factory.agents import RunContext, run_role_agent
from agent.factory.clock import SystemClock
from agent.factory.config import FactorySettings
from agent.factory.events import EventBus
from agent.factory.recorder import MetricsRecorder
from agent.factory.roles import ROLES, RoleSpec, ScopeContext
from agent.factory.store import RunStore
from agent.factory.tools_for_role import tools_for_role
from agent.mcp import MCPRegistry
from agent.mcp.config import save_mcp_server
from agent.providers import Response, ToolCall
from agent.providers.fake import FakeProvider
from agent.workspace import Workspace

SERVER = Path(__file__).parent / "mcp_test_server.py"


def server_entry(env=None, allow=None):
    entry = {"transport": "stdio", "command": [sys.executable, str(SERVER), "--mode", "stdio"],
             "env": {"SANDBOX_DIR": "${SBX_DIR}", **(env or {})}}
    if allow:
        entry["tool_allow"] = allow
    return entry


@pytest.fixture
def ws(tmp_path, monkeypatch):
    d = tmp_path / "ws"
    d.mkdir()
    (d / "sb").mkdir()
    monkeypatch.setenv("SBX_DIR", str(d / "sb"))
    return Workspace(d)


@pytest.fixture
def registry(ws):
    save_mcp_server(ws.root, "test", server_entry())
    from agent.mcp.config import record_mcp_confirmed
    record_mcp_confirmed(ws.root, "test")
    settings = config.load_settings(ws.root).settings
    reg = MCPRegistry(_configs(ws), ws, settings, confirm=lambda p: "yes")
    yield reg
    reg.close()


def _configs(ws):
    from agent.mcp import load_mcp_configs
    return load_mcp_configs(ws.root)


def role(mcp_tools=(), tools=("read_file", "list_dir", "search")):
    return RoleSpec(
        name="McpRole", prompt="You are a test role.", tools=tools,
        scopes=lambda c: tuple(), default_max_steps=5,
        mcp_tools=tuple(mcp_tools))


def test_role_gets_exactly_enumerated_mcp_tools(ws, registry):
    store = RunStore.create(ws.root)
    spec = role(mcp_tools=["mcp_test_add", "mcp_test_echo"])
    tools = tools_for_role(spec, store, mcp_registry=registry)
    mcp_names = sorted(n for n in tools if n.startswith("mcp_"))
    assert mcp_names == ["mcp_test_add", "mcp_test_echo"]
    assert "read_file" in tools


def test_role_without_mcp_tools_gets_nothing(ws, registry):
    store = RunStore.create(ws.root)
    tools = tools_for_role(role(), store, mcp_registry=registry)
    assert not [n for n in tools if n.startswith("mcp_")]


def test_no_registry_yields_no_mcp_tools(ws):
    store = RunStore.create(ws.root)
    tools = tools_for_role(role(mcp_tools=["mcp_test_add"]), store)
    assert not [n for n in tools if n.startswith("mcp_")]


def test_raw_and_namespaced_spellings_both_matter(ws, tmp_path, monkeypatch):
    """tool_allow holds RAW names; RoleSpec.mcp_tools holds NAMESPACED names."""
    # allow only the raw 'add': the namespaced grant for add works, for echo does not
    save_mcp_server(ws.root, "test", server_entry(allow=["add"]))
    settings = config.load_settings(ws.root).settings
    reg = MCPRegistry(_configs(ws), ws, settings, confirm=lambda p: "yes")
    try:
        store = RunStore.create(ws.root)
        granted = tools_for_role(role(mcp_tools=["mcp_test_add"]), store, mcp_registry=reg)
        denied = tools_for_role(role(mcp_tools=["mcp_test_echo"]), store, mcp_registry=reg)
        assert "mcp_test_add" in granted
        assert "mcp_test_echo" not in denied
        # a role granting the RAW spelling gets nothing (namespaced required)
        raw = tools_for_role(role(mcp_tools=["add"]), store, mcp_registry=reg)
        assert "add" not in raw and "mcp_test_add" not in raw
    finally:
        reg.close()


def test_role_agent_calls_mcp_tool(ws, registry, monkeypatch):
    """A role agent's loop runs an MCP tool through gate + scrub pipeline."""
    from agent.mcp.config import record_mcp_confirmed

    def factory(call):
        return FakeProvider([
            Response(tool_calls=[ToolCall("c1", "mcp_test_add", {"a": 19, "b": 23},
                                           json.dumps({"a": 19, "b": 23}))]),
            Response(text="the sum is 42"),
        ])

    spec = role(mcp_tools=["mcp_test_add"], tools=("read_file",))
    ROLES["McpRole"] = spec
    monkeypatch.setitem(ROLES, "McpRole", spec)
    store = RunStore.create(ws.root)
    bus = EventBus(store.run_id, scrub=lambda s: s)
    base = config.load_settings(ws.root, {"model": "stub-model"}).settings
    fs = replace(FactorySettings(), concurrency=1)
    rc = RunContext(
        ws, base, fs, store, bus, MetricsRecorder(), factory,
        threading.Event(), SystemClock(), lambda p: "yes", set(),
        threading.BoundedSemaphore(1), False, True,
        mcp_registry=registry)
    outcome = run_role_agent(rc, "McpRole", "T-1", "TASK-1: add numbers", "ground truth",
                             owns=(), stage="coding", author_run=1)
    assert outcome.ok, outcome.error
    assert outcome.final_text == "the sum is 42"


def test_effective_role_applies_config_mcp_and_skill_overrides():
    from dataclasses import replace
    from agent.factory.config import FactorySettings
    from agent.factory.agents import effective_role
    from agent.factory.roles import ROLES
    fs = replace(FactorySettings(), roles={
        "Developer": {"mcp_tools": ["mcp_conventions_standard"], "skills": ["code-review"]}})
    spec = effective_role("Developer", fs)
    assert spec.mcp_tools == ("mcp_conventions_standard",)
    assert spec.skills == ("code-review",)
    assert effective_role("Tester", fs).skills == ROLES["Tester"].skills  # untouched default
    assert effective_role("Developer", replace(FactorySettings())) is ROLES["Developer"]


def test_global_roles_config_accepts_mcp_and_skills(tmp_path, monkeypatch):
    import json
    from agent import config as appconfig
    from agent.factory.config import load_factory_settings
    monkeypatch.setattr(appconfig, "global_config_path",
                        lambda: tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps(
        {"factory": {"roles": {"Developer": {"mcp_tools": ["mcp_conventions_standard"],
                                              "skills": ["code-review"]}}}}))
    fs, warnings = load_factory_settings(tmp_path)
    assert not warnings
    assert fs.roles["Developer"]["mcp_tools"] == ["mcp_conventions_standard"]
    assert fs.roles["Developer"]["skills"] == ["code-review"]
    # invalid names are rejected wholesale
    (tmp_path / "config.json").write_text(json.dumps(
        {"factory": {"roles": {"Developer": {"mcp_tools": "csv2json"}}}}))
    fs2, warnings2 = load_factory_settings(tmp_path)
    assert warnings2 and "roles" not in fs2.roles or not fs2.roles
